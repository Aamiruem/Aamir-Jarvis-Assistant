"""Vision, NLP, tasks, memory, notifications, account and analytics endpoints."""
import asyncio
from datetime import timezone
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app import assist
from app.agent.instant import read_task
from app.cv import vision
from app.db import sql
from app.llm.claude import friendly_error
from app.mind.state import tracker as mood_tracker
from app.mllab import registry as mllab_registry
from app.nlp.analyzer import analyze
from app.nlp.intent import get_classifier
from app.orchestrator.runner import runner
from app.rag.store import get_store
from app.security import Caller, get_caller, require_admin
from app.storage.s3 import delete_user_files
from app.timeutil import parse_when

router = APIRouter()

ALLOWED_IMAGES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
MAX_IMAGE = 10 * 1024 * 1024


# ---------- Vision ----------

@router.post("/vision/analyze", tags=["vision"])
async def analyze_image(file: UploadFile = File(...), question: str = Form(""), use_llm: bool = Form(True), mode: str = Form("describe")):
    """mode: what to do with the picture (vision.MODES): describe, text, objects, document, translate or explain."""
    if mode not in vision.MODES:
        raise HTTPException(422, f"mode must be one of: {', '.join(vision.MODES)}")
    if file.content_type not in ALLOWED_IMAGES:
        raise HTTPException(415, f"Unsupported image type {file.content_type}")
    data = await file.read()
    if len(data) > MAX_IMAGE:
        raise HTTPException(413, "Image too large (10 MB max)")
    try:
        img = vision.decode(data)
    except ValueError as e:
        raise HTTPException(422, str(e))
    result = {"faces": vision.detect_faces(img), "stats": vision.image_stats(img)}
    if use_llm:
        try:
            result["description"] = await vision.describe_image(data, file.content_type, question[:1000] or None, mode)
        except Exception as e:  # what was found on this PC is still worth showing
            result["ai_error"] = friendly_error(e)
    return result


# ---------- NLP ----------

