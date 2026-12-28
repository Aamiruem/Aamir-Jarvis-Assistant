"""Everyday requests answered in milliseconds without the AI: reminders and tasks, "what's on today",
sums and percentages, the time and the date, the weather, "remember that..." and how this PC is doing. They cost no credits and work when no AI key does.

answer(text, user_id) -> Instant, or None when the message is anything else, holds several requests
or isn't certain; then the AI answers as usual. Better None than a wrong guess.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from app.config import settings
from app.db import sql
from app.timeutil import now_local


@dataclass
class Instant:
    reply: str
    tool: str
    input: dict = field(default_factory=dict)


# ---------- times: "tomorrow at 5", "in 20 minutes", "every monday 9am", "on 5 jan" ----------

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_DAY = "|".join(DAYS)
_MONTH = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty five": 45, "half an": 0.5}
_COUNT = r"(\d{1,3}|half an|forty five|" + "|".join(k for k in _NUM if " " not in k) + ")"
_PART = {"morning": 9, "afternoon": 15, "evening": 18, "night": 21}
# After "at 5" only these may follow, so "a table at 5 star hotel" isn't a time.
_AFTER_HOUR = r"(?=\s*(?:$|[,.]|to\b|for\b|about\b|that\b|on\b|today\b|tomorrow\b|every\b|next\b|in the\b))"


@dataclass
class When:
    at: datetime | None = None  # local time
    repeat: str = ""
    rest: str = ""  # the text without the time


class Unclear(ValueError):
    """A time was meant but can't be read with certainty."""


def _month_day(now: datetime, day: int, month: str) -> datetime:
    number = MONTHS.index(month[:3].lower()) + 1
    try:
        date = now.replace(month=number, day=day)
        return date if date.date() >= now.date() else date.replace(year=now.year + 1)
    except ValueError as e:
        raise Unclear(str(e)) from None


