"""Tools Azarvis's agent can call.

Each tool = a Pydantic input model (gives us the JSON schema for Claude AND
validation of what Claude sends back) + a plain Python function that receives
the validated input and a ToolContext (who the user is).
Add a tool by writing both and registering it in TOOLS.
"""
import ast
import json
import math
import operator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, Field

from app.config import settings
from app.agent import safety
from app.db import sql
from app.mllab import crop as crop_yield
from app.mllab import housing
from app.mllab import registry as ml_models
from app.rag.store import get_store
from app import system_control as pc
from app.system_control import ACTIONS, FOLDERS, app_names, run_action, system_status
from app.timeutil import parse_when

HTTP_HEADERS = {"User-Agent": "JarvisLearningProject/1.0 (educational assistant)"}
IMAGE_KEY = "_image"  # a tool result holding (media_type, base64) under this key is sent to Claude as a picture


@dataclass
class ToolContext:
    user_id: str
    # Prompt-injection guard (app/agent/safety.py): what untrusted content tried to give instructions
    # in this request ("" = nothing). Set from pending_taint after each round of tool calls.
    tainted: str = ""
    pending_taint: str = ""
    # Orchestrated runs (app/orchestrator): only these tools (None = all), and actions that act for
    # the user are recorded as proposals awaiting approval instead of being executed.
    allowed_tools: frozenset | None = None
    propose_only: bool = False
    proposals: list = field(default_factory=list)


# ---------- input models ----------

class GetTime(BaseModel):
    timezone: str = Field(settings.default_timezone, description="IANA timezone, e.g. 'Asia/Kolkata', 'America/New_York'.")


class Calculate(BaseModel):
    expression: str = Field(description="Math expression, e.g. '0.18 * 5000' or 'sqrt(144)'. Supports + - * / ** % and math functions.")


class SearchKnowledge(BaseModel):
    query: str = Field(description="What to look for in the user's uploaded documents.")
    k: int = Field(4, ge=1, le=10, description="Number of passages to return.")


class CreateTask(BaseModel):
    title: str = Field(description="Short description of the task.")
    due: str | None = Field(None, description="Optional human-readable due date, e.g. 'Friday 5pm'.")
    remind_at: str | None = Field(
        None,
        description="When to send a reminder notification, as ISO-8601 with offset, e.g. '2026-11-02T17:00:00+05:30'. "
        "Work it out from the current time in your context. Omit if the user didn't ask to be reminded.",
    )
    priority: Literal["high", "normal", "low"] = Field("normal", description="high only when the user says it is urgent or important.")
    repeat: Literal["", "daily", "weekdays", "weekly", "monthly"] = Field("", description="For repeating reminders ('every day at 8'). Needs remind_at (the first time).")
    subtasks: list[str] = Field([], description="Steps, when the user lists them or asks for a breakdown.")
    contact_id: int | None = Field(None, description="For a follow-up with someone in the contact list: their id from find_contact.")


class UpdateTask(BaseModel):
    task_id: int = Field(description="ID of the task (from list_tasks).")
    title: str | None = Field(None, description="New title.")
    remind_at: str | None = Field(None, description="New reminder time, ISO-8601 with offset ('snooze', 'move it to tomorrow').")
    priority: Literal["high", "normal", "low"] | None = None
    notes: str | None = Field(None, description="New notes; replaces the old ones.")
    repeat: Literal["", "daily", "weekdays", "weekly", "monthly"] | None = Field(None, description="Empty string stops repeating.")


class ListTasks(BaseModel):
    include_done: bool = Field(False, description="Also include completed tasks.")


class CompleteTask(BaseModel):
    task_id: int = Field(description="ID of the task to mark as done.")


class GetWeather(BaseModel):
    city: str = Field(description="City name, e.g. 'Mumbai'.")


class Remember(BaseModel):
    fact: str = Field(description="One durable fact about the user, written in third person, e.g. 'Prefers vegetarian food.'")
    category: Literal["personal", "preference", "work", "people", "goal", "health", "other"] | None = Field(None, description="What kind of fact it is.")


class Forget(BaseModel):
    memory_id: int = Field(description="ID of the memory to delete (IDs are shown in your context).")


class Wikipedia(BaseModel):
    topic: str = Field(description="Topic, person, place or concept to look up.")


class OpenWebsite(BaseModel):
    url: str = Field(
        description="Full https URL to open in the user's browser, e.g. 'https://www.youtube.com' or a search URL "
        "like 'https://www.youtube.com/results?search_query=lofi+music'."
    )



