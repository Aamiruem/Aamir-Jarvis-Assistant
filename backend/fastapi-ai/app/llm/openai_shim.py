"""OpenAI as a stand-in for Claude: the same `client.beta.messages.create / .stream` calls the rest
of Azarvis makes, answered by OpenAI's Chat Completions API.

Used when there is no working Claude key but OPENAI_API_KEY is set (or AI_PROVIDER=openai), and for
the AI gateway (AI_GATEWAY_*: any service with the same API shape at another base URL) and Google Gemini
(GEMINI_*: Google's own address with that API shape), so chat, the agent's tools, voice, notes, vision,
planning and summaries all keep working.

What carries over: system prompts, text, images (base64), your own tools (tool_use / tool_result),
streaming text, JSON-schema output (output_config.format) and token usage. What doesn't:
Anthropic's server tools (web_search, web_fetch) are left out, and thinking blocks are dropped.
"""
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace as NS

import openai

from app.config import settings

# Anthropic stop reasons the callers check, from OpenAI finish reasons.
STOP = {"stop": "end_turn", "tool_calls": "tool_use", "function_call": "tool_use", "length": "max_tokens", "content_filter": "refusal"}
EFFORT = {"low": "low", "medium": "medium", "high": "high", "xhigh": "high", "max": "high"}


def _get(block, key, default=None):
    """A content block may be a dict (built by our code) or an object (a previous response)."""
    return block.get(key, default) if isinstance(block, dict) else getattr(block, key, default)


def _text_of_blocks(content) -> str:
    if isinstance(content, str):
        return content
    return "\n\n".join(_get(b, "text", "") for b in content if _get(b, "type") == "text")


def _user_parts(content) -> list[dict] | str:
    if isinstance(content, str):
        return content
    parts = []
    for b in content:
        kind = _get(b, "type")
        if kind == "text":
            parts.append({"type": "text", "text": _get(b, "text", "")})
        elif kind == "image":
            src = _get(b, "source", {}) or {}
            if _get(src, "type") == "base64":
                parts.append({"type": "image_url", "image_url": {"url": f"data:{_get(src, 'media_type')};base64,{_get(src, 'data')}"}})
            elif _get(src, "type") == "url":
                parts.append({"type": "image_url", "image_url": {"url": _get(src, "url")}})
    return parts


def _tool_result_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return _text_of_blocks(content) or json.dumps([_get(b, "type") for b in content])
    return json.dumps(content, default=str)


# Gemini signs its tool calls and refuses a conversation that brings one back without its signature. For
# a call another model made there is none; this is the value Google documents for that case.
UNSIGNED = {"google": {"thought_signature": "skip_thought_signature_validator"}}


def _sign(calls: list[dict], blocks: list, model: str) -> None:
    """Gives Gemini's tool calls their signatures back. In a group of calls only the first must have one."""
    for i, (call, b) in enumerate(zip(calls, blocks)):
        own = _get(b, "extra_content") if _get(b, "signed_by") == model else None
        if own or i == 0:
            call["extra_content"] = own or UNSIGNED


def to_openai_messages(system, messages: list, gemini: str | None = None) -> list[dict]:
    """Anthropic-style system + messages → Chat Completions messages. gemini: the Gemini model they are for."""
    out: list[dict] = []
    sys_text = _text_of_blocks(system) if system else ""
    if sys_text:
        out.append({"role": "system", "content": sys_text})
    for m in messages:
        role, content = m["role"], m["content"]
        if role == "assistant":
            if isinstance(content, str):
                out.append({"role": "assistant", "content": content})
                continue
            text = _text_of_blocks(content)
            uses = [b for b in content if _get(b, "type") == "tool_use"]
            calls = [
                {"id": _get(b, "id"), "type": "function", "function": {"name": _get(b, "name"), "arguments": json.dumps(_get(b, "input") or {})}}
                for b in uses
            ]
            if gemini:
                _sign(calls, uses, gemini)
            msg: dict = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
            continue
        # user: tool results become "tool" messages; anything else stays a user message
        if isinstance(content, list) and any(_get(b, "type") == "tool_result" for b in content):
            for b in content:
                if _get(b, "type") == "tool_result":
                    body = _tool_result_text(_get(b, "content", ""))
                    if _get(b, "is_error"):
                        body = f"[tool error] {body}"
                    out.append({"role": "tool", "tool_call_id": _get(b, "tool_use_id"), "content": body})
            rest = [b for b in content if _get(b, "type") != "tool_result"]
            if rest:
                out.append({"role": "user", "content": _user_parts(rest)})
            continue
        out.append({"role": "user", "content": _user_parts(content)})
    return out