def find_when(text: str, now: datetime | None = None) -> When:
    """The time in a sentence and the sentence without it. Raises Unclear rather than guess."""
    now = now or now_local()
    rest, day, repeat, hour, minute, today = text, None, "", None, 0, False

    def take(pattern: str):
        nonlocal rest
        m = re.search(pattern, rest, re.I)
        if m:
            rest = f"{rest[:m.start()]} {rest[m.end():]}"
        return m

    if re.search(r"\b(?:from|between)\s+\d.*\b(?:to|and|till|until)\s+\d|\bevery\s+(?:other|\d|few|hour|minute|half)|\bhourly\b|\b(?:before|after|until|till)\s+(?:\d|" + _DAY + r"|tomorrow)", text, re.I):
        raise Unclear("ranges and other rhythms")
    m = take(rf"\bin\s+{_COUNT}\s*(min(?:ute)?s?|hours?|hrs?|days?|weeks?)\b")
    if m:
        n = float(m[1]) if m[1].isdigit() else _NUM[m[1].lower()]
        unit = m[2].lower()
        if unit.startswith(("min", "h")):
            return When(now + timedelta(**{"minutes" if unit.startswith("min") else "hours": n}), "", rest)
        day = now + timedelta(days=n * (7 if unit.startswith("w") else 1))

    if take(r"\b(?:every\s+weekday|on\s+weekdays|weekdays)\b"):
        repeat = "weekdays"
    elif m := take(rf"\bevery\s+({_DAY})\b"):
        repeat, day = "weekly", now + timedelta(days=(DAYS.index(m[1].lower()) - now.weekday()) % 7)
    elif m := take(r"\bevery\s+(morning|afternoon|evening|night)\b"):
        repeat, hour = "daily", _PART[m[1].lower()]
    elif take(r"\b(?:every\s*day|daily)\b"):
        repeat = "daily"
    elif take(r"\b(?:every\s+week|weekly)\b"):
        repeat = "weekly"
    elif take(r"\b(?:every\s+month|monthly)\b"):
        repeat = "monthly"

    if day is None:
        if take(r"\bday\s+after\s+tomorrow\b"):
            day = now + timedelta(days=2)
        elif take(r"\btomorrow\b"):
            day = now + timedelta(days=1)
        elif take(r"\btonight\b"):
            day, hour, today = now, 21, True
        elif take(r"\btoday\b"):
            day, today = now, True
        elif take(r"\bnext\s+week\b"):
            day = now + timedelta(days=7)
        elif m := take(rf"\b(?:on|this|next|coming)\s+({_DAY})\b|\b({_DAY})\s*$|\b({_DAY})(?=\s+(?:at\s+)?\d)"):
            name = next(g for g in m.groups() if g).lower()
            day = now + timedelta(days=(DAYS.index(name) - now.weekday()) % 7 or 7)
        elif m := take(rf"\b(?:on\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH}\b"):
            day = _month_day(now, int(m[1]), m[2])
        elif m := take(rf"\b(?:on\s+)?{_MONTH}\s+(\d{{1,2}})(?:st|nd|rd|th)?\b"):
            day = _month_day(now, int(m[2]), m[1])

    part = take(r"\b(?:in\s+the\s+|this\s+)?(morning|afternoon|evening|night)\b") if day is not None or re.search(r"\b(?:in the|this)\s+(?:morning|afternoon|evening|night)\b", rest, re.I) else None
    explicit = True
    if m := take(r"\b(?:at\s+|by\s+|@\s*)?(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)(?!\w)"):
        hour, minute = int(m[1]), int(m[2] or 0)
        if not 1 <= hour <= 12:
            raise Unclear("hour")
        hour = hour % 12 + (12 if m[3].lower().startswith("p") else 0)
    elif m := take(r"\b(?:at\s+|by\s+)?(\d{1,2}):(\d{2})\b"):
        hour, minute = int(m[1]), int(m[2])
        if part and part[1].lower() != "morning" and hour < 12:
            hour += 12
    elif m := take(r"\b(?:at|by)\s+(\d{1,2})(?:\s*o'?clock)?" + _AFTER_HOUR):
        hour = int(m[1])
        if part and part[1].lower() != "morning" and hour < 12:
            hour += 12
        elif not part and 1 <= hour <= 6:  # "at 5" is the afternoon
            hour += 12
    elif take(r"\b(?:at\s+)?(?:noon|midday)\b"):
        hour = 12
    elif part:
        hour = _PART[part[1].lower()]
    elif hour is None:
        explicit = False
    if hour is not None and (hour > 23 or minute > 59):
        raise Unclear("time")
    if day is None and hour is None and not repeat:
        return When(rest=text)
    # Another time left over ("at 5pm and 7pm")? Then this isn't one simple reminder.
    if re.search(rf"\b\d{{1,2}}(?:[:.]\d{{2}})?\s*(?:am|pm)\b|\b(?:tomorrow|today|tonight|every|{_DAY})\b", rest, re.I):
        raise Unclear("two times")
    at = (day or now).replace(hour=9 if hour is None else hour, minute=minute, second=0, microsecond=0)
    if at <= now:
        if today or (day is not None and not repeat):
            if explicit:
                raise Unclear("already past")
            return When(rest=rest)  # "buy milk today" in the evening: a task without an alarm
        at += timedelta(days=7 if day is not None or repeat == "weekly" else 1)
    if repeat == "weekdays":
        while at.weekday() > 4:
            at += timedelta(days=1)
    return When(at, repeat, rest)


def say_when(dt: datetime, now: datetime | None = None) -> str:
    now = now or now_local()
    days = (dt.date() - now.date()).days
    day = "today" if days == 0 else "tomorrow" if days == 1 else f"{dt.strftime('%A')}, {dt.day} {dt.strftime('%B')}"
    return f"{day} at {dt.strftime('%I:%M %p').lstrip('0')}"


# ---------- tasks and reminders ----------

