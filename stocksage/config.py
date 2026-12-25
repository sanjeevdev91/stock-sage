"""
Static configuration, read once from the environment (.env supported).

Anything a user may want to tune while the app is running (alert thresholds,
digests, quiet hours…) lives in the `settings` table instead — see
stocksage/settings.py.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _chain(name: str, default: str) -> list[tuple[str, str]]:
    """Parse "provider:model,provider:model" into [(provider, model), …]."""
    out = []
    for item in _env(name, default).split(","):
        item = item.strip()
        if ":" in item:
            provider, model = item.split(":", 1)
            out.append((provider.strip().lower(), model.strip()))
    return out


# Free-tier model chains. Order = preference. Aliases ("-latest") are used for
# Gemini so Google's model renames don't break the app; several Groq models are
# listed because Groq's free quota is per model (1k requests/day each).
DEFAULT_TEXT_CHAIN = (
    "groq:openai/gpt-oss-120b,"
    "groq:qwen/qwen3.8-27b,"
    "gemini:gemini-flash-lite-latest,"
    "groq:openai/gpt-oss-20b,"
    "gemini:gemini-flash-latest"
)
DEFAULT_VISION_CHAIN = (
    "gemini:gemini-flash-latest,"
    "gemini:gemini-flash-lite-latest"
)


@dataclass(frozen=True)
class Config:
    data_dir: Path = field(default_factory=lambda: (ROOT_DIR / _env("DATA_DIR", "./data")).resolve())
    # Optional Postgres URL (e.g. Neon's free tier). Blank = SQLite file in data_dir.
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL"))

    groq_api_key: str = field(default_factory=lambda: _env("GROQ_API_KEY"))
    gemini_api_key: str = field(default_factory=lambda: _env("GEMINI_API_KEY") or _env("GOOGLE_API_KEY"))
    text_chain: list = field(default_factory=lambda: _chain("LLM_TEXT_MODELS", DEFAULT_TEXT_CHAIN))
    vision_chain: list = field(default_factory=lambda: _chain("LLM_VISION_MODELS", DEFAULT_VISION_CHAIN))

    telegram_token: str = field(default_factory=lambda: _env("TELEGRAM_BOT_TOKEN"))
    telegram_chat_id: str = field(default_factory=lambda: _env("TELEGRAM_CHAT_ID"))

    host: str = field(default_factory=lambda: _env("HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(_env("PORT", "8000")))
    dashboard_username: str = field(default_factory=lambda: _env("DASHBOARD_USERNAME", "admin"))
    dashboard_password: str = field(default_factory=lambda: _env("DASHBOARD_PASSWORD"))
    run_scheduler: bool = field(default_factory=lambda: _env_bool("RUN_SCHEDULER", True))
    # NSE refuses many cloud servers (Render included). NSE_FETCH=false makes this host skip NSE calls;
    # the nse_feed job, run where NSE answers (.github/workflows/nse-feed.yml), fills the shared database.
    nse_fetch: bool = field(default_factory=lambda: _env_bool("NSE_FETCH", True))

    @property
    def ephemeral_disk(self) -> bool:
        """True on hosts that wipe local files on restart (Render's free plan)."""
        return _env_bool("RENDER", False) or _env_bool("EPHEMERAL_DISK", False)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "stocksage.db"

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_token and self.telegram_chat_id)

    def llm_available(self, provider: str) -> bool:
        return bool({"groq": self.groq_api_key, "gemini": self.gemini_api_key}.get(provider))


config = Config()

STORAGE_WARNING = ("This host wipes its disk on every restart, but no DATABASE_URL is set: the watchlist, "
                   "settings and alert history will be lost and old alerts re-sent. Add a free Postgres "
                   "DATABASE_URL (e.g. Neon); see deploy/DEPLOY.md.")

WEB_DIR = ROOT_DIR / "web"
SEED_DIR = Path(__file__).resolve().parent / "seed"
