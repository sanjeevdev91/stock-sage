"""
Test setup: a throwaway data directory and no external services.

Environment variables are set before `stocksage` is imported. python-dotenv
never overrides variables that already exist, so the real .env keys, database
and Telegram chat are never used by tests.

Tests use a temporary SQLite file. To run them against Postgres instead, point
STOCKSAGE_TEST_DATABASE_URL at an EMPTY, throwaway database: its tables are
dropped at the start of the run.
"""

import os
import sys
import tempfile
from pathlib import Path

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="stocksage-test-")
for key in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "GROQ_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY",
            "DASHBOARD_PASSWORD"):
    os.environ[key] = ""
os.environ["RUN_SCHEDULER"] = "false"
os.environ["DATABASE_URL"] = os.environ.get("STOCKSAGE_TEST_DATABASE_URL", "")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from stocksage import db  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def database():
    if db.is_postgres():
        with db.connect() as c:
            c.raw.execute("DROP SCHEMA public CASCADE")
            c.raw.execute("CREATE SCHEMA public")
    db.init_db()
    yield
    db.close()
