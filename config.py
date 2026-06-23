import os
from dotenv import load_dotenv

load_dotenv()   # reads .env into os.environ

# ── Paths ──────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH  = os.path.join(BASE_DIR, "data", "stock_sage.db")

# ── API Keys (from .env) ───────────────────────────────
GROQ_API_KEY     = os.getenv("GROQ_API_KEY")
TELEGRAM_TOKEN   = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# ── Scraper Behaviour ──────────────────────────────────
POLL_INTERVAL_MINUTES = 20       # how often the scheduler fires
NEWS_LOOKBACK_HOURS   = 4        # don't re-fetch news older than this

# ── Classifier Thresholds ─────────────────────────────
# An event must be HIGH impact to trigger a Telegram alert
ALERT_IMPACT_THRESHOLD = "high"