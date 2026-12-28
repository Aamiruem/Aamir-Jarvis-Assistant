"""Shared Claude client and request defaults (Anthropic Python SDK).

Credentials: ANTHROPIC_API_KEY from .env, or an `ant auth login` profile. When there is no working
Claude key and AI_GATEWAY_API_KEY, GEMINI_API_KEY or OPENAI_API_KEY is set, get_client() hands back a stand-in with
the same messages interface (app/llm/openai_shim.py), so every feature keeps working.
"""
import asyncio
import json
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar

import anthropic
from dotenv import dotenv_values

from app.config import settings

FALLBACK_BETA = "server-side-fallback-2026-07-01"

# The provider this request must use (the chat's model picker, or a switch after a failure).
# None = decide from AI_PROVIDER and which keys work.
_chosen: ContextVar[str | None] = ContextVar("azarvis_provider", default=None)

_clients: dict[tuple, object] = {}  # (provider, key, ...) -> client; only the current one per provider is kept
_env_seen: tuple = ()

# Keys re-read from the .env files when they change (so `npm run set-key` works without a restart).
# A real environment variable always wins over the file.
_KEYS = {
    "ANTHROPIC_API_KEY": "anthropic_api_key", "OPENAI_API_KEY": "openai_api_key",
    "AI_GATEWAY_API_KEY": "ai_gateway_api_key", "AI_GATEWAY_BASE_URL": "ai_gateway_base_url", "AI_GATEWAY_MODEL": "ai_gateway_model",
    "AI_GATEWAY_BUDGET_MODEL": "ai_gateway_budget_model",
    "GEMINI_API_KEY": "gemini_api_key", "GEMINI_MODEL": "gemini_model", "GEMINI_BACKUP_MODELS": "gemini_backup_models",
}


def _refresh_keys() -> None:
    global _env_seen
    files = [f for f in settings.model_config["env_file"] if f.exists()]
    stamp = tuple((str(f), f.stat().st_mtime) for f in files)
    if stamp == _env_seen:
        return
    _env_seen = stamp
    for env_name, field in _KEYS.items():
        if os.environ.get(env_name):
            continue
        for f in files:  # later files override earlier ones, as in config.Settings
            value = (dotenv_values(f).get(env_name) or "").strip()
            if value:
                setattr(settings, field, value)


def _current_key() -> str | None:
    """The Claude key (ANTHROPIC_API_KEY)."""
    _refresh_keys()
    return settings.anthropic_api_key


def _openai_key() -> str:
    _refresh_keys()
    return (settings.openai_api_key or "").strip()


def _gateway_key() -> str:
    _refresh_keys()
    return (settings.ai_gateway_api_key or "").strip()


def _gemini_key() -> str:
    _refresh_keys()
    return (settings.gemini_api_key or "").strip()


def key_of(which: str) -> str | None:
    return {"anthropic": _current_key, "gateway": _gateway_key, "gemini": _gemini_key, "openai": _openai_key}[which]() or None


def model_of(which: str) -> str:
    from app.llm.openai_shim import gateway_model, gemini_model
    return {"anthropic": settings.claude_model, "gateway": gateway_model(), "gemini": gemini_model(), "openai": settings.openai_model}[which]


def service_of(which: str) -> dict:
    """The address and model of a service that isn't OpenAI itself but answers like it; {} for the others."""
    url = {"gateway": settings.ai_gateway_base_url, "gemini": settings.gemini_base_url}.get(which)
    return {"base_url": url, "model": model_of(which)} if url else {}


def name_of(which: str) -> str:
    return {"anthropic": "Claude", "gateway": settings.ai_gateway_name, "gemini": "Gemini", "openai": "OpenAI"}[which]


# --- Which AI answers ---------------------------------------------------------------------
# AI_PROVIDER=auto (default): the first of Claude, the AI gateway, Gemini and OpenAI whose key is set and
# isn't known to be rejected or out of credits. Naming one ("anthropic", "gateway", "gemini", "openai")
# prefers it always.
PROVIDERS = ("anthropic", "gateway", "gemini", "openai")
CLAUDE_UNUSABLE = {"no_key", "invalid_key", "no_credits"}