def to_openai_tools(tools: list | None) -> list[dict] | None:
    """Our own tools only; Anthropic server tools (web_search_*, web_fetch_*) have no equivalent here."""
    fns = [
        {"type": "function", "function": {"name": t["name"], "description": t.get("description", ""), "parameters": t.get("input_schema") or {"type": "object", "properties": {}}}}
        for t in tools or [] if "input_schema" in t
    ]
    return fns or None


def request_kwargs(params: dict, model: str | None = None, compatible: bool = False, gemini: bool = False) -> dict:
    """Anthropic request params → Chat Completions arguments.
    compatible: another service with OpenAI's API shape; those know the older "max_tokens" name.
    gemini: that service is Google Gemini."""
    model = model or settings.openai_model
    limit = min(int(params.get("max_tokens") or 4000), settings.openai_max_tokens)
    if gemini:  # its thinking counts too, so a small limit would leave no room for the answer
        limit = max(limit, 4000)
    kwargs: dict = {
        "model": model,
        "messages": to_openai_messages(params.get("system"), params.get("messages", []), model if gemini else None),
        "max_tokens" if compatible else "max_completion_tokens": limit,
    }
    tools = to_openai_tools(params.get("tools"))
    if tools:
        kwargs["tools"] = tools
    config = params.get("output_config") or {}
    fmt = config.get("format")
    if fmt and fmt.get("type") == "json_schema" and compatible:  # not every service accepts response_format
        note = "Answer with only one JSON object, no code fence and no other text, that matches this JSON schema:\n" + json.dumps(fmt["schema"])
        kwargs["messages"].insert(1 if kwargs["messages"][:1] and kwargs["messages"][0]["role"] == "system" else 0, {"role": "system", "content": note})
    elif fmt and fmt.get("type") == "json_schema":
        kwargs["response_format"] = {"type": "json_schema", "json_schema": {"name": "result", "schema": fmt["schema"]}}
    effort = EFFORT.get(config.get("effort", ""))
    if effort and (gemini or model.startswith(("gpt-5", "gpt-6", "o1", "o3", "o4"))):  # reasoning models only
        kwargs["reasoning_effort"] = effort
    return kwargs


# When a prepaid gateway says the balance can't cover a question (HTTP 402), its cheaper model answers
# instead (AI_GATEWAY_BUDGET_MODEL), and keeps answering for a while so each message isn't refused first.
SAVE_FOR = 600  # seconds
_saving_until = 0.0


def gateway_model() -> str:
    """The gateway model answering now: the chosen one, or the cheaper one while saving."""
    if settings.ai_gateway_budget_model and time.monotonic() < _saving_until:
        return settings.ai_gateway_budget_model
    return settings.ai_gateway_model


def _cheaper(e: Exception, kwargs: dict) -> dict | None:
    global _saving_until
    cheap = settings.ai_gateway_budget_model
    if getattr(e, "status_code", None) != 402 or not cheap or kwargs["model"] != settings.ai_gateway_model or kwargs["model"] == cheap:
        return None
    _saving_until = time.monotonic() + SAVE_FOR
    return {**kwargs, "model": cheap}


# A Gemini model that is busy, over its free limit or retired rests while the next one answers.
REST_FOR = {404: 3600, 429: 300}  # seconds; anything else (busy, an outage): a minute
BUSY = {404, 429, 500, 502, 503, 504}
# A busy model may also just not answer. Seconds it gets to begin (streamed) or finish (not streamed)
# while another one could answer instead.
PATIENCE, PATIENCE_WHOLE = 15, 60
_resting: dict[str, float] = {}


def gemini_models() -> list[str]:
    names = [settings.gemini_model, *settings.gemini_backup_models.split(",")]
    return list(dict.fromkeys(n.strip() for n in names if n.strip()))


def gemini_model() -> str:
    """The Gemini model to ask now: the first that isn't resting; with all of them resting, the one
    that is ready soonest."""
    now, models = time.monotonic(), gemini_models()
    return next((m for m in models if _resting.get(m, 0) <= now), None) or min(models, key=lambda m: _resting[m])


def is_gemini(base_url) -> bool:
    return bool(base_url) and str(base_url).rstrip("/") == settings.gemini_base_url.rstrip("/")


def _another_gemini(tried: set[str]) -> str | None:
    now = time.monotonic()
    return next((m for m in gemini_models() if m not in tried and _resting.get(m, 0) <= now), None)


