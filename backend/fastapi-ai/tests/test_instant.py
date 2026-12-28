"""Everyday requests answered without the AI, and the ones that must be left to it."""
import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.agent import agent, instant
from app.db import sql

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 28, 19, 30, tzinfo=IST)  # a Monday evening


@pytest.fixture(autouse=True)
def _db():
    sql.init_db()


def ask(text, user="someone", now=NOW):
    got = instant.answer(text, user, now)
    return got and got.reply


@pytest.mark.parametrize("text, reply", [
    ("What is 18% GST on 24,999?", "18% GST on 24,999 is 4,499.82. The total is 29,498.82."),
    ("15% of 2400", "15% of 2,400 is 360."),
    ("20% off on 1500", "20% off 1,500 saves 300, so you pay 1,200."),
    ("add 18% gst to ₹1,50,000", "18% GST on 1,50,000 is 27,000. The total is 1,77,000."),
    ("what's 12 x 8 + 4?", "12 x 8 + 4 = 100"),
    ("calculate (1,200 - 200) / 4", "(1,200 - 200) / 4 = 250"),
    ("what is 10/0", "Dividing by zero has no answer."),
    ("hey azarvis what time is it", "It's 7:30 PM."),
    ("what's the date today", "Today is Monday, 28 December 2026."),
])
def test_sums_and_clock(text, reply):
    assert ask(text, "sums") == reply


@pytest.mark.parametrize("text, title, at, repeat", [
    ("Remind me to call the bank tomorrow at 11am", "Call the bank", (29, 11, 0), ""),
    ("please remind me at 9 pm to take medicine", "Take medicine", (28, 21, 0), ""),
    ("remind me in 20 minutes to check the oven", "Check the oven", (28, 19, 50), ""),
    ("remind me to pay rent at 5", "Pay rent", (29, 17, 0), ""),
    ("schedule a meeting with Sara on friday at 3:30 pm", "Meeting with Sara", None, ""),
    ("set a reminder for gym every weekday at 6:30 am", "Gym", (29, 6, 30), "weekdays"),
    ("remind me every monday at 9am to send the report", "Send the report", None, "weekly"),
    ("add buy milk to my list tomorrow morning", "Buy milk", (29, 9, 0), ""),
    ("set an alarm for 6 am", "Alarm", (29, 6, 0), ""),
    ("remind me to renew the passport on 5 january", "Renew the passport", None, ""),
    ("remind me to call mom tomorrow evening", "Call mom", (29, 18, 0), ""),
])
def test_reminders(text, title, at, repeat):
    user = f"rem-{abs(hash(text))}"
    assert ask(text, user).startswith("Done.")
    task = sql.list_tasks(user)[0]
    assert (task["title"], task["repeat"]) == (title, repeat)
    when = instant._local(task["remind_at"], NOW)
    assert when > NOW
    if at:
        assert (when.day, when.hour, when.minute) == at
    elif "friday" in text:
        assert (when.year, when.month, when.day, when.hour, when.minute) == (2027, 1, 1, 15, 30)
    elif "monday" in text:
        assert (when.month, when.day, when.hour) == (1, 4, 9)
    else:
        assert (when.year, when.month, when.day) == (2027, 1, 5)


@pytest.mark.parametrize("text", [
    "remind me to call mom at 6, add milk to my list, and what's the weather in Pune?",
    "remind me to call mom at 6 and email Sara", "remind me about that", "remind me when I get home to call Sara",
    "remind me to call at 5pm and 7pm", "remind me every 2 hours to drink water", "remind me today at 9am to run",
    "schedule a post about AI agents", "set a reminder", "plan my day", "what time is it in London",
    "what is 2026-12-28", "10-12", "5/6", "what is GST?", "what is python", "tell me about tasks in Celery",
    "finish my essay", "open youtube", "मुझे कल याद दिलाना", "remind me of my childhood", "meeting from 3 to 5pm tomorrow",
])
def test_left_to_the_ai(text):
    assert ask(text, "ai") is None
    assert sql.list_tasks("ai") == []