_HELLO = re.compile(r"^(?:(?:hello|hi|hey|ok|okay)\b[\s,]*)?(?:(?:azarvis|jarvis)\b[\s,]*)?(?:(?:please|can you|could you|will you|kindly)\s+)*", re.I)
_VERB = r"(?:remind|add|tell|show|open|send|e-?mail|message|check|set|schedule|play|search|find|write|draft|give|what|who|how|when|where|book|create)"
_SEVERAL = re.compile(rf"[;\n]|\?.+|(?:,|\band\b|\bthen\b|\balso\b|\.)\s*(?:also\s+|then\s+|please\s+)?{_VERB}\b", re.I)
_REMIND = re.compile(r"^(?:remind me|(?:set|create|add|make)\s+(?:me\s+)?(?:a\s+|an\s+)?(?:new\s+)?(?:reminder|alarm)|schedule(?:\s+(?:a|an|the|my))?)\b", re.I)
_ADD = re.compile(r"^(?:add|create|make|new)\s+(?:a\s+|an\s+)?(?:new\s+)?(?:task|to-?do)\b\s*[:,-]?\s*(.+)$", re.I)
_ADD_TO = re.compile(r"^(?:add|put)\s+(.+?)\s+(?:to|on|in)\s+(?:my\s+|the\s+)?(?:tasks?|to-?dos?|task list|to-?do list|list)\b(.*)$", re.I)
_VAGUE = re.compile(r"^(?:this|that|it|him|her|them|these|those|something)$|^(?:when|whenever|if|before|after|what|who|where|why|how|which|of)\b|\b(?:about|on)\s+(?:this|that|it)$", re.I)
_REPEAT = {"daily": "every day", "weekdays": "every weekday", "weekly": "every week", "monthly": "every month"}