def _next_gemini(e: Exception, kwargs: dict, tried: set[str]) -> dict | None:
    code = getattr(e, "status_code", None)
    if code not in BUSY and not isinstance(e, TimeoutError):
        return None
    _resting[kwargs["model"]] = time.monotonic() + REST_FOR.get(code, 60)
    model = _another_gemini(tried)
    if model is None:
        return None
    # Another model's signatures mean nothing to this one.
    messages = [{**m, "tool_calls": [{**c, "extra_content": UNSIGNED} if "extra_content" in c else c for c in m["tool_calls"]]}
                if m.get("tool_calls") else m for m in kwargs["messages"]]
    return {**kwargs, "model": model, "messages": messages}


def _instead(client, e: Exception, kwargs: dict, tried: set[str]) -> dict | None:
    """The same request for another model of this service, or None when there is nothing left to try."""
    tried.add(kwargs["model"])
    return _next_gemini(e, kwargs, tried) if is_gemini(getattr(client, "base_url", None)) else _cheaper(e, kwargs)


async def _create(client: openai.AsyncOpenAI, kwargs: dict, **extra):
    """(the answer, the model that gave it)"""
    tried: set[str] = set()
    while True:
        limit = None
        if is_gemini(getattr(client, "base_url", None)) and _another_gemini({*tried, kwargs["model"]}):
            limit = PATIENCE if extra.get("stream") else PATIENCE_WHOLE
        try:
            return await asyncio.wait_for(client.chat.completions.create(**kwargs, **extra), limit), kwargs["model"]
        except (openai.APIStatusError, TimeoutError) as e:
            following = _instead(client, e, kwargs, tried)
            if following is None:
                raise
            kwargs = following


def _create_sync(client: openai.OpenAI, kwargs: dict, **extra):
    tried: set[str] = set()
    while True:
        try:
            return client.chat.completions.create(**kwargs, **extra), kwargs["model"]
        except openai.APIStatusError as e:
            following = _instead(client, e, kwargs, tried)
            if following is None:
                raise
            kwargs = following


def _message(text: str, calls: list[dict], finish: str | None, usage, refusal: str | None = None, model: str | None = None) -> NS:
    content = []
    if text:
        content.append(NS(type="text", text=text))
    for c in calls:
        try:
            args = json.loads(c["arguments"] or "{}")
        except ValueError:
            args = {}
        block = NS(type="tool_use", id=c["id"], name=c["name"], input=args)
        if c.get("extra_content"):
            block.extra_content, block.signed_by = c["extra_content"], model
        content.append(block)
    stop = "refusal" if refusal else STOP.get(finish or "stop", "end_turn")
    if calls and stop == "end_turn":
        stop = "tool_use"
    return NS(
        content=content,
        stop_reason=stop,
        usage=NS(input_tokens=getattr(usage, "prompt_tokens", 0) or 0, output_tokens=getattr(usage, "completion_tokens", 0) or 0),
        model=model or settings.openai_model,
        role="assistant",
    )


def from_completion(resp, model: str | None = None) -> NS:
    choice = resp.choices[0]
    msg = choice.message
    calls = [{"id": t.id, "name": t.function.name, "arguments": t.function.arguments, "extra_content": getattr(t, "extra_content", None)}
             for t in (msg.tool_calls or [])]
    return _message(msg.content or "", calls, choice.finish_reason, resp.usage, getattr(msg, "refusal", None), model)


class _Collector:
    """Builds the final message from streamed chunks (text deltas and tool-call pieces)."""

    def __init__(self, model: str | None = None):
        self.model = model
        self.text: list[str] = []
        self.calls: list[dict] = []
        self._slot: dict[int, dict] = {}  # the call each stream index is writing to
        self.finish = None
        self.usage = None
        self.refusal = None

    def add(self, chunk) -> str:
        if getattr(chunk, "usage", None):
            self.usage = chunk.usage
        if not chunk.choices:
            return ""
        choice = chunk.choices[0]
        if choice.finish_reason:
            self.finish = choice.finish_reason
        delta = choice.delta
        if getattr(delta, "refusal", None):
            self.refusal = (self.refusal or "") + delta.refusal
        for t in delta.tool_calls or []:
            call = self._slot.get(t.index)
            # Gemini gives several calls the same index; a new id then means a new call.
            if call is None or (t.id and call["id"] and t.id != call["id"]):
                call = self._slot[t.index] = {"id": "", "name": "", "arguments": ""}
                self.calls.append(call)
            if t.id:
                call["id"] = t.id
            if t.function and t.function.name:
                call["name"] += t.function.name
            if t.function and t.function.arguments:
                call["arguments"] += t.function.arguments
            if getattr(t, "extra_content", None):
                call["extra_content"] = t.extra_content
        piece = delta.content or ""
        if piece:
            self.text.append(piece)
        return piece

    def final(self) -> NS:
        return _message("".join(self.text), self.calls, self.finish, self.usage, self.refusal, self.model)