def test_list_and_finish():
    user = "list-user"
    assert ask("show my tasks", user) == "You have no open tasks."
    ask("remind me to call the bank tomorrow at 11am", user)
    ask("add task buy milk", user)
    assert "Call the bank (tomorrow at 11:00 AM)" in ask("what do I have tomorrow?", user)
    assert ask("my schedule today", user) == "Nothing scheduled for today."
    assert ask("show my tasks", user).startswith("2 tasks:")
    assert ask("mark buy milk as done", user) == "Marked as done: Buy milk."
    assert ask("mark something else as done", user) is None
    assert len(sql.list_tasks(user)) == 1


@pytest.mark.parametrize("text, title, timed", [
    ("Call the bank tomorrow 11am", "Call the bank", True), ("Submit report friday", "Submit report", True),
    ("Read 5 chapters", "Read 5 chapters", False), ("book a table at 5 star hotel", "book a table at 5 star hotel", False),
    ("Workshop from 3 to 5pm tomorrow", "Workshop from 3 to 5pm tomorrow", False), ("tomorrow", "tomorrow", False),
])
def test_a_task_typed_in_one_line(text, title, timed):
    got, when = instant.read_task(text, NOW)
    assert (got, bool(when.at)) == (title, timed)


def test_chat_uses_the_instant_answer_and_no_tokens(monkeypatch):
    async def no_ai(*a, **k):
        raise AssertionError("the AI was called")
        yield
    monkeypatch.setattr(agent, "run_agent", no_ai)

    async def run():
        return [e async for e in agent.respond("What is 18% GST on 24,999?", [], "chat-user", fast=True, guidance=None, provider=None, summary="")]
    events = asyncio.run(run())
    assert [e["type"] for e in events] == ["tool", "text", "done"]
    assert "29,498.82" in events[1]["text"] and events[2]["usage"] == {"input_tokens": 0, "output_tokens": 0}


def test_weather_without_the_ai(monkeypatch):
    from app.agent import tools
    asked = []

    def fake(args, ctx):
        asked.append(args.city)
        return {"place": "Mumbai, India", "current": {"temperature_2m": 29.4, "relative_humidity_2m": 70, "wind_speed_10m": 11.2, "weather_code": 61},
                "daily": {"temperature_2m_max": [31.2], "temperature_2m_min": [22.6], "precipitation_probability_max": [40]}}
    monkeypatch.setattr(tools, "get_weather", fake)
    assert ask("Hey Azarvis, what's the weather in Mumbai?") == "Mumbai, India: 29°C, rain. Humidity 70%, wind 11 km/h. Today 23 to 31°C, 40% chance of rain."
    assert ask("weather in Delhi and Pune") is None and ask("what's the weather in Pune tomorrow") is None and ask("should I carry an umbrella") is None
    assert asked == ["Mumbai"]


def test_remember_and_pc_status(monkeypatch):
    from app import system_control
    user = "remember-user"
    assert ask("remember that my sister's birthday is 5 May", user) == "I will remember that: My sister's birthday is 5 May"
    assert ask("remember that my sister's birthday is 5 May", user).startswith("I already knew that")
    assert ask("remember that", user) is None
    monkeypatch.setattr(instant.settings, "system_control", True)
    monkeypatch.setattr(system_control, "system_status", lambda: {"cpu": 12, "ram": 61, "disk": 94, "disk_free_gb": 13.0, "battery": 98, "charging": True})
    assert ask("what's my battery level?") == "Battery 98%, charging."
    assert ask("check my pc status") == "Battery 98%, charging; CPU 12%; memory 61% used; disk 94% full, 13.0 GB free."
    assert ask("show my memory") is None and ask("status") is None
    monkeypatch.setattr(instant.settings, "system_control", False)  # a server isn't your PC
    assert ask("what's my battery level?") is None
