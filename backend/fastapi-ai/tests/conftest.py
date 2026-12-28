"""Test setup: a throwaway data directory, so tests never touch your real database."""
import os
import sys
import tempfile
import types

import pytest

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="jarvis-test-")
os.environ["DATABASE_URL"] = ""
os.environ["S3_BUCKET"] = ""
os.environ["INTERNAL_API_KEY"] = "test-key"
# Never the real AI keys from .env: a test must not send anything or spend credits.
for _key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "AI_GATEWAY_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY"):
    os.environ[_key] = ""
os.environ["PC_WATCH_INTERVAL_SECONDS"] = "86400"  # the real PC watcher must not alert during tests

try:
    import anthropic  # noqa: F401
except ImportError:
    # The LLM is never called in these tests; a stub keeps them runnable where the SDK
    # can't load (e.g. a native dependency blocked by Windows Smart App Control).
    stub = types.ModuleType("anthropic")
    stub.AsyncAnthropic = object
    sys.modules["anthropic"] = stub


@pytest.fixture(autouse=True)
def _no_saved_ai_keys(monkeypatch):
    """The app re-reads keys from .env while it runs; tests don't."""
    from app.llm import claude
    monkeypatch.setattr(claude, "_read_env_keys", claude._refresh_keys, raising=False)
    monkeypatch.setattr(claude, "_refresh_keys", lambda: None)