def _title(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip(" ,.:;-!?")
    text = re.sub(r"^(?:to|that|about|for|called|on|at)(?:\s+|$)", "", text, flags=re.I)
    text = re.sub(r"\s+(?:on|at|by|for|please)$", "", text, flags=re.I).strip(" ,.:;-")
    return text[:1].upper() + text[1:]


def read_task(text: str, now: datetime | None = None) -> tuple[str, When]:
    """A task typed in one line ("Call the bank tomorrow 11am"): its title and time. Text without a
    clear time stays exactly as typed."""
    try:
        when = find_when(text, now)
    except Unclear:
        return text.strip(), When(rest=text)
    title = _title(when.rest) if when.at else ""
    return (title, when) if title else (text.strip(), When(rest=text))


def _add_task(t: str, user_id: str, now: datetime) -> Instant | None:
    reminder = _REMIND.match(t)
    if reminder:
        body = t[reminder.end():]
    elif m := _ADD.match(t):
        body = m[1]
    elif m := _ADD_TO.match(t):
        body = f"{m[1]} {m[2]}"
    else:
        return None
    if _SEVERAL.search(body):
        return None
    when = find_when(body, now)
    title = _title(when.rest) or ("Alarm" if when.at and "alarm" in t.lower() else "")
    if not title or len(title) > 200 or _VAGUE.search(title):
        return None
    if reminder and reminder[0].lower().startswith("schedule") and not when.at:
        return None  # "schedule a post": the AI asks what is meant
    at = when.at.astimezone(timezone.utc) if when.at else None
    task = sql.create_task(user_id, title, None, at, repeat=when.repeat)
    if when.at:
        often = f", then {_REPEAT[when.repeat]}" if when.repeat else ""
        reply = f"Done. I'll remind you {say_when(when.at, now)}{often}: {title}."
    else:
        reply = f"Added to your tasks: {title}." + (' For an alert, say when, like "at 6 pm".' if reminder else "")
    return Instant(reply, "create_task", {"title": title, "remind_at": task["remind_at"], "repeat": when.repeat})


_LIST = re.compile(
    r"^(?:(?:show|list|read|tell|give)\s+(?:me\s+)?|what(?:'s|s| is| are)\s+(?:on\s+)?)?(?:all\s+)?my\s+(?:open\s+|pending\s+)?"
    r"(?:tasks?|to-?dos?|(?:task|to-?do)\s+list|reminders?|schedule|agenda)(?:\s+(?:for\s+)?(today|tomorrow))?$"
    r"|^what(?:'s| do i have| have i got)\s+(?:on\s+|to do\s+|planned\s+)?(?:for\s+)?(today|tomorrow)$", re.I)


def _local(iso: str | None, now: datetime) -> datetime | None:
    if not iso:
        return None
    dt = datetime.fromisoformat(iso)
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(now.tzinfo)


def _list_tasks(t: str, user_id: str, now: datetime) -> Instant | None:
    m = _LIST.match(t)
    if not m:
        return None
    day = (m[1] or m[2] or "").lower()
    rows = [(x["title"], _local(x.get("remind_at"), now)) for x in sql.list_tasks(user_id)]
    if day:
        date = (now + timedelta(days=day == "tomorrow")).date()
        rows = [r for r in rows if r[1] and (r[1].date() == date or (day == "today" and r[1].date() < date))]
    rows.sort(key=lambda r: (r[1] is None, r[1] or now))
    if not rows:
        return Instant(f"Nothing scheduled for {day}." if day else "You have no open tasks.", "list_tasks")
    lines = [f"- {title}" + (f" ({'overdue, ' if at < now else ''}{say_when(at, now)})" if at else "") for title, at in rows[:15]]
    more = f"\n\nAnd {len(rows) - 15} more in Tasks." if len(rows) > 15 else ""
    head = f"{len(rows)} {'task' if len(rows) == 1 else 'tasks'}" + (f" for {day}" if day else "")
    return Instant(f"{head}:\n\n" + "\n".join(lines) + more, "list_tasks")


_DONE = re.compile(r"^(?:mark|set)\s+(.+?)\s+(?:as\s+)?(?:done|complete|completed|finished)$|^(?:i\s+(?:have\s+|just\s+)?|i've\s+)(?:finished|completed)\s+(.+)$|^(?:complete|tick off)\s+(?:the\s+)?task\s+(.+)$", re.I)


def _finish_task(t: str, user_id: str) -> Instant | None:
    m = _DONE.match(t)
    if not m:
        return None
    name = re.sub(r"^(?:my|the)\s+|\s+task$", "", next(g for g in m.groups() if g).strip(), flags=re.I).lower()
    found = [x for x in sql.list_tasks(user_id) if len(name) > 2 and name in x["title"].lower()]
    if len(found) != 1:
        return None
    sql.set_task_done(user_id, found[0]["id"])
    return Instant(f"Marked as done: {found[0]['title']}.", "complete_task", {"task_id": found[0]["id"]})


# ---------- sums ----------

_ASK = r"^(?:what(?:'s|s| is)|calculate|compute|work out|how much is|solve)\s+"
_N = r"(?:rs\.?\s*|inr\s*|₹\s*|\$\s*)?(\d[\d,]*(?:\.\d+)?)"
_PCT = re.compile(rf"^(\d+(?:\.\d+)?)\s*(?:%|percent)\s*(gst|tax|vat|tip|discount|off)?\s*(?:of|on|for)\s+{_N}$", re.I)
_ADD_PCT = re.compile(rf"^add\s+(\d+(?:\.\d+)?)\s*(?:%|percent)\s*(gst|tax|vat|tip)?\s*(?:to|on)\s+{_N}$", re.I)


def _number(value: float, indian: bool) -> str:
    text = f"{round(value, 2):.2f}".rstrip("0").rstrip(".") if abs(value) >= 1 or value == 0 else f"{value:.6g}"
    if "e" in text:
        return text
    sign, text = ("-", text[1:]) if text.startswith("-") else ("", text)
    whole, _, part = text.partition(".")
    if indian and len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        whole = re.sub(r"(?<=\d)(?=(?:\d\d)+$)", ",", head) + "," + tail
    else:
        whole = f"{int(whole):,}"
    return sign + whole + (f".{part}" if part else "")


def _sum(t: str) -> Instant | None:
    asked = re.match(_ASK, t, re.I)
    q = re.sub(_ASK, "", t, flags=re.I).rstrip(" =?.").strip()
    indian = bool(re.search(r"\d{1,2},\d{2},\d{3}", q))
    if m := _PCT.match(q) or _ADD_PCT.match(q):
        pct, kind, base = float(m[1]), (m[2] or "").lower(), float(m[3].replace(",", ""))
        part = base * pct / 100
        fmt = lambda v: _number(v, indian)  # noqa: E731
        label = {"gst": "GST", "vat": "VAT"}.get(kind, kind)
        if kind in ("discount", "off"):
            reply = f"{fmt(pct)}% off {fmt(base)} saves {fmt(part)}, so you pay {fmt(base - part)}."
        elif kind or q.lower().startswith("add"):
            reply = f"{fmt(pct)}% {label + ' ' if label else ''}on {fmt(base)} is {fmt(part)}. The total is {fmt(base + part)}."
        else:
            reply = f"{fmt(pct)}% of {fmt(base)} is {fmt(part)}."
        return Instant(reply, "calculate", {"expression": q})
    # A bare "10-12" may be a date or a range, so a lone minus counts only when asked as a sum.
    if len(q) > 120 or re.search(r"\d{4}-\d\d-\d\d|\d+/\d+/\d+", q) or not re.fullmatch(r"[\d\s.,+\-*/x×÷()]+", q) or not re.search(r"\d\s*[+\-*/x×÷]\s*[\d(.]", q) or not (asked or re.search(r"[+*x×÷]", q)):
        return None
    from app.agent.tools import _eval
    code = re.sub(r"(?<=\d),(?=\d{2,3})", "", q).replace("x", "*").replace("×", "*").replace("÷", "/")
    if "," in code or "**" in code or "//" in code:
        return None
    try:
        value = _eval(ast.parse(code.strip(), mode="eval").body)
    except ZeroDivisionError:
        return Instant("Dividing by zero has no answer.", "calculate", {"expression": q})
    except (SyntaxError, ValueError, TypeError, OverflowError):
        return None
    return Instant(f"{q} = {_number(value, indian)}", "calculate", {"expression": q})


def _clock(t: str, now: datetime) -> Instant | None:
    if re.fullmatch(r"(?:what(?:'s|s| is)\s+the\s+(?:current\s+)?time|what\s+time\s+is\s+it|current\s+time|time)(?:\s+(?:right\s+)?now)?", t, re.I):
        return Instant(f"It's {now.strftime('%I:%M %p').lstrip('0')}.", "get_current_time")
    if re.fullmatch(r"what(?:'s|s| is)\s+(?:the\s+date|today's\s+date)(?:\s+today)?|what\s+(?:day|date)\s+is\s+(?:it|today)(?:\s+today)?|today's\s+date", t, re.I):
        return Instant(f"Today is {now.strftime('%A')}, {now.day} {now.strftime('%B %Y')}.", "get_current_time")
    return None


_CITY = r"([A-Za-z][A-Za-z .'-]{1,40}?)"
_WEATHER = re.compile(rf"^(?:(?:what(?:'s|s| is)|how(?:'s|s| is)|tell me|show me|check|get)\s+)?(?:the\s+)?(?:current\s+)?(?:weather|temperature)(?:\s+(?:like|report|forecast|update))?\s+(?:in|of|for|at)\s+{_CITY}(?:\s+(?:today|now|right now))?$", re.I)
_SKY = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "foggy", 48: "foggy"}