class SystemControl(BaseModel):
    action: str = Field(description=f"One of: {', '.join(ACTIONS)}.")
    target: str | None = Field(
        None,
        description=f"open_app / close_app: one of {', '.join(app_names())}. open_folder: one of {', '.join(FOLDERS)}. "
        "open_url: a full https URL. Leave empty for the other actions.",
    )


class SystemStatus(BaseModel):
    pass


class FindFiles(BaseModel):
    query: str = Field(description="Words from the file's name, e.g. 'resume' or 'electricity bill pdf'. Leave out filler like 'my' or 'the'.")
    folder: str | None = Field(None, description=f"Only search this folder: one of {', '.join(FOLDERS)}. Omit to search all of them.")
    limit: int = Field(10, ge=1, le=25, description="Most matches to return (newest first).")


class OpenFile(BaseModel):
    path: str = Field(description="Full path of the file, exactly as find_files returned it.")


class ReadClipboard(BaseModel):
    pass


class CopyToClipboard(BaseModel):
    text: str = Field(description="The exact text to put on the clipboard.")


DIAGNOSTICS = ("laptop", "devices", "network", "ip", "security", "hardware", "cpu_ram", "disk", "files", "speed",
               "bluetooth", "wifi", "website", "ports", "report", "emergency", "investigate", "netfix", "traceroute",
               "connections", "deps", "cve", "code_audit", "toolbox",
               "lab_passive", "lab_local", "lab_webapp", "lab_code", "lab_verify", "lab_incident")


class RunDiagnostic(BaseModel):
    action: str = Field(description="One of: " + ", ".join(DIAGNOSTICS) + ".", json_schema_extra={"enum": list(DIAGNOSTICS)})
    url: str = Field("", description="For 'website' and 'lab_webapp': the site to check, e.g. example.com.")
    path: str = Field("", description="For 'files': one file to analyze in depth (empty = scan the usual folders). For 'deps' / 'code_audit' / 'lab_code': a project folder (empty = the Azarvis project).")
    target: str = Field("", description="For 'investigate' / 'lab_passive': a domain or public IP (public records only). For 'traceroute': a host name or IP.")
    query: str = Field("", description="For 'cve': a CVE id (CVE-2021-44228) or product name ('openssh 9.6').")
    network_owner_confirmed: bool = Field(False, description=(
        "For 'devices', 'network', 'report' and 'lab_local': true ONLY if the user said in this conversation that they own this "
        "network or have the owner's permission to scan it. Never assume it."))


class SearchFlights(BaseModel):
    origin: str = Field(description="City or 3-letter airport code, e.g. 'Delhi' or 'DEL'.")
    destination: str = Field(description="City or airport code, e.g. 'Dubai' or 'DXB'.")
    departure_date: str = Field(description="YYYY-MM-DD.")
    return_date: str = Field("", description="YYYY-MM-DD for a return trip, empty for one-way.")
    adults: int = Field(1, ge=1, le=9)
    cabin_class: str = Field("", description="economy, premium_economy, business or first; empty = any.")
    direct_only: bool = False


class SearchHotels(BaseModel):
    city: str = Field(description="City or area, e.g. 'Jaipur'.")
    check_in: str = Field(description="YYYY-MM-DD.")
    check_out: str = Field(description="YYYY-MM-DD.")
    adults: int = Field(1, ge=1, le=16)
    rooms: int = Field(1, ge=1, le=8)


class SearchEvents(BaseModel):
    keyword: str = Field("", description="Artist, team or show, e.g. 'Coldplay'.")
    city: str = Field("", description="City name.")
    country: str = Field("", description="2-letter country code, e.g. 'IN'.")
    start: str = Field("", description="Earliest date YYYY-MM-DD.")


class MyBookings(BaseModel):
    pass


class LookAtScreen(BaseModel):
    pass


class ComposeEmail(BaseModel):
    to: str = Field("", description="Recipient email address(es), comma-separated. Empty if the user didn't say.")
    subject: str = Field(description="Email subject line.")
    body: str = Field(description="The full email text, ready to send, signed with the user's name if known.")


class FindContact(BaseModel):
    query: str = Field(description="A name, part of a name, company, email or phone number to look up.")


