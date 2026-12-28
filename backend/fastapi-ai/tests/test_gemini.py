"""Google Gemini as an AI provider: model fallback, tool-call signatures and plain error messages.
A small local HTTP server plays Google's OpenAI-compatible address, so the real SDK is tested."""
import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.agent import agent
from app.config import settings
from app.db import sql
from app.llm import claude, openai_shim
from app.study_notes import _generate_openai

SIGNED = {"google": {"thought_signature": "sig-1"}}


class Google(BaseHTTPRequestHandler):
    seen: list = []
    status: dict = {}   # model -> HTTP status
    silent: set = set()  # models that never answer
    message = "This model is currently experiencing high demand."
    calls: list = []    # tool calls the first answer makes

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Google.seen.append(body)
        if body["model"] in Google.silent:
            time.sleep(1.5)
        code = Google.status.get(body["model"], 200)
        if code != 200:  # Google sends its errors as a list
            return self._send(code, json.dumps([{"error": {"code": code, "message": Google.message}}]))
        calls = [] if any(m["role"] == "tool" for m in body["messages"]) else Google.calls
        delta = {"tool_calls": calls} if calls else {"content": "Hello from Gemini."}
        if not body.get("stream"):
            return self._send(200, json.dumps({"id": "x", "object": "chat.completion", "created": 0, "model": "m",
                                               "choices": [{"index": 0, "message": {"role": "assistant", **delta}, "finish_reason": "stop"}]}))
        chunk = {"id": "x", "object": "chat.completion.chunk", "created": 0, "model": "m", "choices": [{"index": 0, "delta": delta, "finish_reason": "stop"}]}
        self._send(200, f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n", "text/event-stream")

    def _send(self, code, text, kind="application/json"):
        try:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.end_headers()
            self.wfile.write(text.encode())
        except OSError:  # the client stopped waiting
            pass


@pytest.fixture
def google(monkeypatch):
    sql.init_db()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Google)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Google.seen, Google.status, Google.silent, Google.calls = [], {}, set(), []
    Google.message = "This model is currently experiencing high demand."
    monkeypatch.setattr(openai_shim, "_resting", {})
    monkeypatch.setattr(claude, "_refresh_keys", lambda: None)
    for name, value in {"ai_provider": "auto", "anthropic_api_key": None, "openai_api_key": "", "ai_gateway_api_key": "", "gemini_api_key": "AQ.key",
                        "gemini_base_url": f"http://127.0.0.1:{server.server_port}/v1beta/openai/", "gemini_model": "fast", "gemini_backup_models": "second, third"}.items():
        monkeypatch.setattr(settings, name, value)
    claude._status.clear()
    claude._clients.clear()
    yield server
    server.shutdown()
    claude._status.clear()
    claude._clients.clear()


async def _events(text="hello", **kw):
    return [ev async for ev in agent.run_agent(text, user_id="gem-user", **kw)]


def _call(name="get_time", args="{}", id="c1", **extra):
    return {"id": id, "type": "function", "function": {"name": name, "arguments": args}, **extra}


def test_gemini_answers_and_comes_after_the_gateway(google, monkeypatch):
    assert claude.provider() == "gemini" and claude.available_models()[0]["name"] == "Gemini"
    assert asyncio.run(claude.complete("hi", max_tokens=300)) == "Hello from Gemini."
    assert Google.seen[0]["model"] == "fast"
    assert Google.seen[0]["max_tokens"] == 4000  # room for its thinking
    monkeypatch.setattr(settings, "ai_gateway_api_key", "gw")
    assert claude.configured() == ["gateway", "gemini"] and claude.provider() == "gateway"


@pytest.mark.parametrize("code", [404, 429, 503])
def test_a_busy_model_rests_while_the_next_one_answers(google, code):
    Google.status = {"fast": code}
    events = asyncio.run(_events())
    assert [e["model"] for e in events if e["type"] == "provider"] == ["fast", "second"]
    assert "".join(e["text"] for e in events if e["type"] == "text") == "Hello from Gemini."
    asyncio.run(_events())  # straight to the one that works
    assert [b["model"] for b in Google.seen] == ["fast", "second", "second"]
    openai_shim._resting["fast"] = 0  # rested
    assert claude.model_of("gemini") == "fast"