def _sky(code: int | None) -> str:
    if code is None:
        return ""
    if code in _SKY:
        return _SKY[code]
    return "drizzle" if code < 60 else "rain" if code < 70 else "snow" if code < 80 else "rain showers" if code < 85 else "snow showers" if code < 90 else "thunderstorm"


def _weather(t: str, user_id: str) -> Instant | None:
    m = _WEATHER.match(t)
    if not m or re.search(r"\b(?:and|or|my|this|here|tomorrow|week|next)\b", m[1], re.I):
        return None
    from app.agent.tools import GetWeather, ToolContext, get_weather
    try:
        w = get_weather(GetWeather(city=m[1].strip()), ToolContext(user_id=user_id))
        now, day = w["current"], w["daily"]
        sky = _sky(now.get("weather_code"))
        reply = (f"{w['place']}: {round(now['temperature_2m'])}°C" + (f", {sky}" if sky else "") + f". Humidity {round(now['relative_humidity_2m'])}%, wind {round(now['wind_speed_10m'])} km/h. "
                 f"Today {round(day['temperature_2m_min'][0])} to {round(day['temperature_2m_max'][0])}°C, {day['precipitation_probability_max'][0] or 0}% chance of rain.")
    except Exception:  # unknown place, or the weather service didn't answer: the AI explains or looks elsewhere
        return None
    return Instant(reply, "get_weather", {"city": m[1].strip()})