def configured() -> list[str]:
    return [p for p in PROVIDERS if key_of(p)]


def _known(which: str) -> str:
    entry = _status.get((which, key_of(which)))
    return entry["status"] if entry else "unknown"


def provider() -> str:
    """"anthropic" | "gateway" | "gemini" | "openai": who answers requests right now."""
    have = configured()
    for wanted in (_chosen.get(), (settings.ai_provider or "auto").lower()):
        if wanted in have:
            return wanted
    if (settings.ai_provider or "").lower() == "anthropic" or not have:
        return "anthropic"
    # None usable: name the one that only needs a top-up, not a key that was never valid.
    return next((p for p in have if _known(p) not in CLAUDE_UNUSABLE),
                next((p for p in have if _known(p) == "no_credits"), have[0]))


@contextmanager
def using(which: str | None):
    """Everything inside the block is answered by this provider (None = no preference)."""
    token = _chosen.set(which)
    try:
        yield
    finally:
        _chosen.reset(token)


def next_provider(tried: set[str]) -> str | None:
    """Another provider to try after one failed. Only in automatic mode: a provider the owner
    named in AI_PROVIDER is never silently replaced."""
    if (settings.ai_provider or "auto").lower() != "auto":
        return None
    return next((p for p in configured() if p not in tried and _known(p) not in CLAUDE_UNUSABLE), None)


def should_switch(e: Exception) -> bool:
    """Is this the provider's problem (key, credits, limits, outage), so another one may work?"""
    if _status_for(e):
        return True
    code = getattr(e, "status_code", None)
    return isinstance(code, int) and (code in (402, 403, 408, 429) or code >= 500)


def make_client(which: str, key: str | None):
    if which == "anthropic":
        return anthropic.AsyncAnthropic(**({"api_key": key} if key else {}))
    from app.llm.openai_shim import AsyncOpenAIAsClaude
    return AsyncOpenAIAsClaude(key, **service_of(which))


def get_client():
    """The client for the provider in use. All answer client.beta.messages.create / .stream."""
    which = provider()
    key = key_of(which)
    ident = (which, key, *service_of(which).values())
    if ident not in _clients:
        for old in [k for k in _clients if k[0] == which]:
            del _clients[old]
        _clients[ident] = make_client(which, key)
    return _clients[ident]


async def ready_client():
    """get_client(), after making sure an unchecked Claude key really works when another provider could
    stand in for it, so the first request after a restart doesn't fail on a rejected Claude key."""
    key = _current_key()
    if (settings.ai_provider or "auto").lower() == "auto" and not _chosen.get() and key and len(configured()) > 1 and ("anthropic", key) not in _status:
        await _check("anthropic", key)
    return get_client()


# --- Is the key usable? (reported by /health, so the UI can say so before anyone chats) ------
KEY_CHECK_TTL = 300  # seconds a result is trusted (a failed check is retried sooner)
NO_CREDITS_TTL = 600  # seconds "out of credits" outlasts a key check, which can't see an empty balance
_status: dict[tuple, dict] = {}  # (provider, key) -> {"status", "at"}
_checks: dict[str, asyncio.Task] = {}


def note_api_error(e: Exception, which: str | None = None) -> None:
    """Called when a real request fails, so /health shows the problem without another API call."""
    status = _status_for(e)
    which = which or provider()
    if which == "gemini" and getattr(e, "status_code", None) == 429:
        return  # a free limit that opens again by itself, not an empty account
    if status:
        now = time.monotonic()
        _status[(which, key_of(which))] = {"status": status, "at": now, **({"empty_at": now} if status == "no_credits" else {})}


