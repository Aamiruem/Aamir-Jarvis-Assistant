"""SQL layer (SQLAlchemy 2.0).

SQLite by default, PostgreSQL when DATABASE_URL=postgresql+psycopg://user:pass@host/db.
SQL holds *structured* data: tasks, reminders, memories, notifications and chat
analytics. Free-form conversation history lives in MongoDB (see backend/express-api/), so you
get to compare SQL and NoSQL.

Every row carries a user_id, and every query filters on it: one user can never
read or change another user's data.

Times are stored in UTC. (SQLite drops the timezone, so values read back are
treated as UTC by _aware().) New columns are added to an existing database by
init_db(), so an update never loses data; anything beyond adding columns needs a
migration tool such as Alembic.
"""
import json
import re
from calendar import monthrange
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import DateTime, Float, Integer, String, Text, create_engine, delete, func, inspect, or_, select, text
from sqlalchemy.schema import CreateColumn
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from app.config import settings

_url = settings.sqlalchemy_url
engine = create_engine(
    _url,
    connect_args={"check_same_thread": False} if _url.startswith("sqlite") else {},
    # A hosted Postgres closes idle connections: test each one before using it.
    **({} if _url.startswith("sqlite") else {"pool_pre_ping": True, "pool_recycle": 280}),
)
SessionLocal = sessionmaker(engine, expire_on_commit=False)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    dt = _aware(dt)
    return dt.isoformat(timespec="seconds") if dt else None


class Base(DeclarativeBase):
    pass


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(300))
    due: Mapped[str | None] = mapped_column(String(80), nullable=True)
    remind_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    reminded: Mapped[bool] = mapped_column(default=False)
    done: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    priority: Mapped[str] = mapped_column(String(10), default="normal", server_default="normal")  # PRIORITIES
    notes: Mapped[str] = mapped_column(String(2000), default="", server_default="")
    subtasks: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")  # JSON: [{"title", "done"}]
    repeat: Mapped[str] = mapped_column(String(10), default="", server_default="")  # REPEATS
    contact_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # a follow-up with this person
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "due": self.due,
            "remind_at": _iso(self.remind_at),
            "done": self.done,
            "created_at": _iso(self.created_at),
            "priority": self.priority,
            "notes": self.notes,
            "subtasks": json.loads(self.subtasks or "[]"),
            "repeat": self.repeat,
            "contact_id": self.contact_id,
            "completed_at": _iso(self.completed_at),
        }


class Memory(Base):
    """A durable fact about the user ("prefers metric units", "sister is called Riya")."""

    __tablename__ = "memories"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    fact: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    category: Mapped[str] = mapped_column(String(20), default="other", server_default="other")  # CATEGORIES
    pinned: Mapped[bool] = mapped_column(default=False, server_default=text("false"))  # always in the assistant's context

    def to_dict(self) -> dict:
        return {"id": self.id, "fact": self.fact, "created_at": _iso(self.created_at), "category": self.category, "pinned": self.pinned}


class Contact(Base):
    """Someone in the user's address book (Azarvis looks people up here to email or call them)."""

    __tablename__ = "contacts"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    company: Mapped[str | None] = mapped_column(String(120), nullable=True)
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    favorite: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    tags: Mapped[str] = mapped_column(String(200), default="", server_default="")  # comma-separated
    birthday: Mapped[str | None] = mapped_column(String(10), nullable=True)  # MM-DD or YYYY-MM-DD
    last_contacted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "phone": self.phone,
            "email": self.email,
            "company": self.company,
            "notes": self.notes,
            "favorite": self.favorite,
            "created_at": _iso(self.created_at),
            "tags": [t for t in self.tags.split(",") if t],
            "birthday": self.birthday,
            "last_contacted_at": _iso(self.last_contacted_at),
        }


