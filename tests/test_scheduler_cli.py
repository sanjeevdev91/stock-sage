import psutil
import pytest

from stocksage import __main__ as cli, db, scheduler, settings


def test_interval_setting_defaults_to_60_and_is_validated():
    assert settings.get("monitor.interval_minutes") == 60
    with pytest.raises(ValueError):
        settings.update({"monitor.interval_minutes": 5})
    with pytest.raises(ValueError):
        settings.update({"monitor.interval_minutes": 500})


def test_monitor_round_runs_every_step_in_order(monkeypatch):
    calls = []

    def stub(name, fail=False):
        def fn():
            calls.append(name)
            if fail:
                raise RuntimeError("boom")
            return {"step": name}
        return fn

    jobs = dict(scheduler.JOBS)
    for name in scheduler.CYCLE_STEPS:
        jobs[name] = (stub(name, fail=name == "insider"), name)
    monkeypatch.setattr(scheduler, "JOBS", jobs)
    jobs["cycle"] = (scheduler.job_cycle, "Monitor round")
    monkeypatch.setattr(scheduler, "catch_up", lambda: [])  # tested on its own; would run real jobs here

    res = scheduler.run_job("cycle")
    assert calls == list(scheduler.CYCLE_STEPS)          # a failing step doesn't stop the round
    assert res["status"] == "error" and "insider" in res["error"]
    rows = {r["job"]: r["status"] for r in db.query("SELECT job, status FROM job_runs WHERE job IN "
                                                       "('news', 'insider', 'classify_alert')")}
    assert rows["news"] == "ok" and rows["insider"] == "error" and rows["classify_alert"] == "ok"


def test_status_marks_round_steps():
    jobs = {j["job"]: j for j in scheduler.status()}
    assert "cycle" in jobs and jobs["news"]["in_cycle"] and not jobs["deals"]["in_cycle"]


def test_pid_check_rejects_reused_pids():
    me = psutil.Process()
    assert cli._live_process({"pid": me.pid, "create_time": me.create_time()}) is not None
    assert cli._live_process({"pid": me.pid, "create_time": me.create_time() - 3600}) is None
    assert cli._live_process(None) is None
    assert cli._live_process({"pid": "x"}) is None


def test_classification_keeps_going_until_nothing_is_pending(monkeypatch):
    from stocksage.alerts import dispatcher
    from stocksage.events import pipeline
    left = {"n": 100}

    def fake_batch():
        done = min(48, left["n"])
        left["n"] -= done
        return {"pending": done, "classified": done, "llm_calls": 1}

    monkeypatch.setattr(pipeline, "classify_pending", fake_batch)
    monkeypatch.setattr(dispatcher, "dispatch_events", lambda: {"sent": 0})
    monkeypatch.setattr(scheduler.db, "scalar", lambda sql, params=(): left["n"])
    monkeypatch.setattr(scheduler, "_ai_hours", lambda: True)  # market hours (the 3-hour cadence is tested elsewhere)
    res = scheduler.job_classify_alert()
    assert res["classified"] == 100 and res["llm_calls"] == 3 and left["n"] == 0


def test_saved_holidays_load_without_the_scheduler(monkeypatch):
    """Website-only mode (no scheduler) must still know NSE holidays, or the header says "Market open" on one."""
    from datetime import date
    from stocksage import timeutil
    monkeypatch.setattr(timeutil, "_holidays", set())
    db.execute("INSERT INTO settings (key, value) VALUES ('_internal.holidays', ?) "
               "ON CONFLICT (key) DO UPDATE SET value = excluded.value", ('["2026-12-25"]',))
    try:
        scheduler.load_holidays()
        assert not timeutil.is_trading_day(date(2026, 12, 25))
        assert timeutil.is_trading_day(date(2026, 12, 24))
    finally:
        db.execute("DELETE FROM settings WHERE key = '_internal.holidays'")