def _status_for(e: Exception) -> str | None:
    try:
        import openai
    except ImportError:  # the OpenAI stand-in is optional
        openai = None
    if isinstance(e, anthropic.AuthenticationError) or (openai and isinstance(e, openai.AuthenticationError)):
        return "invalid_key"
    # Newer OpenAI libraries leave Google's text out of the message, but still carry it in the body.
    text = f"{e} {getattr(e, 'body', None) or ''}".lower()
    if any(t in text for t in ("api key not valid", "pass a valid api key", "invalid auth key")):  # how Google says it, with HTTP 400
        return "invalid_key"
    if any(t in text for t in ("credit balance", "no credits", "insufficient_quota", "exceeded your current quota", "billing", "insufficient balance", "insufficient_balance", "insufficient funds")):
        return "no_credits"
    if isinstance(e, anthropic.APIConnectionError) or (openai and isinstance(e, openai.APIConnectionError)):
        return "unreachable"
    return None


def is_key_error(e: Exception) -> bool:
    return _status_for(e) == "invalid_key"


async def _check(which: str, key: str) -> None:
    try:
        await make_client(which, key).with_options(timeout=8, max_retries=0).models.list(limit=1)
        status = "ok"
    except Exception as e:  # noqa: BLE001 - any failure is reported, never raised
        status = _status_for(e) or "unknown"
    empty_at = _status.get((which, key), {}).get("empty_at")
    if status == "ok" and empty_at is not None and time.monotonic() - empty_at < NO_CREDITS_TTL:
        _status[(which, key)] = {"status": "no_credits", "at": time.monotonic(), "empty_at": empty_at}
        return
    _status[(which, key)] = {"status": status, "at": time.monotonic()}


def note_ok(which: str) -> None:
    """A real answer just came from this provider, so its key works."""
    _status[(which, key_of(which))] = {"status": "ok", "at": time.monotonic()}


async def finish_checks(seconds: float = 5) -> None:
    """Waits for running key checks. A hosted service is paused between requests, so a check left in the
    background there would time out while paused and wrongly report the AI as unreachable."""
    running = [t for t in _checks.values() if not t.done()]
    if running:
        await asyncio.wait(running, timeout=seconds)


def _status_of(which: str, key: str) -> str:
    """The last known status of one key; refreshes it in the background when stale. Never waits."""
    entry = _status.get((which, key))
    fresh = entry and time.monotonic() - entry["at"] < (KEY_CHECK_TTL if entry["status"] == "ok" else 30)
    task = _checks.get(which)
    if not fresh and (task is None or task.done()):
        try:
            _checks[which] = asyncio.get_running_loop().create_task(_check(which, key))
        except RuntimeError:  # no event loop (called from a script): leave the old answer
            pass
    return entry["status"] if entry else "unknown"


def status_of(which: str) -> str:
    key = key_of(which)
    return _status_of(which, key) if key else "no_key"


def key_status() -> str:
    """The AI key in use: "ok" | "no_key" | "invalid_key" | "no_credits" | "unreachable" | "unknown".
    With a working stand-in for a missing or rejected Claude key, that is "ok"."""
    claude = status_of("anthropic")  # also keeps the Claude check fresh while another provider answers
    which = provider()
    return claude if which == "anthropic" else status_of(which)


def claude_key_status() -> str:
    """The Claude key alone (for the Command Center's provider list)."""
    return status_of("anthropic")


def openai_key_status() -> str:
    return status_of("openai")


def gateway_key_status() -> str:
    return status_of("gateway")


def gemini_key_status() -> str:
    return status_of("gemini")


def available_models() -> list[dict]:
    """What the chat's model picker offers: every provider with a key, and which one answers now."""
    now = provider()
    return [{"id": p, "name": name_of(p), "model": model_of(p), "status": status_of(p), "active": p == now} for p in configured()]


def base_params(max_tokens: int = 16000) -> dict:
    """Parameters every Azarvis request shares. Use with client.beta.messages.*"""
    params: dict = {
        "model": settings.claude_model,
        "max_tokens": max_tokens,
        # Opus 5.5 always thinks adaptively; effort controls depth/cost (default medium).
        "output_config": {"effort": settings.claude_effort},
    }
    if settings.claude_fallbacks:
        # If a safety classifier declines, the API re-runs on a fallback model in the same call.
        params["betas"] = [FALLBACK_BETA]
        params["extra_body"] = {"fallbacks": settings.claude_fallbacks}
    return params