class ContactEvent(Base):
    """One line of a contact's history: a call, an email, a meeting or a note."""

    __tablename__ = "contact_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    contact_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(12))  # EVENT_KINDS
    note: Mapped[str] = mapped_column(String(1000), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    def to_dict(self) -> dict:
        return {"id": self.id, "contact_id": self.contact_id, "kind": self.kind, "note": self.note, "created_at": _iso(self.created_at)}


class AgentRun(Base):
    """A multi-agent run (app/orchestrator), so results and waiting approvals survive a restart."""

    __tablename__ = "agent_runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[float] = mapped_column(Float, default=0.0)
    data: Mapped[str] = mapped_column(Text)


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(String(1000), default="")
    read: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    def to_dict(self) -> dict:
        return {"id": self.id, "title": self.title, "body": self.body, "read": self.read, "created_at": _iso(self.created_at)}


class Passage(Base):
    """One passage of an uploaded document, when documents are kept in the database (app/rag/store.py)."""
    __tablename__ = "passages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    doc_id: Mapped[str] = mapped_column(String(32), index=True)
    source: Mapped[str] = mapped_column(Text)
    uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    position: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    added_at: Mapped[int] = mapped_column(Integer, default=0)


class ChatLog(Base):
    """One row per chat turn, used by the analytics endpoints and Streamlit dashboard."""

    __tablename__ = "chat_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    message: Mapped[str] = mapped_column(String(2000))
    intent: Mapped[str] = mapped_column(String(40))
    sentiment: Mapped[float] = mapped_column(Float, default=0.0)
    tools_used: Mapped[str] = mapped_column(String(300), default="")
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


def init_db() -> None:
    Base.metadata.create_all(engine)
    _add_missing_columns()


def _add_missing_columns() -> None:
    """create_all makes missing tables but not missing columns: add those (with their defaults) to a
    database made by an older version. Only ever adds; nothing is changed or removed."""
    inspector = inspect(engine)
    guard = "IF NOT EXISTS " if engine.dialect.name == "postgresql" else ""
    for table in Base.metadata.sorted_tables:
        have = {c["name"] for c in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name not in have:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE {table.name} ADD COLUMN {guard}{CreateColumn(column).compile(dialect=engine.dialect)}"))


# ---------- tasks ----------

PRIORITIES = ("high", "normal", "low")
REPEATS = ("", "daily", "weekdays", "weekly", "monthly")
MAX_SUBTASKS = 30


def _task_values(fields: dict) -> dict:
    """Checks and converts the optional task fields. Raises ValueError with a message for the user."""
    out = dict(fields)
    if out.get("priority", "normal") not in PRIORITIES:
        raise ValueError(f"Priority must be one of: {', '.join(PRIORITIES)}.")
    if out.get("repeat", "") not in REPEATS:
        raise ValueError(f"Repeat must be one of: {', '.join(r for r in REPEATS if r)}.")
    if "subtasks" in out:
        steps = [{"title": str(x.get("title", "")).strip()[:200], "done": bool(x.get("done"))} for x in out["subtasks"] or []]
        out["subtasks"] = json.dumps([x for x in steps if x["title"]][:MAX_SUBTASKS], ensure_ascii=False)
    return out


def next_occurrence(when: datetime, repeat: str, now: datetime | None = None) -> datetime:
    """The next time after `now` in the series, at the same local time of day."""
    zone = ZoneInfo(settings.default_timezone)
    start = _aware(when).astimezone(zone)
    now = now or _now()
    step = 0
    while True:
        step += 1
        if repeat == "monthly":  # the 31st becomes the last day of a shorter month
            months = start.year * 12 + start.month - 1 + step
            year, month = divmod(months, 12)
            nxt = start.replace(year=year, month=month + 1, day=min(start.day, monthrange(year, month + 1)[1]))
        else:
            nxt = start + timedelta(days=step * (7 if repeat == "weekly" else 1))
            if repeat == "weekdays" and nxt.weekday() > 4:
                continue
        if nxt > now:
            return nxt.astimezone(timezone.utc)


def create_task(user_id: str, title: str, due: str | None = None, remind_at: datetime | None = None, **fields) -> dict:
    """fields: priority, notes, subtasks, repeat, contact_id."""
    values = _task_values(fields)
    if values.get("repeat") and not remind_at:
        raise ValueError("A repeating task needs a reminder time.")
    with SessionLocal.begin() as s:
        if values.get("contact_id"):
            _own_contact(s, user_id, values["contact_id"])
        task = Task(user_id=user_id, title=title, due=due, remind_at=remind_at, **values)
        s.add(task)
        s.flush()
        return task.to_dict()


def list_tasks(user_id: str, include_done: bool = False) -> list[dict]:
    with SessionLocal() as s:
        q = select(Task).where(Task.user_id == user_id).order_by(Task.created_at.desc())
        if not include_done:
            q = q.where(Task.done.is_(False))
        return [t.to_dict() for t in s.scalars(q)]


def _get_task(s, user_id: str, task_id: int) -> Task | None:
    task = s.get(Task, task_id)
    return task if task is not None and task.user_id == user_id else None


def set_task_done(user_id: str, task_id: int, done: bool = True) -> dict | None:
    """Completing a repeating task also adds its next occurrence (returned under "next")."""
    with SessionLocal.begin() as s:
        task = _get_task(s, user_id, task_id)
        if task is None:
            return None
        following = None
        if done and not task.done and task.repeat and task.remind_at:
            steps = [{**x, "done": False} for x in json.loads(task.subtasks or "[]")]
            following = Task(
                user_id=user_id, title=task.title, remind_at=next_occurrence(task.remind_at, task.repeat), repeat=task.repeat,
                priority=task.priority, notes=task.notes, subtasks=json.dumps(steps, ensure_ascii=False), contact_id=task.contact_id,
            )
            task.repeat = ""  # the series continues in the new task, so undoing this one can't start a second series
            s.add(following)
            s.flush()
        if done != task.done:
            task.completed_at = _now() if done else None
        task.done = done
        return {**task.to_dict(), **({"next": following.to_dict()} if following else {})}


TASK_FIELDS = ("title", "due", "remind_at", "priority", "notes", "subtasks", "repeat")


def update_task(user_id: str, task_id: int, **fields) -> dict | None:
    values = _task_values({k: v for k, v in fields.items() if k in TASK_FIELDS})
    with SessionLocal.begin() as s:
        task = _get_task(s, user_id, task_id)
        if task is None:
            return None
        if "remind_at" in values and _aware(values["remind_at"]) != _aware(task.remind_at):
            task.reminded = False  # a new time reminds again
        for key, value in values.items():
            setattr(task, key, value)
        if task.repeat and not task.remind_at:
            raise ValueError("A repeating task needs a reminder time.")
        s.flush()
        return task.to_dict()


def delete_task(user_id: str, task_id: int) -> bool:
    with SessionLocal.begin() as s:
        task = _get_task(s, user_id, task_id)
        if task is None:
            return False
        s.delete(task)
        return True


# ---------- reminders & notifications ----------

def fire_due_reminders(now: datetime | None = None) -> int:
    """Turn every due, un-sent reminder into a notification. Returns how many fired.

    FOR UPDATE SKIP LOCKED (Postgres) lets several workers run this safely in parallel;
    SQLite ignores it, which is fine for a single process.
    """
    now = now or _now()
    with SessionLocal.begin() as s:
        due = s.scalars(
            select(Task)
            .where(Task.remind_at.is_not(None), Task.remind_at <= now, Task.reminded.is_(False), Task.done.is_(False))
            .with_for_update(skip_locked=True)
        ).all()
        for task in due:
            task.reminded = True
            s.add(Notification(user_id=task.user_id, title=f"Reminder: {task.title}", body=task.due or ""))
        return len(due)


def add_notification(user_id: str, title: str, body: str = "") -> dict:
    with SessionLocal.begin() as s:
        n = Notification(user_id=user_id, title=title[:300], body=body[:1000])
        s.add(n)
        s.flush()
        return n.to_dict()


def list_notifications(user_id: str, unread_only: bool = False, limit: int = 30) -> list[dict]:
    with SessionLocal() as s:
        q = select(Notification).where(Notification.user_id == user_id)
        if unread_only:
            q = q.where(Notification.read.is_(False))
        return [n.to_dict() for n in s.scalars(q.order_by(Notification.created_at.desc()).limit(limit))]


def notifications_after(user_id: str, after_id: int, limit: int = 20) -> list[dict]:
    """Notifications newer than after_id, oldest first (WhatsApp forwards each one once)."""
    with SessionLocal() as s:
        q = select(Notification).where(Notification.user_id == user_id, Notification.id > after_id)
        return [n.to_dict() for n in s.scalars(q.order_by(Notification.id).limit(limit))]


def last_notification_id() -> int:
    with SessionLocal() as s:
        return s.scalar(select(func.max(Notification.id))) or 0


def most_active_user() -> str:
    """The user who chats with Azarvis most on this PC (the owner, on a personal install)."""
    with SessionLocal() as s:
        row = s.execute(select(ChatLog.user_id, func.count()).group_by(ChatLog.user_id).order_by(func.count().desc()).limit(1)).first()
        if row:
            return row[0]
        row = s.execute(select(Task.user_id, func.count()).group_by(Task.user_id).order_by(func.count().desc()).limit(1)).first()
        return row[0] if row else "local"


def mark_notifications_read(user_id: str, ids: list[int]) -> int:
    with SessionLocal.begin() as s:
        rows = s.scalars(select(Notification).where(Notification.user_id == user_id, Notification.id.in_(ids))).all()
        for n in rows:
            n.read = True
        return len(rows)


# ---------- memories ----------

MAX_MEMORIES = 200
CATEGORIES = ("personal", "preference", "work", "people", "goal", "health", "other")
# Checked in this order; the first match names the category. Only a starting point: the user can change it.
_CATEGORY_WORDS = (
    ("goal", r"goal|wants? to|plans? to|dream|aim|hopes? to|preparing for|learning"),
    ("health", r"allerg|diabet|medicine|medication|doctor|blood|asthma|exercise|gym|sleeps?|health"),
    ("people", r"sister|brother|mother|father|mom|dad|wife|husband|son|daughter|friend|manager|boss|colleague|teacher"),
    ("work", r"works?|job|office|company|project|client|engineer|developer|meeting|college|university|studies|student"),
    ("preference", r"prefers?|likes?|loves?|hates?|dislikes?|favou?rite|vegetarian|vegan|repl(?:y|ies)|always|never"),
    ("personal", r"name is|called|lives?|born|birthday|age|years old|from|speaks?|home|married"),
)


def guess_category(fact: str) -> str:
    low = fact.lower()
    return next((name for name, words in _CATEGORY_WORDS if re.search(rf"\b(?:{words})", low)), "other")


def _same_fact(text_: str) -> str:
    """Two facts that differ only in case, spacing or punctuation are the same fact."""
    return re.sub(r"[\W_]+", " ", text_.lower()).strip()


def _refuse_secret(fact: str) -> None:
    from app.agent.safety import secret_kind  # (lazy: keeps the db layer importable on its own)

    kind = secret_kind(fact)
    if kind:
        raise ValueError(f"Not saved: this looks like {kind}. Secrets never go into memory; keep them in a password manager.")


def _category(value: str | None, fact: str) -> str:
    if value and value not in CATEGORIES:
        raise ValueError(f"Category must be one of: {', '.join(CATEGORIES)}.")
    return value or guess_category(fact)


def add_memory(user_id: str, fact: str, category: str | None = None, pinned: bool = False) -> dict:
    """Saves a fact. One that is already saved is returned as it is, not stored twice."""
    _refuse_secret(fact)
    category = _category(category, fact)
    with SessionLocal.begin() as s:
        for m in s.scalars(select(Memory).where(Memory.user_id == user_id)):
            if _same_fact(m.fact) == _same_fact(fact) and _same_fact(fact):
                return {**m.to_dict(), "existing": True}
        count = s.scalar(select(func.count(Memory.id)).where(Memory.user_id == user_id)) or 0
        if count >= MAX_MEMORIES:
            raise ValueError(f"Memory is full ({MAX_MEMORIES} facts). Ask the user which memories to forget.")
        memory = Memory(user_id=user_id, fact=fact.strip()[:500], category=category, pinned=pinned)
        s.add(memory)
        s.flush()
        return memory.to_dict()


def list_memories(user_id: str, limit: int = MAX_MEMORIES) -> list[dict]:
    """Pinned first, then newest (so a limited list always keeps the pinned ones)."""
    with SessionLocal() as s:
        q = select(Memory).where(Memory.user_id == user_id).order_by(Memory.pinned.desc(), Memory.created_at.desc(), Memory.id.desc()).limit(limit)
        return [m.to_dict() for m in s.scalars(q)]


def update_memory(user_id: str, memory_id: int, fact: str | None = None, category: str | None = None, pinned: bool | None = None) -> dict | None:
    if fact is not None:
        _refuse_secret(fact)
    with SessionLocal.begin() as s:
        memory = s.get(Memory, memory_id)
        if memory is None or memory.user_id != user_id:
            return None
        if fact is not None and fact.strip():
            memory.fact = fact.strip()[:500]
        if category is not None:
            memory.category = _category(category, memory.fact)
        if pinned is not None:
            memory.pinned = pinned
        return memory.to_dict()


def recent_user_messages(user_id: str, limit: int = 60) -> list[str]:
    """What the user wrote lately, oldest first (to suggest facts worth remembering)."""
    with SessionLocal() as s:
        q = select(ChatLog.message).where(ChatLog.user_id == user_id).order_by(ChatLog.created_at.desc(), ChatLog.id.desc()).limit(limit)
        return list(s.scalars(q))[::-1]


def delete_memory(user_id: str, memory_id: int) -> bool:
    with SessionLocal.begin() as s:
        memory = s.get(Memory, memory_id)
        if memory is None or memory.user_id != user_id:
            return False
        s.delete(memory)
        return True


# ---------- contacts ----------

MAX_CONTACTS = 2000
CONTACT_FIELDS = ("name", "phone", "email", "company", "notes", "favorite", "tags", "birthday")
EVENT_KINDS = ("call", "email", "message", "meeting", "note")


def _contact_values(fields: dict) -> dict:
    out = {k: v for k, v in fields.items() if k in CONTACT_FIELDS}
    if "tags" in out:
        tags = [re.sub(r"[,\s]+", " ", str(t)).strip().lower()[:30] for t in out["tags"] or []]
        out["tags"] = ",".join(dict.fromkeys(t for t in tags if t))[:200]
    if out.get("birthday"):
        try:
            value = str(out["birthday"]).strip()
            datetime.strptime(value if len(value) > 5 else f"2000-{value}", "%Y-%m-%d")  # 2000: 02-29 is valid
            out["birthday"] = value
        except ValueError:
            raise ValueError("Birthday must look like 1998-03-12, or 03-12 without the year.")
    return out


def _own_contact(s, user_id: str, contact_id: int) -> Contact:
    contact = s.get(Contact, contact_id)
    if contact is None or contact.user_id != user_id:
        raise LookupError("Contact not found")
    return contact


def add_contact_event(user_id: str, contact_id: int, kind: str, note: str = "") -> dict:
    """Adds to a contact's history. Anything but a note counts as having been in touch."""
    if kind not in EVENT_KINDS:
        raise ValueError(f"Kind must be one of: {', '.join(EVENT_KINDS)}.")
    with SessionLocal.begin() as s:
        contact = _own_contact(s, user_id, contact_id)
        event = ContactEvent(user_id=user_id, contact_id=contact_id, kind=kind, note=note.strip()[:1000])
        s.add(event)
        if kind != "note":
            contact.last_contacted_at = _now()
        s.flush()
        return event.to_dict()


def contact_history(user_id: str, contact_id: int, limit: int = 100) -> dict:
    """Everything with one person: past events (newest first) and open follow-up tasks."""
    with SessionLocal() as s:
        contact = _own_contact(s, user_id, contact_id)
        events = s.scalars(select(ContactEvent).where(ContactEvent.user_id == user_id, ContactEvent.contact_id == contact_id)
                           .order_by(ContactEvent.created_at.desc(), ContactEvent.id.desc()).limit(limit)).all()
        tasks = s.scalars(select(Task).where(Task.user_id == user_id, Task.contact_id == contact_id, Task.done.is_(False)).order_by(Task.remind_at)).all()
        return {"contact": contact.to_dict(), "events": [e.to_dict() for e in events], "follow_ups": [t.to_dict() for t in tasks]}


def delete_contact_event(user_id: str, contact_id: int, event_id: int) -> bool:
    with SessionLocal.begin() as s:
        event = s.get(ContactEvent, event_id)
        if event is None or event.user_id != user_id or event.contact_id != contact_id:
            return False
        s.delete(event)
        return True


def import_contacts(user_id: str, rows: list[dict]) -> dict:
    """Adds many contacts at once; one whose email or phone is already saved is skipped."""
    def digits(phone) -> str:
        return re.sub(r"\D", "", phone or "")[-10:]

    saved = list_contacts(user_id)
    emails = {c["email"].lower() for c in saved if c["email"]}
    phones = {digits(c["phone"]) for c in saved if digits(c["phone"])}
    bare = {c["name"].lower() for c in saved if not c["email"] and not digits(c["phone"])}
    added, skipped = 0, 0
    for row in rows:
        email, phone = (row.get("email") or "").lower(), digits(row.get("phone"))
        if (email and email in emails) or (phone and phone in phones) or (not email and not phone and row["name"].lower() in bare):
            skipped += 1
            continue
        create_contact(user_id, **row)
        added += 1
        emails.add(email)
        phones.add(phone)
        if not email and not phone:
            bare.add(row["name"].lower())
    return {"added": added, "skipped": skipped}


def create_contact(user_id: str, **fields) -> dict:
    fields = _contact_values(fields)
    with SessionLocal.begin() as s:
        count = s.scalar(select(func.count(Contact.id)).where(Contact.user_id == user_id)) or 0
        if count >= MAX_CONTACTS:
            raise ValueError(f"Contact list is full ({MAX_CONTACTS}).")
        contact = Contact(user_id=user_id, **fields)
        s.add(contact)
        s.flush()
        return contact.to_dict()


def list_contacts(user_id: str, query: str = "", limit: int = MAX_CONTACTS) -> list[dict]:
    """Favorites first, then A to Z. query matches name, email, phone or company (case-insensitive)."""
    with SessionLocal() as s:
        q = select(Contact).where(Contact.user_id == user_id)
        if query.strip():
            like = f"%{query.strip().lower()}%"
            q = q.where(or_(*(func.lower(col).like(like) for col in (Contact.name, Contact.email, Contact.phone, Contact.company, Contact.tags))))
        q = q.order_by(Contact.favorite.desc(), func.lower(Contact.name)).limit(limit)
        return [c.to_dict() for c in s.scalars(q)]


def update_contact(user_id: str, contact_id: int, **fields) -> dict | None:
    fields = _contact_values(fields)
    with SessionLocal.begin() as s:
        contact = s.get(Contact, contact_id)
        if contact is None or contact.user_id != user_id:
            return None
        for key, value in fields.items():
            if not (key == "name" and not value):  # a contact always keeps a name
                setattr(contact, key, value)
        return contact.to_dict()


def delete_contact(user_id: str, contact_id: int) -> bool:
    with SessionLocal.begin() as s:
        contact = s.get(Contact, contact_id)
        if contact is None or contact.user_id != user_id:
            return False
        s.execute(delete(ContactEvent).where(ContactEvent.user_id == user_id, ContactEvent.contact_id == contact_id))
        for task in s.scalars(select(Task).where(Task.user_id == user_id, Task.contact_id == contact_id)):
            task.contact_id = None  # the follow-up stays on the task list
        s.delete(contact)
        return True


# ---------- agent runs ----------

def save_run(run_id: str, user_id: str, created_at: float, data: dict) -> None:
    with SessionLocal.begin() as s:
        s.merge(AgentRun(id=run_id, user_id=user_id, created_at=created_at, data=json.dumps(data, ensure_ascii=False, default=str)))


def load_runs() -> list[dict]:
    with SessionLocal() as s:
        return [{"id": r.id, "user_id": r.user_id, "created_at": r.created_at, **json.loads(r.data)} for r in s.scalars(select(AgentRun))]


def delete_run(run_id: str) -> None:
    with SessionLocal.begin() as s:
        s.execute(delete(AgentRun).where(AgentRun.id == run_id))


# ---------- analytics ----------

def log_chat(**fields) -> None:
    with SessionLocal.begin() as s:
        s.add(ChatLog(**fields))


def chat_stats(user_id: str | None = None) -> dict:
    """Per-user stats, or global stats when user_id is None (admin only)."""
    scope = (ChatLog.user_id == user_id,) if user_id else ()
    with SessionLocal() as s:
        total = s.scalar(select(func.count(ChatLog.id)).where(*scope)) or 0
        by_intent = dict(s.execute(select(ChatLog.intent, func.count()).where(*scope).group_by(ChatLog.intent)).all())
        avg_latency = s.scalar(select(func.avg(ChatLog.latency_ms)).where(*scope)) or 0
        tokens = s.execute(select(func.sum(ChatLog.input_tokens), func.sum(ChatLog.output_tokens)).where(*scope)).one()
        users = s.scalar(select(func.count(func.distinct(ChatLog.user_id))).where(*scope)) or 0
        recent = s.scalars(select(ChatLog).where(*scope).order_by(ChatLog.created_at.desc()).limit(20)).all()
        return {
            "total_messages": total,
            "active_users": users,
            "by_intent": by_intent,
            "avg_latency_ms": round(float(avg_latency)),
            "input_tokens": tokens[0] or 0,
            "output_tokens": tokens[1] or 0,
            "recent": [
                {
                    "message": r.message[:120],
                    "intent": r.intent,
                    "sentiment": r.sentiment,
                    "tools": r.tools_used,
                    "latency_ms": r.latency_ms,
                    "at": _iso(r.created_at),
                }
                for r in recent
            ],
        }


def delete_user_data(user_id: str) -> dict:
    """Account deletion: remove every SQL row that belongs to a user."""
    with SessionLocal.begin() as s:
        out = {
            model.__tablename__: s.execute(delete(model).where(model.user_id == user_id)).rowcount
            for model in (Task, Memory, Contact, ContactEvent, AgentRun, Notification, ChatLog)
        }
    from app.booking import store as booking_store  # bookings live in their own module (same database)
    out["bookings"] = booking_store.delete_for_user(user_id)
    return out


def command_center_data(user_id: str, day_start: datetime, day_end: datetime, since: datetime) -> dict:
    """Everything the Command Center shows from the database, for one user, in one session:
    counts, today's timed tasks, overdue tasks, unread notifications and recent requests.
    day_start/day_end: today in the user's time zone (UTC-aware). since: start of the activity window."""
    now = _now()
    with SessionLocal() as s:
        open_tasks = s.scalar(select(func.count(Task.id)).where(Task.user_id == user_id, Task.done.is_(False))) or 0
        overdue = s.scalars(
            select(Task).where(Task.user_id == user_id, Task.done.is_(False), Task.remind_at.is_not(None), Task.remind_at < now)
            .order_by(Task.remind_at).limit(20)
        ).all()
        today = s.scalars(
            select(Task).where(Task.user_id == user_id, Task.remind_at >= day_start, Task.remind_at < day_end)
            .order_by(Task.remind_at).limit(12)
        ).all()
        memories = s.scalar(select(func.count(Memory.id)).where(Memory.user_id == user_id)) or 0
        unread = s.scalars(
            select(Notification).where(Notification.user_id == user_id, Notification.read.is_(False))
            .order_by(Notification.created_at.desc()).limit(6)
        ).all()
        unread_count = s.scalar(select(func.count(Notification.id)).where(Notification.user_id == user_id, Notification.read.is_(False))) or 0
        messages = s.scalar(select(func.count(ChatLog.id)).where(ChatLog.user_id == user_id)) or 0
        tool_rows = s.scalars(
            select(ChatLog.tools_used).where(ChatLog.user_id == user_id, ChatLog.tools_used != "").order_by(ChatLog.created_at.desc()).limit(5000)
        ).all()
        window = s.execute(
            select(ChatLog.tools_used, ChatLog.created_at).where(ChatLog.user_id == user_id, ChatLog.created_at >= since, ChatLog.tools_used != "")
        ).all()
        recent = s.scalars(select(ChatLog).where(ChatLog.user_id == user_id).order_by(ChatLog.created_at.desc()).limit(6)).all()
        return {
            "open_tasks": open_tasks,
            "overdue": [t.to_dict() for t in overdue],
            "today": [t.to_dict() for t in today],
            "memories": memories,
            "unread": [{"id": n.id, "title": n.title, "body": n.body, "at": _iso(n.created_at)} for n in unread],
            "unread_count": unread_count,
            "messages": messages,
            "tool_calls": sum(len([t for t in row.split(",") if t]) for row in tool_rows),
            "tool_uses": [(name, _aware(at)) for tools, at in window for name in tools.split(",") if name],
            "recent": [
                {"message": r.message[:140], "intent": r.intent, "tools": [t for t in r.tools_used.split(",") if t], "latency_ms": r.latency_ms, "at": _iso(r.created_at)}
                for r in recent
            ],
        }
