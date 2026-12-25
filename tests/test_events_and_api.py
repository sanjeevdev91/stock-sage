import pytest
from fastapi.testclient import TestClient

from stocksage import db, settings
from stocksage.events import store
from stocksage.timeutil import ago, iso
from stocksage.watchlist import stocks


# ── News matching & de-duplication ──────────────────────────────────────

def test_short_upper_aliases_are_case_sensitive():
    aliases = ["ITC", "ITC Limited"]
    assert stocks.mentions("ITC shares rise after Q3 results", aliases)
    assert not stocks.mentions("Bitcoin falls; itchy markets", aliases)


def test_ampersand_names_match_as_whole_words():
    aliases = ["M&M", "Mahindra"]
    assert stocks.mentions("M&M launches new SUV", aliases)
    assert not stocks.mentions("Mahindras Holdings files results", aliases)
    assert not stocks.mentions("M&Ms candy sales jump", aliases)


def test_hash_ignores_case_and_whitespace():
    assert store.make_hash("BEL", " Order Win ") == store.make_hash("bel", "order win")


def test_near_duplicate_headlines():
    db.execute("INSERT INTO events (symbol, source_type, title, fetched_at, published_at, content_hash, status) "
               "VALUES ('BEL', 'news', ?, ?, ?, 'h-dup-test', 'done')",
               ("Bharat Electronics bags Rs 1,200 crore order from Indian Army", iso(), iso()))
    assert store.is_near_duplicate("BEL", "Bharat Electronics bags ₹1,200 crore order from Indian Army - report")
    assert not store.is_near_duplicate("BEL", "Bharat Electronics Q3 profit jumps 30% on strong execution")


# ── Settings validation ─────────────────────────────────────────────────

def test_settings_validate_and_persist():
    settings.update({"alerts.price_move_pct": 4.5, "quiet.start": "22:30"})
    assert settings.get("alerts.price_move_pct") == 4.5
    assert settings.get("quiet.start") == "22:30"
    with pytest.raises(ValueError):
        settings.update({"alerts.price_move_pct": 99})
    with pytest.raises(ValueError):
        settings.update({"no.such.key": 1})


# ── API (no network: bootstrap and scheduler disabled) ──────────────────

@pytest.fixture(scope="module")
def client(monkeypatch_module):
    from stocksage.api import app as app_module
    monkeypatch_module.setattr(app_module, "_bootstrap", lambda: None)
    with TestClient(app_module.create_app()) as c:
        yield c


@pytest.fixture(scope="module")
def monkeypatch_module():
    mp = pytest.MonkeyPatch()
    yield mp
    mp.undo()


def test_health_and_site(client):
    assert client.get("/api/health").json()["ok"] is True
    page = client.get("/")
    assert page.status_code == 200 and "Stock Sage" in page.text
    assert page.headers["cache-control"] == "no-cache"
    assert client.get("/api/health").headers["cache-control"] == "no-store"


def test_unknown_api_path_is_json_404(client):
    r = client.get("/api/does-not-exist")
    assert r.status_code == 404 and "detail" in r.json()


def test_settings_endpoints(client):
    keys = {s["key"] for s in client.get("/api/settings").json()}
    assert "alerts.min_move_pct" in keys
    assert client.put("/api/settings", json={"alerts.volume_spike_x": 500}).status_code == 400
    assert client.put("/api/settings", json={"alerts.volume_spike_x": 4}).status_code == 200


def test_status_reports_interval_and_storage_warning(client, monkeypatch):
    from stocksage import db
    s = client.get("/api/status").json()
    assert s["scheduler"]["interval_minutes"] == 60 and s["database"] == db.backend_name() and s["warnings"] == []
    monkeypatch.setenv("RENDER", "true")  # a host that wipes its disk...
    warnings = client.get("/api/status").json()["warnings"]
    if db.is_postgres():
        assert warnings == []             # ...is fine with a DATABASE_URL
    else:
        assert "DATABASE_URL" in warnings[0]


def test_events_filters(client):
    db.execute("INSERT INTO events (symbol, source_type, title, fetched_at, published_at, content_hash, status, relevant, "
               "impact, sentiment) VALUES ('HAL', 'filing', 'HAL wins engine order', ?, ?, 'h-api-1', 'done', 1, 'high', 'bullish')",
               (iso(), ago(hours=2)))
    r = client.get("/api/events", params={"view": "important", "symbol": "HAL"}).json()
    assert r["total"] == 1 and r["items"][0]["title"] == "HAL wins engine order"
    assert client.get("/api/events", params={"sentiment": "bearish", "symbol": "HAL"}).json()["total"] == 0
    assert client.get("/api/events", params={"view": "nonsense"}).status_code == 422


def test_jobs_and_telegram_guard(client):
    assert client.post("/api/jobs/not-a-job/run").status_code == 404
    assert client.post("/api/telegram/test").status_code == 400   # not configured in tests


def test_portfolio_validation(client):
    bad = client.post("/api/portfolio/analyse", json={"holdings": [{"symbol": "BEL", "qty": -1, "avg_cost": 100}], "age": 30})
    assert bad.status_code == 422
    assert client.post("/api/portfolio/nope/insights").status_code == 410


def test_basic_auth_when_password_set(monkeypatch):
    from stocksage.api import app as app_module
    from stocksage.config import Config
    monkeypatch.setattr(app_module, "_bootstrap", lambda: None)
    monkeypatch.setattr(app_module, "config", Config(dashboard_password="s3cret", run_scheduler=False))
    with TestClient(app_module.create_app()) as c:
        assert c.get("/api/health").status_code == 200            # open for uptime monitors
        assert c.get("/api/settings").status_code == 401
        assert c.get("/api/settings", auth=("admin", "s3cret")).status_code == 200
        assert c.get("/", auth=("admin", "wrong")).status_code == 401