def test_a_model_that_does_not_answer_is_left(google, monkeypatch):
    monkeypatch.setattr(openai_shim, "PATIENCE", 0.3)
    Google.silent = {"fast"}
    started = time.monotonic()
    events = asyncio.run(_events())
    assert events[-1]["type"] == "done" and time.monotonic() - started < 1.4
    assert [b["model"] for b in Google.seen] == ["fast", "second"]


def test_when_every_model_is_busy_each_is_asked_once_and_it_is_explained(google):
    Google.status = {"fast": 503, "second": 503, "third": 429}
    Google.message = "You exceeded your current quota, please check your plan and billing details."
    with pytest.raises(Exception) as e:
        asyncio.run(claude.complete("hi"))
    assert [b["model"] for b in Google.seen] == ["fast", "second", "third"]
    assert "Google's limit" in claude.friendly_error(e.value, "gemini")
    assert claude._known("gemini") == "unknown"  # a free limit is not "out of credits"
    assert claude.model_of("gemini") in ("fast", "second")  # ready soonest


def test_tool_calls_go_back_with_their_signature(google):
    # Two calls in one answer, both without an index, as Google sends them.
    Google.calls = [_call(id="c1", extra_content=SIGNED), _call("calculate", '{"expression": "2+3"}', id="c2")]
    events = asyncio.run(_events())
    assert [e["name"] for e in events if e["type"] == "tool" and "ok" in e] == ["get_time", "calculate"]
    sent = next(m for m in Google.seen[1]["messages"] if m.get("tool_calls"))["tool_calls"]
    assert sent[0]["extra_content"] == SIGNED and "extra_content" not in sent[1]
    assert [m["tool_call_id"] for m in Google.seen[1]["messages"] if m["role"] == "tool"] == ["c1", "c2"]


def test_calls_signed_by_another_model_get_the_documented_placeholder(google, monkeypatch):
    Google.calls = [_call(extra_content=SIGNED)]
    real = agent.run_tool

    def tool_then_busy(*a):
        Google.status = {"fast": 503}
        return real(*a)
    monkeypatch.setattr(agent, "run_tool", tool_then_busy)
    asyncio.run(_events())
    retry = Google.seen[-1]
    assert retry["model"] == "second"
    assert next(m for m in retry["messages"] if m.get("tool_calls"))["tool_calls"][0]["extra_content"] == openai_shim.UNSIGNED


def test_other_services_never_get_gemini_fields():
    history = [{"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "x", "input": {}, "extra_content": SIGNED, "signed_by": "fast"}]}]
    assert "extra_content" not in openai_shim.request_kwargs({"messages": history}, "m", True)["messages"][0]["tool_calls"][0]
    assert openai_shim.request_kwargs({"messages": history}, "fast", True, True)["messages"][0]["tool_calls"][0]["extra_content"] == SIGNED


@pytest.mark.parametrize("message", ["Invalid Auth key.", "Please pass a valid API key.", "API key not valid."])
def test_a_wrong_key_is_explained(google, message):
    Google.status, Google.message = {"fast": 400}, message
    with pytest.raises(Exception) as e:
        asyncio.run(claude.complete("hi"))
    text = claude.friendly_error(e.value)
    assert "Gemini rejected its API key" in text and "--gemini" in text
    assert claude._status[("gemini", "AQ.key")]["status"] == "invalid_key" and len(Google.seen) == 1


def test_study_notes_use_gemini_and_its_backup(google):
    Google.status = {"fast": 503}
    assert _generate_openai("KNN", None, "", lambda *a: None)["markdown"] == "Hello from Gemini."
    assert [b["model"] for b in Google.seen] == ["fast", "second"]