class AddContact(BaseModel):
    name: str = Field(description="The person's name.")
    phone: str | None = Field(None, description="Phone number with country code if known, e.g. +91 98765 43210.")
    email: str | None = Field(None, description="Email address.")
    company: str | None = Field(None, description="Company or relationship, e.g. 'Manager at Infosys' or 'Sister'.")
    notes: str | None = Field(None, description="Anything else worth keeping.")


class LogContact(BaseModel):
    contact_id: int = Field(description="The contact's id from find_contact.")
    kind: Literal["call", "email", "message", "meeting", "note"] = Field(description="What happened.")
    note: str = Field("", description="What it was about, in one or two sentences.")


# ---------- implementations ----------

def get_time(args: GetTime, ctx: ToolContext) -> dict:
    now = datetime.now(ZoneInfo(args.timezone))
    return {"timezone": args.timezone, "datetime": now.isoformat(timespec="seconds"), "weekday": now.strftime("%A")}


_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.Pow: operator.pow, ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv,
    ast.USub: operator.neg, ast.UAdd: operator.pos,
}
_FUNCS = {name: getattr(math, name) for name in ("sqrt", "sin", "cos", "tan", "log", "log10", "exp", "radians", "degrees", "factorial")}
_FUNCS |= {"abs": abs, "round": round}
_CONSTS = {"pi": math.pi, "e": math.e}