def text_of(message) -> str:
    return "".join(b.text for b in message.content if b.type == "text")


async def create_message(**params):
    """One request, no streaming. When the provider fails for its own reasons (rejected key, credits,
    limits, outage) and another one is set up, that one answers instead."""
    await ready_client()
    which, tried = provider(), set()
    while True:
        try:
            with using(which):
                client = get_client()
            return await client.beta.messages.create(**params)
        except Exception as e:
            tried.add(which)
            following = next_provider(tried) if should_switch(e) else None
            note_api_error(e, which)
            if following is None:
                raise
            which = following


async def complete(prompt_content, system: str | None = None, max_tokens: int = 16000) -> str:
    """One-shot (non-agent) request. prompt_content is a string or a list of content blocks."""
    params = base_params(max_tokens)
    if system:
        params["system"] = system
    response = await create_message(messages=[{"role": "user", "content": prompt_content}], **params)
    if response.stop_reason == "refusal":
        return "I can't help with that request."
    return text_of(response)


def parse_json(text: str):
    """The JSON in a reply, also when the model wrapped it in a code fence or a sentence."""
    try:
        return json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise
        return json.loads(text[start:end + 1])


async def complete_json(prompt: str, schema: dict, system: str, max_tokens: int = 4000) -> dict:
    """One-shot request whose answer follows a JSON schema. Raises ValueError if it doesn't parse."""
    params = base_params(max_tokens)
    params["output_config"] = {**params.get("output_config", {}), "format": {"type": "json_schema", "schema": schema}}
    response = await create_message(system=system, messages=[{"role": "user", "content": prompt}], **params)
    if response.stop_reason == "refusal":
        raise ValueError("I can't help with that request.")
    result = parse_json(text_of(response))
    if not isinstance(result, dict):
        raise ValueError("The AI's answer wasn't in the expected form.")
    return result


def friendly_error(e: Exception, which: str | None = None) -> str:
    """Plain-language message for the screen; the full error still goes to the server log."""
    which = which or provider()
    name, status, code = name_of(which), _status_for(e), getattr(e, "status_code", None)
    if status == "invalid_key" and which == "anthropic":
        return ("Azarvis can't reach Claude: the ANTHROPIC_API_KEY in .env was rejected (invalid or revoked). "
                "Create a new key at console.anthropic.com/settings/keys, then run \"npm run set-key\" in the "
                "project folder and paste it. It works right away, no restart needed.")
    if status == "invalid_key":
        command = {"gateway": "npm run set-key -- --gateway", "gemini": "npm run set-key -- --gemini"}.get(which, "npm run set-key")
        return f"{name} rejected its API key. Run \"{command}\" in the project folder and paste a new one. It works right away, no restart needed."
    if which == "gemini" and code == 429:
        return ("Google's limit for this Gemini key is used up for now. Wait a minute and try again; a daily limit opens again the next day.")
    if status == "no_credits":
        return ("Your Anthropic account is out of credits. Add credits at console.anthropic.com, then try again." if which == "anthropic"
                else f"Your {name} account is out of credits. Add credits there, then try again.")
    if status == "unreachable":
        return "Can't connect to the Claude API. Check your internet connection." if which == "anthropic" else f"Can't connect to {name}. Check your internet connection and its address in .env."
    if code == 403:
        return f"This API key isn't allowed to use the model {model_of(which)}. Check the model name in .env and your {name} plan."
    if code == 404 and which != "anthropic":
        return f"{name} doesn't know the model {model_of(which)}. Check the model name in .env."
    if code == 429:
        return f"{name} is rate-limiting requests right now. Wait a moment and try again."
    if isinstance(e, json.JSONDecodeError):
        return "The AI's answer couldn't be read. Please try again."
    if type(e) is ValueError:
        return str(e)
    return f"{type(e).__name__}: {e}"