_REMEMBER = re.compile(r"^(?:remember|note|keep in mind)\s+that\s+(.{4,300})$", re.I)


def _remember(t: str, user_id: str) -> Instant | None:
    m = _REMEMBER.match(t)
    if not m or _SEVERAL.search(m[1]) or _VAGUE.search(m[1]):
        return None
    try:
        saved = sql.add_memory(user_id, m[1][:1].upper() + m[1][1:])
    except ValueError as e:  # a password or card number, or memory is full
        return Instant(str(e), "remember")
    return Instant(f"{'I already knew that' if saved.get('existing') else 'I will remember that'}: {saved['fact']}", "remember", {"fact": saved["fact"]})


_PC = re.compile(r"^(?:(?:what(?:'s|s| is)|how(?:'s|s| is)|how much|check|show|tell me)\s+)?(?:me\s+)?(?:is\s+)?(?:my\s+|the\s+)?(?:(?:pc|laptop|computer|system)(?:'s)?\s+)?(battery|cpu|ram|memory|disk|storage|disk space|status|health)(?:\s+(?:level|usage|status|percentage|percent|left|space|health|doing))*(?:\s+(?:of|on|in)\s+(?:my|the|this)\s+(?:pc|laptop|computer))?$", re.I)


def _pc_status(t: str) -> Instant | None:
    m = _PC.match(t)
    what = (m[1] if m else "").lower()
    pc_named = re.search(r"\b(?:pc|laptop|computer|system)\b", t, re.I)
    if not m or not settings.system_control or (what not in ("battery", "cpu", "ram") and not pc_named):
        return None  # "memory" alone means what Azarvis remembers, "status" could be anything
    from app.system_control import system_status
    try:
        s = system_status()
    except Exception:
        return None
    parts = []
    whole = what in ("status", "health")
    if (whole or what == "battery") and s.get("battery") is not None:
        parts.append(f"Battery {round(s['battery'])}%" + (", charging" if s.get("charging") else ""))
    if (whole or what == "cpu") and s.get("cpu") is not None:
        parts.append(f"CPU {round(s['cpu'])}%")
    if (whole or what in ("ram", "memory")) and s.get("ram") is not None:
        parts.append(f"memory {round(s['ram'])}% used")
    if (whole or what in ("disk", "storage", "disk space")) and s.get("disk") is not None:
        parts.append(f"disk {round(s['disk'])}% full, {s.get('disk_free_gb')} GB free")
    return Instant((lambda r: r[:1].upper() + r[1:])("; ".join(parts)) + ".", "system_status") if parts else None


def answer(text: str, user_id: str, now: datetime | None = None) -> Instant | None:
    text = text.strip().replace("’", "'")
    if len(text) > 240:
        return None
    now = now or now_local()
    t = _HELLO.sub("", text, count=1).strip()
    t = re.sub(r"[\s,]*(?:please|thanks|thank you)?[\s.!?]*$", "", t, flags=re.I)
    try:
        return _clock(t, now) or _sum(t) or _list_tasks(t, user_id, now) or _finish_task(t, user_id) or _add_task(t, user_id, now) \
            or _remember(t, user_id) or _pc_status(t) or _weather(t, user_id)
    except Unclear:
        return None
