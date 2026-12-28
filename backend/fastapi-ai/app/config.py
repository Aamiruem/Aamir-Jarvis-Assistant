"""Central settings, read from environment variables or a .env file (pydantic-settings)."""
import os
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

SERVICE_DIR = Path(__file__).resolve().parent.parent   # backend/fastapi-ai
PROJECT_ROOT = SERVICE_DIR.parent.parent               # where the shared .env lives


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", SERVICE_DIR / ".env"),
        extra="ignore",
    )

    # LLM
    anthropic_api_key: str | None = None
    claude_model: str = "claude-opus-5-5"
    claude_effort: str = "medium"          # low | medium | high | xhigh | max
    claude_fallbacks: str = "default"      # server-side refusal fallback; "" disables
    enable_web_search: bool = True         # Anthropic server-side web_search + web_fetch tools
    agent_max_steps: int = 8

    # Assistant behaviour
    default_timezone: str = "Asia/Kolkata"   # used when the user gives a time without a zone
    reminder_interval_seconds: int = 30      # how often the scheduler checks for due reminders
    pc_watch_interval_seconds: int = 30      # how often the PC watcher looks at battery, disk, downloads…
    system_control: bool = True              # open apps/sites, volume, lock... on THIS PC (false on servers)

    # Data
    # On Vercel only /tmp can be written, and it is emptied now and then: set DATABASE_URL there.
    data_dir: Path = Path("/tmp/azarvis") if os.environ.get("VERCEL") else SERVICE_DIR / "data"
    database_url: str = ""                 # empty -> SQLite file in data_dir
    rag_embedder: str = "tfidf"            # tfidf | sentence-transformers

    # AWS
    s3_bucket: str | None = None
    s3_endpoint_url: str | None = None  # S3-compatible store, e.g. https://storage.googleapis.com (Google Cloud Storage)
    aws_region: str = "ap-south-1"

    # Security / networking
    internal_api_key: str = "change-me-internal-key"
    cors_origins: str = "http://localhost:5173,http://localhost:3000,http://localhost:8501"
    # WhatsApp Jarvis (app/whatsapp/): messages arrive at the Express API's webhook on Vercel and
    # this PC fetches them from WHATSAPP_RELAY_URL with WHATSAPP_RELAY_KEY (no tunnel, no open port).
    # WHATSAPP_OWNER_NUMBER: your number with country code, digits only (e.g. 91XXXXXXXXXX): only
    # that number can give commands. WHATSAPP_USER_ID: whose tasks to use ("" = the most active user
    # on this PC). GROQ_API_KEY (free tier): understands WhatsApp voice notes (Whisper).
    whatsapp_relay_url: str = ""
    whatsapp_relay_key: str = ""
    whatsapp_owner_number: str = ""
    whatsapp_user_id: str = ""
    azarvis_user_id: str = ""   # your account id (Account tab); also used by the CLI / MCP server
    jarvis_user_id: str = ""    # older name of the same setting
    whatsapp_poll_seconds: float = 3.0
    groq_api_key: str = ""
    # OpenAI: answers instead of Claude when the Claude key is missing, rejected or out of credits
    # (AI_PROVIDER=auto), or always (AI_PROVIDER=openai). See app/llm/openai_shim.py.
    openai_api_key: str = ""
    ai_provider: str = "auto"              # auto | anthropic | gateway | gemini | openai
    openai_model: str = "gpt-5.5"
    openai_max_tokens: int = 16000
    # AI gateway: any OpenAI-compatible service (base URL + key + model name). Used only when
    # AI_GATEWAY_API_KEY is set. Everything a chat needs (messages, memories, document passages,
    # images) is sent to that service, so use one you trust.
    ai_gateway_api_key: str = ""
    ai_gateway_base_url: str = "https://api.cantrustai.xyz/v1"
    ai_gateway_model: str = "anthropic/claude-opus-5.5"
    ai_gateway_budget_model: str = "anthropic/claude-haiku-5.5"  # answers when the balance can't cover the model above; empty = never
    ai_gateway_name: str = "AI gateway"    # how it is shown in the app
    # Google Gemini, through Google's own OpenAI-compatible address. A model that is busy, over its free
    # limit or retired rests for a few minutes while the next one in the list answers.
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"  # the fastest; the bigger ones are often busy
    gemini_backup_models: str = "gemini-3.1-flash-lite, gemini-3.8-flash"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    # Optional threat intelligence for Cyber Ops investigations (free tier at virustotal.com). Empty = not used.
    virustotal_api_key: str = ""
    # Bookings (app/booking). Each provider stays "not connected" until its key is set; nothing is simulated.
    duffel_access_token: str = ""  # flights + hotels (Stays needs Duffel to enable it); duffel_test_... = sandbox
    ticketmaster_api_key: str = ""  # event search (Discovery API, search only)
    razorpay_key_id: str = ""  # rzp_test_... = test mode
    razorpay_key_secret: str = ""
    razorpay_webhook_secret: str = ""  # Razorpay Dashboard → Webhooks: settles payments/refunds even if the browser closes
    booking_pay_from_balance: bool = False
    # Project HQ (app/projects): optional keys that lift the free limits of the public APIs it reads.
    pagespeed_api_key: str = ""  # Google PageSpeed Insights (Lighthouse + Core Web Vitals); keyless quota is shared and often exhausted
    github_token: str = ""  # read-only token: higher GitHub API limits, private repos  # live bookings without Razorpay: pay from your own Duffel balance
    openrouter_api_key: str = ""

    # Local bridge (app/routers/local_bridge.py): these websites may read this PC's read-only
    # device details (CPU, memory, disk, battery, wired/Wi-Fi) from the browser. "" turns it off.
    local_bridge_origins: str = "https://azarvis-app.vercel.app,https://azarvis-ai.vercel.app,http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173"

    @property
    def sqlalchemy_url(self) -> str:
        url = self.database_url.strip()
        if not url:
            return f"sqlite:///{(self.data_dir / 'jarvis.db').as_posix()}"
        # Hosts (Render, Heroku, Neon) give postgres:// or postgresql:// URLs; the installed driver is psycopg 3.
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix):]
        return url


settings = Settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