class TextIn(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


@router.post("/nlp/analyze", tags=["nlp"])
async def nlp_analyze(body: TextIn):
    return analyze(body.text)


@router.post("/nlp/retrain", tags=["nlp"], dependencies=[Depends(require_admin)])
async def nlp_retrain():
    await asyncio.to_thread(get_classifier().retrain)
    return {"status": "retrained"}


# ---------- Contacts (SQL CRUD) ----------

class ContactIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    phone: str | None = Field(None, max_length=40)
    email: str | None = Field(None, max_length=254)
    company: str | None = Field(None, max_length=120)
    notes: str | None = Field(None, max_length=500)
    favorite: bool = False
    tags: list[str] = Field([], max_length=12)
    birthday: str | None = Field(None, max_length=10)  # YYYY-MM-DD or MM-DD


class ContactPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    phone: str | None = Field(None, max_length=40)
    email: str | None = Field(None, max_length=254)
    company: str | None = Field(None, max_length=120)
    notes: str | None = Field(None, max_length=500)
    favorite: bool | None = None
    tags: list[str] | None = Field(None, max_length=12)
    birthday: str | None = Field(None, max_length=10)


class ContactImport(BaseModel):
    contacts: list[ContactIn] = Field(min_length=1, max_length=1000)


class ContactEventIn(BaseModel):
    kind: Literal["call", "email", "message", "meeting", "note"]
    note: str = Field("", max_length=1000)


class DraftIn(BaseModel):
    purpose: str = Field(min_length=2, max_length=1000)
    channel: Literal["email", "whatsapp"] = "email"


def _own(fn, *args):
    """Runs a per-contact query; someone else's (or a missing) contact is a 404, bad input a 422."""
    try:
        return fn(*args)
    except LookupError:
        raise HTTPException(404, "Contact not found")
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.get("/contacts", tags=["contacts"])
async def get_contacts(q: str = "", caller: Caller = Depends(get_caller)):
    return sql.list_contacts(caller.user_id, q[:100])


@router.post("/contacts", tags=["contacts"])
async def post_contact(c: ContactIn, caller: Caller = Depends(get_caller)):
    try:
        return sql.create_contact(caller.user_id, **c.model_dump())
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.post("/contacts/import", tags=["contacts"])
async def import_contacts(body: ContactImport, caller: Caller = Depends(get_caller)):
    try:
        return sql.import_contacts(caller.user_id, [c.model_dump() for c in body.contacts])
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.get("/contacts/{contact_id}/history", tags=["contacts"])
async def contact_history(contact_id: int, caller: Caller = Depends(get_caller)):
    return _own(sql.contact_history, caller.user_id, contact_id)


@router.post("/contacts/{contact_id}/history", tags=["contacts"])
async def add_contact_event(contact_id: int, e: ContactEventIn, caller: Caller = Depends(get_caller)):
    return _own(sql.add_contact_event, caller.user_id, contact_id, e.kind, e.note)


@router.delete("/contacts/{contact_id}/history/{event_id}", tags=["contacts"])
async def remove_contact_event(contact_id: int, event_id: int, caller: Caller = Depends(get_caller)):
    if not sql.delete_contact_event(caller.user_id, contact_id, event_id):
        raise HTTPException(404, "Entry not found")
    return {"deleted": event_id}


@router.post("/contacts/{contact_id}/draft", tags=["contacts"])
async def draft_message(contact_id: int, body: DraftIn, caller: Caller = Depends(get_caller)):
    """A message written for this contact. Nothing is sent: the user opens it in their mail app or WhatsApp."""
    _own(sql.contact_history, caller.user_id, contact_id, 1)
    try:
        return await assist.draft_message(caller.user_id, contact_id, body.purpose, body.channel)
    except Exception as e:
        raise HTTPException(502, friendly_error(e))


@router.patch("/contacts/{contact_id}", tags=["contacts"])
async def patch_contact(contact_id: int, p: ContactPatch, caller: Caller = Depends(get_caller)):
    try:
        contact = sql.update_contact(caller.user_id, contact_id, **p.model_dump(exclude_unset=True))
    except ValueError as e:
        raise HTTPException(422, str(e))
    if contact is None:
        raise HTTPException(404, "Contact not found")
    return contact


@router.delete("/contacts/{contact_id}", tags=["contacts"])
async def remove_contact(contact_id: int, caller: Caller = Depends(get_caller)):
    if not sql.delete_contact(caller.user_id, contact_id):
        raise HTTPException(404, "Contact not found")
    return {"deleted": contact_id}


# ---------- Tasks & reminders (SQL CRUD) ----------

Priority = Literal["high", "normal", "low"]
Repeat = Literal["", "daily", "weekdays", "weekly", "monthly"]


class SubtaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    done: bool = False


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    due: str | None = Field(None, max_length=80)
    remind_at: str | None = None  # ISO-8601
    priority: Priority = "normal"
    notes: str = Field("", max_length=2000)
    subtasks: list[SubtaskIn] = Field([], max_length=30)
    repeat: Repeat = ""
    contact_id: int | None = None  # a follow-up with this contact
    read_time: bool = False  # find the time in the title: "Call the bank tomorrow 11am"


class TaskPatch(BaseModel):
    done: bool | None = None
    title: str | None = Field(None, min_length=1, max_length=300)
    due: str | None = Field(None, max_length=80)
    remind_at: str | None = None
    priority: Priority | None = None
    notes: str | None = Field(None, max_length=2000)
    subtasks: list[SubtaskIn] | None = Field(None, max_length=30)
    repeat: Repeat | None = None


@router.get("/tasks", tags=["tasks"])
async def get_tasks(include_done: bool = False, caller: Caller = Depends(get_caller)):
    return sql.list_tasks(caller.user_id, include_done)


@router.post("/tasks", tags=["tasks"])
async def post_task(t: TaskIn, caller: Caller = Depends(get_caller)):
    fields = t.model_dump(include={"priority", "notes", "subtasks", "repeat", "contact_id"})
    title, at = t.title, None
    if t.read_time and not (t.due or t.remind_at or t.repeat):
        title, when = read_task(t.title)
        at, fields["repeat"] = when.at and when.at.astimezone(timezone.utc), when.repeat
    try:
        return sql.create_task(caller.user_id, title, t.due, at or parse_when(t.remind_at), **fields)
    except LookupError:
        raise HTTPException(404, "Contact not found")
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.post("/tasks/prioritize", tags=["tasks"])
async def prioritize(caller: Caller = Depends(get_caller)):
    """Suggests what to do first. Changes nothing; the screen applies what the user accepts."""
    return await assist.prioritize_tasks(caller.user_id)


class BreakdownIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    notes: str = Field("", max_length=2000)


@router.post("/tasks/breakdown", tags=["tasks"])
async def breakdown(body: BreakdownIn, caller: Caller = Depends(get_caller)):
    """Suggests the steps of a task."""
    try:
        return {"steps": await assist.break_down_task(body.title, body.notes)}
    except Exception as e:
        raise HTTPException(502, friendly_error(e))


@router.patch("/tasks/{task_id}", tags=["tasks"])
async def patch_task(task_id: int, p: TaskPatch, caller: Caller = Depends(get_caller)):
    fields = p.model_dump(exclude_unset=True)
    done = fields.pop("done", None)
    for key in ("title", "priority", "notes", "subtasks", "repeat"):  # these can be changed, not removed
        if fields.get(key, "") is None:
            del fields[key]
    try:
        if "remind_at" in fields:
            fields["remind_at"] = parse_when(fields["remind_at"])
        task = sql.update_task(caller.user_id, task_id, **fields)
    except ValueError as e:
        raise HTTPException(422, str(e))
    if task is not None and done is not None:
        task = sql.set_task_done(caller.user_id, task_id, done)
    if task is None:
        raise HTTPException(404, "Task not found")
    return task


@router.delete("/tasks/{task_id}", tags=["tasks"])
async def remove_task(task_id: int, caller: Caller = Depends(get_caller)):
    if not sql.delete_task(caller.user_id, task_id):
        raise HTTPException(404, "Task not found")
    return {"deleted": task_id}


# ---------- Notifications ----------

class ReadIds(BaseModel):
    ids: list[int] = Field(max_length=200)


@router.get("/notifications", tags=["notifications"])
async def notifications(unread_only: bool = False, caller: Caller = Depends(get_caller)):
    # A hosted service sleeps between requests, so the reminder loop may have missed one: catch up here.
    await asyncio.to_thread(sql.fire_due_reminders)
    return sql.list_notifications(caller.user_id, unread_only)


@router.post("/notifications/read", tags=["notifications"])
async def read_notifications(body: ReadIds, caller: Caller = Depends(get_caller)):
    return {"marked": sql.mark_notifications_read(caller.user_id, body.ids)}


# ---------- Long-term memory ----------

Category = Literal["personal", "preference", "work", "people", "goal", "health", "other"]


class MemoryIn(BaseModel):
    fact: str = Field(min_length=1, max_length=500)
    category: Category | None = None  # None = worked out from the words
    pinned: bool = False


class MemoryPatch(BaseModel):
    fact: str | None = Field(None, min_length=1, max_length=500)
    category: Category | None = None
    pinned: bool | None = None


class MemoryImport(BaseModel):
    memories: list[MemoryIn] = Field(min_length=1, max_length=200)


class SuggestIn(BaseModel):
    text: str = Field("", max_length=30_000)  # empty = look at the recent chats


@router.get("/memories", tags=["memory"])
async def memories(caller: Caller = Depends(get_caller)):
    return sql.list_memories(caller.user_id)


@router.post("/memories", tags=["memory"])
async def add_memory(m: MemoryIn, caller: Caller = Depends(get_caller)):
    try:
        return sql.add_memory(caller.user_id, m.fact, m.category, m.pinned)
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.post("/memories/import", tags=["memory"])
async def import_memories(body: MemoryImport, caller: Caller = Depends(get_caller)):
    """Adds many facts. Repeats and anything that looks like a secret are left out, and counted."""
    added, skipped, problems = 0, 0, []
    for m in body.memories:
        try:
            if sql.add_memory(caller.user_id, m.fact, m.category, m.pinned).get("existing"):
                skipped += 1
            else:
                added += 1
        except ValueError as e:
            skipped += 1
            if str(e) not in problems:
                problems.append(str(e))
    return {"added": added, "skipped": skipped, "problems": problems[:3]}


@router.post("/memories/suggest", tags=["memory"])
async def suggest_memories(body: SuggestIn, caller: Caller = Depends(get_caller)):
    """Facts worth remembering, found in recent chats or the given text. Saved only when the user accepts one."""
    try:
        return {"suggestions": await assist.suggest_memories(caller.user_id, body.text)}
    except Exception as e:
        raise HTTPException(502, friendly_error(e))


@router.patch("/memories/{memory_id}", tags=["memory"])
async def patch_memory(memory_id: int, p: MemoryPatch, caller: Caller = Depends(get_caller)):
    try:
        memory = sql.update_memory(caller.user_id, memory_id, **p.model_dump(exclude_unset=True))
    except ValueError as e:
        raise HTTPException(409, str(e))
    if memory is None:
        raise HTTPException(404, "Memory not found")
    return memory


@router.delete("/memories/{memory_id}", tags=["memory"])
async def delete_memory(memory_id: int, caller: Caller = Depends(get_caller)):
    if not sql.delete_memory(caller.user_id, memory_id):
        raise HTTPException(404, "Memory not found")
    return {"deleted": memory_id}


# ---------- Account ----------

@router.delete("/me/data", tags=["account"])
async def delete_my_data(caller: Caller = Depends(get_caller)):
    """Erase everything the AI service holds for this user (called when an account is deleted)."""
    runner.forget_user(caller.user_id)
    return {
        **sql.delete_user_data(caller.user_id),
        "rag_chunks": get_store().delete_user(caller.user_id),
        "files": delete_user_files(caller.user_id),
        "ml_models": mllab_registry.delete_user(caller.user_id) or "deleted",
        "mood": mood_tracker.clear(caller.user_id) or "forgotten",
    }


# ---------- Analytics ----------

@router.get("/stats", tags=["analytics"])
async def my_stats(caller: Caller = Depends(get_caller)):
    return sql.chat_stats(caller.user_id)


@router.get("/admin/stats", tags=["analytics"], dependencies=[Depends(require_admin)])
async def global_stats():
    return sql.chat_stats(None)
