"""The AI gateway (any OpenAI-compatible service) and automatic switching between providers.
A small local HTTP server plays the gateway, so the real SDK and the real request are tested."""
import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace as NS

import pytest

from app.agent import agent
from app.config import settings
from app.db import sql
from app.llm import claude, openai_shim

SCHEMA = {"type": "object", "properties": {"steps": {"type": "array", "items": {"type": "string"}}}, "required": ["steps"]}


class Gateway(BaseHTTPRequestHandler):
    seen: list = []
    reply = "Hello from the gateway."
    status = 200
    balance = None  # credits; like the real gateway, a question to the big model needs about 40

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Gateway.seen.append({"path": self.path, "auth": self.headers["Authorization"], "body": body})
        if Gateway.status != 200:
            return self._send(Gateway.status, "application/json", json.dumps({"error": {"message": "no"}}))
        need = 40.18 if "opus" in body["model"] else 0.04
        if Gateway.balance is not None and need > Gateway.balance:
            return self._send(402, "application/json", json.dumps({"error": {
                "message": f"Insufficient balance: need {need:.2f}, have {Gateway.balance}", "type": "insufficient_balance", "code": 402}}))
        if body.get("stream"):
            chunks = [{"choices": [{"index": 0, "delta": {"content": w}, "finish_reason": None}]} for w in Gateway.reply.split(" ")]
            chunks.append({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
            text = "".join(f"data: {json.dumps({'id': 'x', 'object': 'chat.completion.chunk', 'created': 0, 'model': 'm', **c})}\n\n" for c in chunks)
            return self._send(200, "text/event-stream", text + "data: [DONE]\n\n")
        msg = {"role": "assistant", "content": Gateway.reply}
        self._send(200, "application/json", json.dumps({"id": "x", "object": "chat.completion", "created": 0, "model": "m",
                                                      "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}]}))

    def do_GET(self):  # like the real gateway: no model list
        self._send(404, "application/json", '{"error": "Not found"}')

    def _send(self, code, kind, text):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(text.encode())


@pytest.fixture
def gateway(monkeypatch):
    sql.init_db()
    server = HTTPServer(("127.0.0.1", 0), Gateway)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Gateway.seen, Gateway.reply, Gateway.status = [], "Hello from the gateway.", 200
    Gateway.balance = None
    monkeypatch.setattr(openai_shim, "_saving_until", 0.0)
    monkeypatch.setattr(claude, "_refresh_keys", lambda: None)
    for name, value in {"ai_provider": "auto", "anthropic_api_key": None, "openai_api_key": "", "ai_gateway_api_key": "gw-key",
                        "ai_gateway_base_url": f"http://127.0.0.1:{server.server_port}/v1", "ai_gateway_model": "anthropic/claude-opus-5.5"}.items():
        monkeypatch.setattr(settings, name, value)
    claude._status.clear()
    claude._clients.clear()
    yield server
    server.shutdown()
    claude._status.clear()
    claude._clients.clear()


async def _events(**kw):
    return [ev async for ev in agent.run_agent("hello", user_id="gw-user", **kw)]


def test_gateway_request_uses_its_address_key_and_model(gateway):
    assert claude.provider() == "gateway"
    assert asyncio.run(claude.complete("hello", system="Be brief.")) == "Hello from the gateway."
    call = Gateway.seen[0]
    assert call["path"] == "/v1/chat/completions" and call["auth"] == "Bearer gw-key"
    assert call["body"]["model"] == "anthropic/claude-opus-5.5"
    assert call["body"]["messages"] == [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "hello"}]
    assert "max_tokens" in call["body"] and "max_completion_tokens" not in call["body"]


def test_chat_streams_from_the_gateway_and_says_who_answered(gateway):
    events = asyncio.run(_events(summary="They are planning a trip to Goa."))
    assert events[0] == {"type": "provider", "id": "gateway", "name": "AI gateway", "model": "anthropic/claude-opus-5.5", "switched": False}
    assert "".join(e["text"] for e in events if e["type"] == "text") == "Hellofromthegateway."
    system = Gateway.seen[0]["body"]["messages"][0]["content"]
    assert "planning a trip to Goa" in system and "Web search and web page reading are not available" in system


def test_json_answers_work_without_response_format(gateway):
    Gateway.reply = 'Sure:\n```json\n{"steps": ["Pack", "Book"]}\n```'
    assert asyncio.run(claude.complete_json("trip", SCHEMA, "Split it.")) == {"steps": ["Pack", "Book"]}
    body = Gateway.seen[0]["body"]
    assert "response_format" not in body and "JSON schema" in body["messages"][1]["content"]


class FailingStream:
    """A Claude client whose stream fails: at once, or after it has started to answer."""

    def __init__(self, error, first=()):
        self.error, self.first = error, first
        self.beta = NS(messages=self)

    def stream(self, **_):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def __aiter__(self):
        for text in self.first:
            yield NS(type="text", text=text)
        raise self.error


class Overloaded(Exception):
    status_code = 529


@pytest.fixture
def failing_claude(gateway, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-x")
    claude._status[("anthropic", "sk-ant-x")] = {"status": "ok", "at": 1e12}
    real = claude.make_client

    def use(error, first=()):
        monkeypatch.setattr(claude, "make_client", lambda which, key: FailingStream(error, first) if which == "anthropic" else real(which, key))
    return use


def test_chat_moves_to_the_next_provider_when_one_fails(failing_claude):
    failing_claude(Overloaded("overloaded"))
    events = asyncio.run(_events())
    assert [(e["id"], e["switched"]) for e in events if e["type"] == "provider"] == [("anthropic", False), ("gateway", True)]
    assert any(e["type"] == "text" for e in events) and events[-1]["type"] == "done"


@pytest.mark.parametrize("case", ["picked", "halfway", "own mistake", "named in .env"])
def test_no_silent_switch(failing_claude, monkeypatch, case):
    error = Exception("a bug of ours") if case == "own mistake" else Overloaded("overloaded")
    failing_claude(error, first=["Half a sen"] if case == "halfway" else ())
    if case == "named in .env":
        monkeypatch.setattr(settings, "ai_provider", "anthropic")
    with pytest.raises(type(error), match=str(error)):
        asyncio.run(_events(provider="anthropic" if case == "picked" else None))
    assert Gateway.seen == []


def test_picked_provider_answers_and_an_unknown_one_is_ignored(failing_claude):
    failing_claude(Exception("Claude must not be asked"))
    assert asyncio.run(_events(provider="gateway"))[0]["id"] == "gateway"
    assert [m["id"] for m in claude.available_models()] == ["anthropic", "gateway"]
    with pytest.raises(Exception, match="must not be asked"):
        asyncio.run(_events(provider="nonsense"))  # falls back to automatic, so Claude is first


@pytest.mark.parametrize("answer, status", [(400, "ok"), (401, "invalid_key"), (500, "unknown")])
def test_key_check_works_without_a_model_list(gateway, answer, status):
    Gateway.status = answer
    asyncio.run(claude._check("gateway", "gw-key"))
    assert claude._status[("gateway", "gw-key")]["status"] == status
    assert Gateway.seen[-1]["body"]["messages"] == []  # costs nothing


def test_a_cheaper_model_answers_when_the_balance_is_short(gateway):
    Gateway.balance = 39.49
    events = asyncio.run(_events())
    assert not [e for e in events if e["type"] == "error"]
    assert [e["model"] for e in events if e["type"] == "provider"] == ["anthropic/claude-opus-5.5", "anthropic/claude-haiku-5.5"]
    asyncio.run(_events())  # the next question goes straight there
    assert [s["body"]["model"].split("-")[1] for s in Gateway.seen] == ["opus", "haiku", "haiku"]
    assert claude.available_models()[0]["model"] == "anthropic/claude-haiku-5.5"


def test_one_shot_requests_use_the_cheaper_model_too(gateway):
    Gateway.balance = 39.49
    assert asyncio.run(claude.complete("hello")) == "Hello from the gateway."


def test_the_cheaper_model_can_be_turned_off(gateway, monkeypatch):
    monkeypatch.setattr(settings, "ai_gateway_budget_model", "")
    Gateway.balance = 39.49
    with pytest.raises(Exception, match="Insufficient balance"):
        asyncio.run(claude.complete("hello"))
    assert len(Gateway.seen) == 1


def test_an_empty_balance_is_explained_and_shown(gateway):
    Gateway.balance = 0.01
    with pytest.raises(Exception) as e:
        asyncio.run(claude.complete("hi"))
    assert "out of credits" in claude.friendly_error(e.value)
    assert claude._status[("gateway", "gw-key")]["status"] == "no_credits"
    assert len(Gateway.seen) == 2


def test_out_of_credits_beats_a_rejected_backup_key(gateway, monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "sk-old")
    claude._status[("gateway", "gw-key")] = {"status": "no_credits", "at": time.monotonic()}
    claude._status[("openai", "sk-old")] = {"status": "invalid_key", "at": time.monotonic()}
    assert claude.provider() == "gateway" and claude.key_status() == "no_credits"


def test_an_empty_balance_is_not_forgotten_by_a_key_check(gateway, monkeypatch):
    Gateway.balance = 0
    with pytest.raises(Exception, match="Insufficient balance"):
        asyncio.run(claude.complete("hi"))
    Gateway.status = 400  # the free key check: the key itself is fine
    asyncio.run(claude._check("gateway", "gw-key"))
    assert claude._known("gateway") == "no_credits"
    monkeypatch.setattr(claude, "NO_CREDITS_TTL", 0)  # later: it may have been topped up
    asyncio.run(claude._check("gateway", "gw-key"))
    assert claude._known("gateway") == "ok"


def test_rejected_gateway_key_is_explained(gateway):
    Gateway.status = 401
    with pytest.raises(Exception) as e:
        asyncio.run(claude.complete("hi"))
    message = claude.friendly_error(e.value)
    assert "AI gateway rejected its API key" in message and "--gateway" in message
    assert claude._status[("gateway", "gw-key")]["status"] == "invalid_key"


def test_hosted_health_waits_for_the_key_check(monkeypatch):
    """On Vercel the service is paused after each answer: the check must finish inside the request."""
    from fastapi.testclient import TestClient

    from app.main import app

    async def slow_check(which, key):
        await asyncio.sleep(0.3)
        claude._status[(which, key)] = {"status": "ok", "at": claude.time.monotonic()}
    monkeypatch.setattr(claude.settings, "ai_gateway_api_key", "gw-hosted")
    monkeypatch.setattr(claude, "_check", slow_check)
    monkeypatch.setattr(claude, "_checks", {})
    monkeypatch.setenv("VERCEL", "1")
    assert TestClient(app).get("/health").json()["claude"] == "ok"


def test_a_real_answer_clears_an_old_failure(monkeypatch):
    monkeypatch.setattr(claude.settings, "ai_gateway_api_key", "gw-again")
    claude._status[("gateway", "gw-again")] = {"status": "unreachable", "at": claude.time.monotonic()}
    claude.note_ok("gateway")
    assert claude.status_of("gateway") == "ok"