class _AsyncStream:
    def __init__(self, client: openai.AsyncOpenAI, params: dict, model: str | None = None, compatible: bool = False):
        self._client, self._col = client, _Collector(model)
        self._kwargs = request_kwargs(params, model, compatible, is_gemini(getattr(client, "base_url", None)))

    async def __aenter__(self):
        self._stream, self.used_model = await _create(self._client, self._kwargs, stream=True, stream_options={"include_usage": True})
        self._col.model = self.used_model
        return self

    async def __aexit__(self, *exc):
        close = getattr(self._stream, "close", None)
        if close:
            await close()
        return False

    async def __aiter__(self):
        if getattr(self, "_done", False):
            return
        async for chunk in self._stream:
            piece = self._col.add(chunk)
            if piece:
                yield NS(type="text", text=piece)
        self._done = True

    async def get_final_message(self) -> NS:
        if not getattr(self, "_done", False):  # drain anything the caller didn't read
            async for _ in self.__aiter__():
                pass
        return self._col.final()


class _AsyncMessages:
    def __init__(self, client, model: str | None = None, compatible: bool = False):
        self._client, self._model, self._compatible = client, model, compatible

    async def create(self, **params) -> NS:
        kwargs = request_kwargs(params, self._model, self._compatible, is_gemini(getattr(self._client, "base_url", None)))
        answer, model = await _create(self._client, kwargs)
        return from_completion(answer, model)

    def stream(self, **params) -> _AsyncStream:
        return _AsyncStream(self._client, params, self._model, self._compatible)


class AsyncOpenAIAsClaude:
    """Looks like anthropic.AsyncAnthropic for the calls Azarvis makes."""

    def __init__(self, api_key: str, timeout: float | None = None, max_retries: int = 2,
                 base_url: str | None = None, model: str | None = None):
        """base_url + model: another service with OpenAI's API shape (the AI gateway, Gemini); None = OpenAI itself."""
        self.provider = "gemini" if is_gemini(base_url) else "gateway" if base_url else "openai"
        if self.provider == "gemini":  # the next model answers sooner than waiting to ask a busy one again
            max_retries = 0
        self._base_url, self._model = base_url, model
        extra = {"base_url": base_url} if base_url else {}
        self._client = openai.AsyncOpenAI(api_key=api_key, timeout=timeout or 600, max_retries=max_retries, **extra)
        self.messages = _AsyncMessages(self._client, model, bool(base_url))
        self.beta = NS(messages=self.messages)
        self.models = NS(list=self._list_models)
        self._key = api_key

    async def _list_models(self, limit: int = 1):
        try:
            return await self._client.models.list()
        except openai.NotFoundError:
            if not self._base_url:
                raise
        # This gateway has no model list. An empty question tests the key for free: a wrong key gets
        # 401 (raised), a good one only a complaint about the question.
        try:
            await self._client.chat.completions.create(model=self._model, messages=[], max_tokens=1)
        except (openai.BadRequestError, openai.UnprocessableEntityError) as e:
            if any(t in str(e).lower() for t in ("credit", "quota", "billing", "api key", "api_key")):
                raise

    def with_options(self, timeout: float | None = None, max_retries: int | None = None) -> "AsyncOpenAIAsClaude":
        return AsyncOpenAIAsClaude(self._key, timeout=timeout, max_retries=2 if max_retries is None else max_retries,
                                   base_url=self._base_url, model=self._model)


def stream_text_sync(api_key: str, system: str, user_text: str, max_tokens: int, on_text,
                     base_url: str | None = None, model: str | None = None) -> NS:
    """Blocking, streamed one-shot request (for background threads): calls on_text(piece), returns the final message."""
    gemini = is_gemini(base_url)
    client = openai.OpenAI(api_key=api_key, **({"base_url": base_url} if base_url else {}), **({"max_retries": 0} if gemini else {}))
    params = {"system": system, "messages": [{"role": "user", "content": user_text}], "max_tokens": max_tokens,
              "output_config": {"effort": settings.claude_effort}}
    stream, used = _create_sync(client, request_kwargs(params, model, bool(base_url), gemini), stream=True, stream_options={"include_usage": True})
    col = _Collector(used)
    for chunk in stream:
        piece = col.add(chunk)
        if piece:
            on_text(piece)
    return col.final()
