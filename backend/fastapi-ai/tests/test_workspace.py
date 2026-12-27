"""Tasks, memory, contacts, documents, pictures and saved agent runs: what the screens rely on."""
import io
import json
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text

from app import assist
from app.db import sql
from app.main import app
from app.orchestrator import runner as orch
from app.rag import extract
from app.routers import chat, misc, rag

UTC = timezone.utc


def H(user):
    return {"X-Internal-Key": "test-key", "X-User-Id": user}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def soon(**kw):
    return (datetime.now(UTC) + timedelta(**kw)).isoformat()


def answer(value):
    async def fake(*a, **k):
        if isinstance(value, Exception):
            raise value
        return value
    return fake


# ---------- database updates ----------

def test_an_older_database_gets_the_new_columns_and_keeps_its_rows(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as c:
        c.execute(text("CREATE TABLE tasks (id INTEGER PRIMARY KEY, user_id VARCHAR(64) NOT NULL, title VARCHAR(300) NOT NULL, due VARCHAR(80), remind_at DATETIME, reminded BOOLEAN NOT NULL, done BOOLEAN NOT NULL, created_at DATETIME NOT NULL)"))
        c.execute(text("INSERT INTO tasks VALUES (1, 'u', 'Old task', NULL, NULL, 0, 0, '2026-01-01 00:00:00')"))
        c.execute(text("CREATE TABLE memories (id INTEGER PRIMARY KEY, user_id VARCHAR(64) NOT NULL, fact VARCHAR(500) NOT NULL, created_at DATETIME NOT NULL)"))
        c.execute(text("INSERT INTO memories VALUES (1, 'u', 'Likes tea', '2026-01-01 00:00:00')"))
    monkeypatch.setattr(sql, "engine", engine)
    monkeypatch.setattr(sql, "SessionLocal", sql.sessionmaker(engine, expire_on_commit=False))
    sql.init_db()
    sql.init_db()  # running it again changes nothing
    assert {"priority", "subtasks", "repeat"} <= {c["name"] for c in inspect(engine).get_columns("tasks")}
    task = sql.list_tasks("u")[0]
    assert (task["title"], task["priority"], task["subtasks"], task["repeat"]) == ("Old task", "normal", [], "")
    assert sql.list_memories("u")[0]["pinned"] is False
    engine.dispose()


# ---------- tasks ----------

def test_task_details_steps_and_snooze(client):
    h = H("t1")
    t = client.post("/tasks", headers=h, json={"title": "Trip", "priority": "high", "notes": "Goa", "subtasks": [{"title": "Pack"}], "remind_at": soon(minutes=-5)}).json()
    assert t["priority"] == "high" and t["subtasks"] == [{"title": "Pack", "done": False}]
    assert sql.fire_due_reminders() >= 1
    later = client.patch(f"/tasks/{t['id']}", headers=h, json={"remind_at": soon(hours=1), "subtasks": [{"title": "Pack", "done": True}]}).json()
    assert later["subtasks"][0]["done"] and later["title"] == "Trip" and later["notes"] == "Goa"
    assert sql.fire_due_reminders(datetime.now(UTC) + timedelta(hours=2)) >= 1  # a snoozed task reminds again
    assert client.patch(f"/tasks/{t['id']}", headers=H("someone-else"), json={"title": "x"}).status_code == 404
    assert client.patch(f"/tasks/{t['id']}", headers=h, json={"priority": "urgent!!"}).status_code == 422


def test_repeating_task_continues_once(client):
    h = H("t2")
    assert client.post("/tasks", headers=h, json={"title": "Water", "repeat": "daily"}).status_code == 422  # needs a time
    t = client.post("/tasks", headers=h, json={"title": "Water", "repeat": "daily", "remind_at": soon(days=-3), "subtasks": [{"title": "a", "done": True}]}).json()
    done = client.patch(f"/tasks/{t['id']}", headers=h, json={"done": True}).json()
    following = done["next"]
    assert datetime.fromisoformat(following["remind_at"]) > datetime.now(UTC) and following["repeat"] == "daily" and not following["subtasks"][0]["done"]
    client.patch(f"/tasks/{t['id']}", headers=h, json={"done": False})
    assert "next" not in client.patch(f"/tasks/{t['id']}", headers=h, json={"done": True}).json()
    assert len(client.get("/tasks", headers=h).json()) == 1


@pytest.mark.parametrize("start,repeat,expected", [
    ("2026-01-31T10:00:00+05:30", "monthly", "2026-02-28T10:00:00+05:30"),
    ("2026-12-25T10:00:00+05:30", "monthly", "2027-01-25T10:00:00+05:30"),
    ("2026-01-02T10:00:00+05:30", "weekdays", "2026-01-05T10:00:00+05:30"),  # Friday → Monday
    ("2026-01-02T10:00:00+05:30", "weekly", "2026-01-09T10:00:00+05:30"),
])
def test_next_occurrence(start, repeat, expected):
    at = datetime.fromisoformat(start)
    assert sql.next_occurrence(at, repeat, now=at) == datetime.fromisoformat(expected)


def test_prioritize_uses_the_ai_but_only_for_real_tasks_and_falls_back(client, monkeypatch):
    h = H("t3")
    a = client.post("/tasks", headers=h, json={"title": "Someday", "priority": "low"}).json()["id"]
    b = client.post("/tasks", headers=h, json={"title": "Overdue", "remind_at": soon(hours=-1)}).json()["id"]
    monkeypatch.setattr(assist, "complete_json", answer({"order": [{"id": b, "priority": "high", "reason": "Late"}, {"id": 99999, "priority": "high", "reason": "?"}], "advice": "Start now."}))
    r = client.post("/tasks/prioritize", headers=h).json()
    assert r["source"] == "ai" and [x["id"] for x in r["order"]] == [b, a]
    monkeypatch.setattr(assist, "complete_json", answer(RuntimeError("no AI")))
    r = client.post("/tasks/prioritize", headers=h).json()
    assert r["source"] == "rules" and r["order"][0] == {"id": b, "priority": "high", "reason": "Overdue"}


# ---------- memory ----------

def test_memory_categories_pins_edits_and_duplicates(client):
    h = H("m1")
    veg = client.post("/memories", headers=h, json={"fact": "Prefers vegetarian food."}).json()
    client.post("/memories", headers=h, json={"fact": "Works at a bank."})
    assert veg["category"] == "preference"
    assert client.post("/memories", headers=h, json={"fact": "prefers  vegetarian food"}).json()["existing"]
    client.patch(f"/memories/{veg['id']}", headers=h, json={"pinned": True, "fact": "Prefers vegan food."})
    first = client.get("/memories", headers=h).json()[0]
    assert first["fact"] == "Prefers vegan food." and first["pinned"]
    assert client.patch(f"/memories/{veg['id']}", headers=h, json={"fact": "My password is hunter2secret"}).status_code == 409
    assert client.patch(f"/memories/{veg['id']}", headers=H("other"), json={"pinned": False}).status_code == 404


def test_memory_import_and_suggestions_leave_out_secrets(client, monkeypatch):
    h = H("m2")
    r = client.post("/memories/import", headers=h, json={"memories": [{"fact": "Has a sister, Riya."}, {"fact": "has a sister riya"}, {"fact": "The password is hunter2secret"}]}).json()
    assert (r["added"], r["skipped"]) == (1, 2) and r["problems"]
    monkeypatch.setattr(assist, "complete_json", answer({"facts": [{"fact": "Has a sister, Riya", "category": "people"}, {"fact": "Password is hunter2secret", "category": "other"}, {"fact": "Is learning German.", "category": "goal"}]}))
    r = client.post("/memories/suggest", headers=h, json={"text": "ich lerne"}).json()
    assert r["suggestions"] == [{"fact": "Is learning German.", "category": "goal"}]
    assert len(client.get("/memories", headers=h).json()) == 1  # suggesting saves nothing


# ---------- contacts ----------

def test_contact_history_follow_ups_and_isolation(client):
    h = H("c1")
    c = client.post("/contacts", headers=h, json={"name": "Priya", "email": "p@example.com", "tags": ["Work", "work", " VIP "], "birthday": "03-12"}).json()
    assert c["tags"] == ["work", "vip"] and c["last_contacted_at"] is None
    client.post(f"/contacts/{c['id']}/history", headers=h, json={"kind": "call", "note": "Invoice"})
    task = client.post("/tasks", headers=h, json={"title": "Follow up with Priya", "contact_id": c["id"], "remind_at": soon(days=2)}).json()
    seen = client.get(f"/contacts/{c['id']}/history", headers=h).json()
    assert seen["events"][0]["note"] == "Invoice" and seen["contact"]["last_contacted_at"] and seen["follow_ups"][0]["id"] == task["id"]
    other = H("c2")
    assert client.get(f"/contacts/{c['id']}/history", headers=other).status_code == 404
    assert client.post("/tasks", headers=other, json={"title": "x", "contact_id": c["id"]}).status_code == 404
    assert client.patch(f"/contacts/{c['id']}", headers=h, json={"birthday": "31-31"}).status_code == 422
    client.delete(f"/contacts/{c['id']}", headers=h)
    assert client.get("/tasks", headers=h).json()[0]["contact_id"] is None


def test_contact_import_skips_people_already_saved(client):
    h = H("c3")
    client.post("/contacts", headers=h, json={"name": "Rahul", "phone": "+91 98765 43210"})
    r = client.post("/contacts/import", headers=h, json={"contacts": [{"name": "Rahul S", "phone": "9876543210"}, {"name": "Asha", "email": "a@x.in"}, {"name": "Asha", "email": "A@x.in"}]}).json()
    assert r == {"added": 1, "skipped": 2}


# ---------- documents ----------

def office(parts):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, body in parts.items():
            z.writestr(name, body)
    return buf.getvalue()


def test_text_from_office_and_table_files():
    docx = office({"word/document.xml": '<w:document><w:pPr/><w:p w:id="1"><w:r><w:t xml:space="preserve">Leave </w:t></w:r><w:r><w:t>policy &amp; rules</w:t></w:r></w:p><w:p><w:r><w:t>20 days</w:t></w:r></w:p></w:document>'})
    assert extract.extract_text("a.docx", docx) == "Leave policy & rules\n\n20 days"
    pptx = office({f"ppt/slides/slide{n}.xml": f"<p:sld><a:p><a:r><a:t>S{n}</a:t></a:r></a:p></p:sld>" for n in (10, 2)})
    assert extract.extract_text("a.pptx", pptx) == "Slide 1:\nS2\n\nSlide 2:\nS10"
    assert extract.extract_text("a.csv", "\ufeffName;City\nAsha;Pune\n;Delhi\n".encode()) == "Name: Asha | City: Pune\n\nCity: Delhi"
    openpyxl = pytest.importorskip("openpyxl")
    book, buf = openpyxl.Workbook(), io.BytesIO()
    book.active.title = "Sales"
    for row in (["Month", "Total"], ["May", 1200]):
        book.active.append(row)
    book.save(buf)
    assert extract.extract_text("a.xlsx", buf.getvalue()) == "Sheet Sales:\n\nMonth: May | Total: 1200"
    with pytest.raises(extract.ExtractError):
        extract.extract_text("a.docx", b"not a zip")


def test_documents_can_be_opened_searched_alone_and_asked(client, monkeypatch):
    h = H("d1")
    a = client.post("/rag/upload", headers=h, files={"file": ("a.csv", b"Item,Price\nLaptop,50000\n", "text/csv")}).json()
    b = client.post("/rag/upload", headers=h, files={"file": ("b.txt", b"Laptop repair costs 900", "text/plain")}).json()
    assert client.get(f"/rag/documents/{a['doc_id']}", headers=h).json()["passages"] == ["Item: Laptop | Price: 50000"]
    assert client.get(f"/rag/documents/{a['doc_id']}", headers=H("d2")).status_code == 404
    assert len(client.post("/rag/search", headers=h, json={"query": "laptop"}).json()) == 2
    assert [x["doc_id"] for x in client.post("/rag/search", headers=h, json={"query": "laptop", "doc_ids": [b["doc_id"]]}).json()] == [b["doc_id"]]
    monkeypatch.setattr(rag, "complete", answer("It costs 50000 [1]."))
    r = client.post("/rag/query", headers=h, json={"query": "laptop price", "doc_ids": [a["doc_id"]]}).json()
    assert r["answer"].endswith("[1].") and r["sources"][0]["source"] == "a.csv" and r["sources"][0]["number"] == 1


def test_a_picture_is_read_by_the_ai(client, monkeypatch):
    h, png = H("d3"), {"file": ("scan.png", b"png", "image/png")}
    monkeypatch.setattr(rag, "describe_image", answer("Electricity bill, due 5 May"))
    assert client.post("/rag/upload", headers=h, files=png).status_code == 200
    monkeypatch.setattr(rag, "describe_image", answer("No text found."))
    assert client.post("/rag/upload", headers=h, files=png).status_code == 422


# ---------- vision ----------

def test_vision_modes_and_local_results_without_ai(client, monkeypatch):
    import cv2
    import numpy as np

    png = cv2.imencode(".png", np.full((60, 80, 3), 200, np.uint8))[1].tobytes()
    asked = {}

    async def fake(content, system=None, max_tokens=0):
        asked["text"] = content[1]["text"]
        return "TOTAL 450"
    monkeypatch.setattr(misc.vision, "complete", fake)
    send = lambda **data: client.post("/vision/analyze", headers=H("v"), files={"file": ("a.png", png, "image/png")}, data=data)  # noqa: E731
    assert send(mode="text", question="Only the total").json()["description"] == "TOTAL 450"
    assert "Transcribe" in asked["text"] and "Only the total" in asked["text"]
    send(question="What colour?")
    assert asked["text"] == "What colour?"
    assert send(mode="hack").status_code == 422
    monkeypatch.setattr(misc.vision, "complete", answer(RuntimeError("down")))
    r = send(mode="text").json()
    assert r["stats"]["width"] == 80 and "down" in r["ai_error"]


# ---------- chat ----------

def test_summarize_older_messages(client, monkeypatch):
    monkeypatch.setattr(chat, "complete", answer(" Planning Goa. "))
    body = {"previous": "", "messages": [{"role": "user", "content": "Plan Goa"}]}
    assert client.post("/chat/summarize", headers=H("s"), json=body).json() == {"summary": "Planning Goa."}
    assert isinstance(client.get("/chat/models", headers=H("s")).json(), list)


# ---------- saved agent runs ----------

def _run(user, run_status, **approval):
    run = orch.Run(id=f"run-{user}", user_id=user, instruction="Do it", status=run_status)
    run.subtasks["t1"] = orch.SubtaskState(id="t1", title="Write", agent="email", instruction="x", depends_on=[], status="done" if run_status == "needs_approval" else "running")
    if approval:
        run.approvals.append(orch.Approval(id="a1", subtask_id="t1", tool="add_contact", input={"name": "Zoya"}, **approval))
    return run


def test_waiting_approvals_survive_a_restart_and_run_once(client):
    store = orch.SqlStore()
    store.save(_run("r1", "needs_approval", status="pending"))
    orch.runner.__init__(store=store)  # a fresh service
    h = H("r1")
    waiting = client.get("/orchestrator/approvals", headers=h).json()
    assert [(w["run_id"], w["subtask_title"], w["tool"]) for w in waiting] == [("run-r1", "Write", "add_contact")]
    assert client.get("/orchestrator/approvals", headers=H("nosy")).json() == []
    for _ in range(2):
        r = client.post("/orchestrator/runs/run-r1/approvals/a1", headers=h, json={"approve": True}).json()
    assert r["status"] == "done" and len(client.get("/contacts", headers=h).json()) == 1
    orch.runner.__init__(store=store)
    assert client.get("/orchestrator/runs/run-r1", headers=h).json()["status"] == "done"


def test_a_run_cut_off_by_a_restart_says_so(client):
    store = orch.SqlStore()
    store.save(_run("r2", "running", status="running"))
    orch.runner.__init__(store=store)
    run = client.get("/orchestrator/runs/run-r2", headers=H("r2")).json()
    assert run["status"] == "failed" and "restarted" in run["error"] and run["subtasks"][0]["status"] == "failed"
    assert run["approvals"][0]["status"] == "failed"  # never offered again: it may have happened


def test_deleting_an_account_removes_the_new_data_too(client):
    h = H("gone")
    c = client.post("/contacts", headers=h, json={"name": "A"}).json()
    client.post(f"/contacts/{c['id']}/history", headers=h, json={"kind": "note", "note": "n"})
    orch.SqlStore().save(_run("gone", "needs_approval", status="pending"))
    orch.runner.__init__(store=orch.SqlStore())
    out = client.delete("/me/data", headers=h).json()
    assert out["contact_events"] == 1 and out["agent_runs"] == 1
    assert client.get("/orchestrator/runs", headers=h).json() == [] and json.dumps(sql.load_runs()).count("run-gone") == 0