def _eval(node):
    # Walks the syntax tree and only allows arithmetic - never use eval() on model output.
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        if isinstance(node.op, ast.Pow) and abs(_eval(node.right)) > 1000:
            raise ValueError("Exponent too large")
        return _OPS[type(node.op)](_eval(node.left), _eval(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS:
        return _FUNCS[node.func.id](*[_eval(a) for a in node.args])
    if isinstance(node, ast.Name) and node.id in _CONSTS:
        return _CONSTS[node.id]
    raise ValueError(f"Unsupported expression element: {ast.dump(node)[:60]}")


def calculate(args: Calculate, ctx: ToolContext) -> dict:
    return {"expression": args.expression, "result": _eval(ast.parse(args.expression, mode="eval").body)}


def search_knowledge(args: SearchKnowledge, ctx: ToolContext) -> dict:
    hits = get_store().search(ctx.user_id, args.query, k=args.k)
    if not hits:
        return {"results": [], "note": "No matching passages in the user's knowledge base."}
    return {"results": [{"source": h["source"], "score": h["score"], "text": h["text"]} for h in hits]}


def create_task(args: CreateTask, ctx: ToolContext) -> dict:
    return sql.create_task(
        ctx.user_id, args.title, args.due, parse_when(args.remind_at), priority=args.priority, repeat=args.repeat,
        subtasks=[{"title": s} for s in args.subtasks], contact_id=args.contact_id,
    )


def update_task(args: UpdateTask, ctx: ToolContext) -> dict:
    fields = args.model_dump(exclude={"task_id"}, exclude_none=True)
    if "remind_at" in fields:
        fields["remind_at"] = parse_when(fields["remind_at"])
    task = sql.update_task(ctx.user_id, args.task_id, **fields)
    if task is None:
        raise ValueError(f"No task with id {args.task_id}")
    return task


def list_tasks(args: ListTasks, ctx: ToolContext) -> dict:
    return {"tasks": sql.list_tasks(ctx.user_id, args.include_done)}


def complete_task(args: CompleteTask, ctx: ToolContext) -> dict:
    task = sql.set_task_done(ctx.user_id, args.task_id)
    if task is None:
        raise ValueError(f"No task with id {args.task_id}")
    return task


def get_weather(args: GetWeather, ctx: ToolContext) -> dict:
    # Open-Meteo is free and needs no API key.
    geo = httpx.get(
        "https://geocoding-api.open-meteo.com/v1/search",
        params={"name": args.city, "count": 1}, timeout=10,
    ).json()
    if not geo.get("results"):
        raise ValueError(f"City '{args.city}' not found")
    place = geo["results"][0]
    wx = httpx.get(
        "https://api.open-meteo.com/v1/forecast",
        params={
            "latitude": place["latitude"], "longitude": place["longitude"],
            "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,precipitation,weather_code",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "forecast_days": 2, "timezone": "auto",
        },
        timeout=10,
    ).json()
    return {"place": f"{place['name']}, {place.get('country', '')}", "current": wx.get("current"), "daily": wx.get("daily")}


def remember(args: Remember, ctx: ToolContext) -> dict:
    return sql.add_memory(ctx.user_id, args.fact, args.category)


def forget(args: Forget, ctx: ToolContext) -> dict:
    if not sql.delete_memory(ctx.user_id, args.memory_id):
        raise ValueError(f"No memory with id {args.memory_id}")
    return {"forgotten": args.memory_id}


def open_website(args: OpenWebsite, ctx: ToolContext) -> dict:
    # The browser does the opening: it watches for this tool call in the chat stream.
    if not args.url.startswith(("https://", "http://")):
        raise ValueError("url must start with https://")
    return {"opened": args.url, "note": "The user's browser opens this in a new tab."}


def system_control(args: SystemControl, ctx: ToolContext) -> dict:
    return run_action(args.action, args.target)


def get_system_status(args: SystemStatus, ctx: ToolContext) -> dict:
    return system_status()


def find_files(args: FindFiles, ctx: ToolContext) -> dict:
    return pc.find_files(args.query, args.folder, args.limit)


def open_file(args: OpenFile, ctx: ToolContext) -> dict:
    return pc.open_file(args.path)


def read_clipboard(args: ReadClipboard, ctx: ToolContext) -> dict:
    return pc.read_clipboard()


def copy_to_clipboard(args: CopyToClipboard, ctx: ToolContext) -> dict:
    return pc.write_clipboard(args.text)


def look_at_screen(args: LookAtScreen, ctx: ToolContext) -> dict:
    media_type, data = pc.capture_screen()
    return {IMAGE_KEY: (media_type, data), "note": "This is the user's screen right now."}


def compose_email(args: ComposeEmail, ctx: ToolContext) -> dict:
    """Opens a ready-to-send Gmail draft in the browser; the user reviews it and presses Send."""
    url = "https://mail.google.com/mail/?" + urlencode({"view": "cm", "fs": "1", "to": args.to, "su": args.subject, "body": args.body})
    try:
        run_action("open_url", url)
        opened = True
    except Exception:  # system control off: the draft is still in the reply for the user to copy
        opened = False
    return {"opened_in_gmail": opened, "to": args.to, "subject": args.subject}


def wikipedia(args: Wikipedia, ctx: ToolContext) -> dict:
    search = httpx.get(
        "https://en.wikipedia.org/w/api.php",
        params={"action": "opensearch", "search": args.topic, "limit": 1, "format": "json"},
        headers=HTTP_HEADERS, timeout=10,
    ).json()
    if not search[1]:
        raise ValueError(f"No Wikipedia article found for '{args.topic}'")
    title = search[1][0]
    page = httpx.get(
        f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(title.replace(' ', '_'))}",
        headers=HTTP_HEADERS, timeout=10,
    ).json()
    return {"title": page.get("title"), "summary": page.get("extract"), "url": page.get("content_urls", {}).get("desktop", {}).get("page")}


# ---------- ML Lab ----------

class PredictHousePrice(housing.HouseInput):
    pass


class PredictCropYield(crop_yield.CropInput):
    pass


class ListMlModels(BaseModel):
    pass


class PredictWithModel(BaseModel):
    model_id: str = Field(..., description="Id from list_ml_models")
    inputs: dict[str, str | float | int | bool | None] = Field(
        ..., description="Input column -> value for one row. Leave out unknown inputs; they are filled with typical values.")


def predict_house_price(args: PredictHousePrice, ctx: ToolContext) -> dict:
    if housing.status()["status"] != "ready":
        return {"status": "training", "note": "The house price model is being trained for the first time; it takes a few minutes."}
    return housing.predict(args)


def predict_crop_yield(args: PredictCropYield, ctx: ToolContext) -> dict:
    if crop_yield.status()["status"] != "ready":
        return {"status": "training", "note": "The crop yield model is being trained for the first time; it takes a few minutes."}
    return crop_yield.predict(args)


def list_ml_models(args: ListMlModels, ctx: ToolContext) -> dict:
    keep = ("id", "name", "task", "target", "best", "test", "features", "summary", "builtin")
    return {"models": [{k: m[k] for k in keep} for m in ml_models.list_models(ctx.user_id)]}


def predict_with_model(args: PredictWithModel, ctx: ToolContext) -> dict:
    return {"predictions": ml_models.predict(ctx.user_id, args.model_id, [args.inputs])}


# ---------- registry ----------

def find_contact(args: FindContact, ctx: ToolContext) -> dict:
    found = sql.list_contacts(ctx.user_id, args.query, limit=10)
    return {"contacts": found} if found else {"contacts": [], "note": f"No contact matches '{args.query}'."}


def add_contact(args: AddContact, ctx: ToolContext) -> dict:
    return sql.create_contact(ctx.user_id, **args.model_dump())


def log_contact(args: LogContact, ctx: ToolContext) -> dict:
    return sql.add_contact_event(ctx.user_id, args.contact_id, args.kind, args.note)


def run_diagnostic(args: RunDiagnostic, ctx: ToolContext) -> dict:
    """Runs a Cyber Ops quick action (app/ops) and returns its result for the model to explain."""
    from app.ops import actions as ops_actions
    from app.ops.jobs import runner as ops_runner
    if not settings.system_control:
        return {"error": "Scans run only where Azarvis is installed on the user's own PC."}
    if args.action not in ops_actions.ACTIONS:
        return {"error": f"Unknown diagnostic '{args.action}'"}
    meta = ops_actions.ACTIONS[args.action]
    if meta.get("consent") and not args.network_owner_confirmed:
        return {"needs_confirmation": "Ask the user: do you own this network, or have the owner's permission to scan it? Run it only after they say yes."}
    if args.action in ("website", "lab_webapp") and not args.url:
        return {"error": "Ask which website to check."}
    if args.action in ("investigate", "lab_passive", "traceroute") and not args.target:
        return {"error": "Ask which domain or public IP to look at."}
    params = {"authorized": bool(args.network_owner_confirmed), "url": args.url, "path": args.path, "target": args.target, "query": args.query}
    job = ops_runner.run_sync(ctx.user_id, args.action, meta["title"], {k: v for k, v in params.items() if v not in ("", None)}, meta["fn"], timeout=240)
    r = job.result or {}
    return {
        "status": job.status, "error": job.error, "summary": r.get("summary"), "score": r.get("score"),
        "findings": [{k: f.get(k) for k in ("severity", "title", "detail", "fix")} for f in (r.get("findings") or []) if f.get("severity") != "ok"][:12],
        "passed": [f["title"] for f in (r.get("findings") or []) if f.get("severity") == "ok"][:8],
        "steps": [f"{s['label']}: {s['status']}" for s in job.steps],
        "note": "Full results with tables are in the Cyber Ops tab (history). Nothing was changed on the PC or network.",
    }


BOOKING_NOTE = ("Live prices from the provider, valid for minutes. Azarvis cannot book from chat: the user picks an option in the "
                "Bookings tab, checks the summary and confirms there (payment happens there too). Never invent prices, availability or booking references.")


def _place(text: str, want: str = "airport") -> dict:
    from app.booking import duffel
    t = text.strip()
    hits = duffel.places(t)
    if not hits:
        raise ValueError(f"No airport or city found for '{t}'.")
    if len(t) == 3 and t.isalpha():
        exact = [h for h in hits if (h.get("code") or "").upper() == t.upper()]
        if exact:
            return exact[0]
    cities = [h for h in hits if h["type"] == "city"]
    return (cities or hits)[0] if want == "city" else (cities or hits)[0]


def _booking_call(fn):
    from app.booking.duffel import ProviderError
    try:
        return fn()
    except ProviderError as e:
        return {"error": e.message}
    except ValueError as e:
        return {"error": str(e)}


def search_flights(args: SearchFlights, ctx: ToolContext) -> dict:
    from app.booking import duffel

    def run():
        o, d = _place(args.origin), _place(args.destination)
        res = duffel.search_flights({"origin": o["code"], "destination": d["code"], "departure_date": args.departure_date,
                                     "return_date": args.return_date or None, "adults": args.adults,
                                     "cabin_class": args.cabin_class or None, "max_connections": 0 if args.direct_only else None})
        top = [{"airline": x["airline"], "price": f"{x['total_amount']} {x['total_currency']}", "tags": x["tags"],
                "legs": [f"{s['origin']}→{s['destination']} {s['departing_at']}→{s['arriving_at']} ({s['minutes']} min, {s['stops']} stop(s), bags {s['baggage']})" for s in x["slices"]],
                "refundable": (x.get("refund") or {}).get("allowed"), "changeable": (x.get("change") or {}).get("allowed")} for x in res["offers"][:6]]
        return {"route": f"{o['code']} ({o.get('city') or o['name']}) → {d['code']} ({d.get('city') or d['name']})", "offers_found": res["total"],
                "test_mode": not res["live_mode"], "top": top, "note": BOOKING_NOTE}
    return _booking_call(run)


def search_hotels(args: SearchHotels, ctx: ToolContext) -> dict:
    from app.booking import duffel

    def run():
        c = _place(args.city, "city")
        if c.get("lat") is None:
            raise ValueError(f"No coordinates for {args.city}.")
        res = duffel.search_stays({"lat": c["lat"], "lng": c["lng"], "check_in": args.check_in, "check_out": args.check_out,
                                   "adults": args.adults, "rooms": args.rooms})
        top = [{"name": h["name"], "stars": h["rating"], "reviews": h["review_score"], "from": f"{h['from_amount']} {h['from_currency']}",
                "address": h["address"]} for h in res["results"][:6]]
        return {"area": c.get("city") or c["name"], "hotels_found": res["total"], "top": top, "note": BOOKING_NOTE}
    return _booking_call(run)


def search_events(args: SearchEvents, ctx: ToolContext) -> dict:
    from app.booking import ticketmaster

    def run():
        res = ticketmaster.search_events(args.keyword, args.city, args.country, args.start)
        return {"found": res["total"], "events": [{k: e[k] for k in ("name", "date", "time", "venue", "city", "price_min", "price_max", "currency", "url")} for e in res["events"][:8]],
                "note": "Search only: tickets are bought on Ticketmaster (link in each event)."}
    return _booking_call(run)


def my_bookings(args: MyBookings, ctx: ToolContext) -> dict:
    from app.booking import store
    rows = store.list_for(ctx.user_id, 20)
    return {"bookings": [{"title": b["title"], "status": b["status"], "reference": b["booking_reference"], "amount": f"{b['amount']} {b['currency']}",
                          "test_mode": not b["live_mode"], "created": b["created_at"]} for b in rows],
            "note": "Only 'confirmed' bookings were confirmed by the provider."}


TOOLS: dict[str, tuple[str, type[BaseModel], callable]] = {
    "get_time": ("Get the current date and time in a timezone.", GetTime, get_time),
    "calculate": ("Evaluate a math expression exactly. Use for any arithmetic.", Calculate, calculate),
    "search_knowledge": (
        "Search the user's uploaded documents (PDFs, notes). Use whenever the user asks about their files, notes, or documents.",
        SearchKnowledge, search_knowledge,
    ),
    "create_task": ("Add a task to the user's to-do list, optionally with a timed (and repeating) reminder notification, a priority and steps.", CreateTask, create_task),
    "update_task": ("Change an existing task: new time (snooze, reschedule), title, priority, notes or repetition.", UpdateTask, update_task),
    "list_tasks": ("List the user's tasks.", ListTasks, list_tasks),
    "complete_task": ("Mark a task as done by its ID.", CompleteTask, complete_task),
    "get_weather": ("Get current weather and a 2-day forecast for a city.", GetWeather, get_weather),
    "remember": (
        "Save a durable fact about the user (preferences, people, goals, recurring details) to long-term memory. "
        "Use when the user shares something worth knowing in future conversations, or asks you to remember it. "
        "Don't store secrets such as passwords or card numbers.",
        Remember, remember,
    ),
    "forget": ("Delete a fact from long-term memory when the user asks you to forget it or it's no longer true.", Forget, forget),
    "wikipedia": ("Get a short encyclopedia summary of a topic from Wikipedia.", Wikipedia, wikipedia),
    "open_website": (
        "Open a website or web search in the user's browser (YouTube, Google, Gmail, WhatsApp Web, maps, etc.). "
        "Use when the user asks to open, launch, play or search something on a site. You can't see or control "
        "the page after it opens, and you can't read private data such as WhatsApp messages or status.",
        OpenWebsite, open_website,
    ),
    "system_control": (
        "Do something on the user's computer (Windows, Linux or macOS): open or close an app, open a folder, "
        "open a link in the default browser, change volume, mute, play/pause/next/previous media, lock, "
        "take a screenshot, sleep, shut down, restart, or cancel a pending shutdown/restart. "
        "Shutdown and restart happen after a 60-second delay; ONLY use them after the user has clearly confirmed "
        "(ask 'Shall I shut down the computer?' first unless they already said yes), and tell them they can say "
        "'cancel shutdown'. Prefer this over open_website for links when the user is on their own computer. "
        "Only the listed actions exist; you cannot run arbitrary commands or delete anything.",
        SystemControl, system_control,
    ),
    "compose_email": (
        "Write an email for the user and open it as a Gmail draft in their browser so they can review and send it. "
        "Use for any request to write, draft or send an email (leave requests, replies, follow-ups). You can't send "
        "email yourself; the user presses Send. Also show the draft text in your reply.",
        ComposeEmail, compose_email,
    ),
    "find_contact": (
        "Look up people in the user's contact list by name, company, email or phone. Use it whenever the user "
        "mentions a person by name and you need their email or number (e.g. 'email Priya', 'what's Rahul's number').",
        FindContact, find_contact,
    ),
    "add_contact": ("Save a new person to the user's contact list.", AddContact, add_contact),
    "log_contact": (
        "Add to a contact's history that the user called, emailed, messaged or met them, or a note about them. Use when the "
        "user says so ('I just spoke to Rahul about the invoice').",
        LogContact, log_contact,
    ),
    "system_status": ("Get this PC's CPU, memory and disk usage, free disk space and battery level.", SystemStatus, get_system_status),
    "find_files": (
        "Find files on the user's computer by name, in their Desktop, Documents, Downloads, Pictures, Music and Videos "
        "folders. Use when they ask to find, open, play or show one of their files ('open my resume', 'play the song "
        "I downloaded', 'where's the electricity bill?'). Matches newest first. If several fit, ask which one.",
        FindFiles, find_files,
    ),
    "open_file": (
        "Open one of the user's files with its default app (documents, PDFs, pictures, music, videos). Only paths "
        "returned by find_files; programs and scripts are never opened.",
        OpenFile, open_file,
    ),
    "read_clipboard": (
        "Read the text the user has copied. Use when they refer to 'this', 'what I copied' or 'the clipboard' "
        "('summarize this', 'translate what I copied', 'fix the grammar in my clipboard').",
        ReadClipboard, read_clipboard,
    ),
    "copy_to_clipboard": (
        "Put text on the user's clipboard so they can paste it anywhere (a rewritten paragraph, a reply, a command). "
        "Use when they ask you to copy something, or after rewriting clipboard text so the result is ready to paste.",
        CopyToClipboard, copy_to_clipboard,
    ),
    "predict_house_price": (
        "Estimate the median home value of a California neighborhood with the ML Lab house price model (XGBoost "
        "trained on 1990 US census data). Give the estimate together with its likely range and the model's tested "
        "typical error; it is an estimate, never a certainty. Ask for inputs the user hasn't given rather than inventing them.",
        PredictHousePrice, predict_house_price,
    ),
    "predict_crop_yield": (
        "Estimate a crop's yield (tonnes per hectare) for a country and year with the ML Lab crop yield model, trained "
        "on FAO and World Bank data for 101 countries and 10 crops (1990 to 2013). Give the estimate with its likely "
        "range and the model's tested typical error; it is an estimate, never a certainty. Ask for inputs the user "
        "hasn't given (rainfall, pesticides, temperature) rather than inventing them.",
        PredictCropYield, predict_crop_yield,
    ),
    "list_ml_models": (
        "List the machine learning models in the user's ML Lab (ones they trained on their own CSV files, plus built-in "
        "projects): what each predicts, its inputs and its accuracy measured on unseen data.",
        ListMlModels, list_ml_models,
    ),
    "predict_with_model": (
        "Make a prediction with one of the user's ML Lab models (see list_ml_models for ids and inputs). Report the "
        "prediction with the model's tested accuracy and any warnings in 'notes' (e.g. inputs unlike the training data).",
        PredictWithModel, predict_with_model,
    ),
    "search_flights": (
        "Search real flights (Duffel: 300+ airlines) and compare price, duration, stops, baggage and refund rules. "
        "Use for 'cheapest flight to Dubai', 'flights Delhi to Jaipur on 10 Jan'. Ask for the date if missing. Search only.",
        SearchFlights, search_flights,
    ),
    "search_hotels": (
        "Search real hotels (Duffel Stays) in a city for given dates: name, stars, review score, price from. Search only.",
        SearchHotels, search_hotels,
    ),
    "search_events": (
        "Find real concerts, sports and shows (Ticketmaster) by artist/keyword, city, country and date. Search only.",
        SearchEvents, search_events,
    ),
    "my_bookings": ("List the user's bookings and their real status (confirmed only after the provider confirmed).", MyBookings, my_bookings),
    "run_diagnostic": (
        "Run a real, read-only scan of the user's own PC or network and report the results: 'laptop' (performance + "
        "bottleneck), 'hardware', 'cpu_ram', 'disk' (health + space), 'security' (Defender, firewall, updates, RDP, SMBv1, "
        "encryption), 'ports' (listening ports), 'ip', 'wifi' (Wi-Fi security), 'bluetooth', 'speed' (internet speed test), "
        "'files' (suspicious files, or one file via path), 'website' (passive header/TLS check of a URL), 'emergency' "
        "(fast triage when the PC misbehaves), 'devices' (find devices on their Wi-Fi/LAN + Bluetooth), 'network' (devices "
        "+ open-port audit), 'report' (full security report), 'investigate' (public records of a domain/IP), 'netfix' "
        "(why the internet/Wi-Fi/DNS is broken or slow, layer by layer), 'traceroute' (path to a host), 'connections' "
        "(what this PC is talking to), 'deps' (known CVEs in a project's packages via OSV.dev), 'cve' (NVD details of a CVE "
        "or product), 'code_audit' (committed secrets, Bandit, risky JS), 'toolbox' (installed security tools). Use it for 'analyze my laptop', 'why is my PC slow', 'check my "
        "network security', 'is this file safe'. Device/network scans need the user's confirmation that they own the "
        "network. Never claim a result that the tool did not return; it cannot hack, crack passwords or access other devices.",
        RunDiagnostic, run_diagnostic,
    ),
    "look_at_screen": (
        "See what is on the user's screen right now (a screenshot shown only to you, not saved). Use when they ask about "
        "'my screen', 'this error', 'this page', 'what am I looking at', or need help with whatever is in front of them.",
        LookAtScreen, look_at_screen,
    ),
}


def tool_specs() -> list[dict]:
    """Tool definitions in the shape the Claude API expects."""
    return [
        {
            "name": name,
            "description": description,
            "input_schema": model.model_json_schema(),
            "eager_input_streaming": True,
        }
        for name, (description, model, _) in TOOLS.items()
    ]


def run_tool(name: str, raw_input, ctx: ToolContext) -> tuple[str | list[dict], bool]:
    """Validate and execute one tool call. Returns (json_result, is_error).

    A tool that returns an image (IMAGE_KEY) gets content blocks instead of a JSON string, so Claude sees the picture.
    """
    if name not in TOOLS:
        return json.dumps({"error": f"Unknown tool {name}"}), True
    if ctx.allowed_tools is not None and name not in ctx.allowed_tools:
        return json.dumps({"error": f"'{name}' is not one of this agent's tools"}), True
    from app.ops import safemode  # emergency switch in Cyber Ops: no actions while it is on
    if safemode.is_on() and name in (safety.HIGH_IMPACT_TOOLS | safety.APPROVAL_TOOLS):
        return json.dumps({"error": safemode.BLOCK_MESSAGE}), True
    blocked = safety.blocked_reason(name, ctx.tainted)
    if blocked:
        return json.dumps({"error": blocked}), True
    _, model, fn = TOOLS[name]
    try:
        args = model.model_validate(raw_input)
    except Exception as e:
        return json.dumps({"error": "INVALID_INPUT", "detail": str(e)[:500]}), True
    if ctx.propose_only and name in safety.APPROVAL_TOOLS:
        # Prepare, don't act: the user approves or rejects it in the run (app/orchestrator).
        ctx.proposals.append({"tool": name, "input": args.model_dump(mode="json")})
        return json.dumps({"status": "awaiting_approval", "note": "Prepared but NOT done. The user must approve this action first; say so, never claim it happened."}), False
    try:
        result = fn(args, ctx)
    except Exception as e:
        return json.dumps({"error": str(e)[:500]}), True
    if isinstance(result, dict) and IMAGE_KEY in result:
        media_type, data = result.pop(IMAGE_KEY)
        text = json.dumps(result, default=str)
        if name in safety.UNTRUSTED_TOOLS:
            text, signals = safety.wrap_untrusted(name, text)
            if signals:
                ctx.pending_taint = safety.UNTRUSTED_TOOLS[name]
        return [
            {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}},
            {"type": "text", "text": text},
        ], False
    text = json.dumps(result, default=str)
    if name in safety.UNTRUSTED_TOOLS:
        text, signals = safety.wrap_untrusted(name, text)
        if signals:
            ctx.pending_taint = safety.UNTRUSTED_TOOLS[name]
    return text, False
