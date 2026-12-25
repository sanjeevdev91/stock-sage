"""
Run Stock Sage:  python -m stocksage [command]

  start     start in the background (you can close the terminal) and print the URL
  stop      stop the background copy
  restart   stop, then start
  status    is it running? last and next monitor round, alerts today
  logs      show the last lines of the log  (-n 100 for more)
  run       run in this terminal until Ctrl+C (the default; used by servers)

Options for start / run:
  --host / --port     override HOST / PORT from .env
  --no-scheduler      website only: no monitor, no Telegram bot
Other:
  --job NAME          run one background job now, print the result and exit

On Windows, start.cmd / stop.cmd / status.cmd in this folder do the same:
type .\\start, .\\stop or .\\status.
"""

from __future__ import annotations

import argparse
import atexit
import json
import logging
import os
import socket
import subprocess
import sys
import time
import urllib.request
from logging.handlers import RotatingFileHandler
from pathlib import Path

DETACHED_ENV = "STOCKSAGE_DETACHED"


def _setup_logging(data_dir: Path, console: bool = True) -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    data_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    file = RotatingFileHandler(data_dir / "stocksage.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    file.setFormatter(fmt)
    handlers: list[logging.Handler] = [file]
    if console:
        out = logging.StreamHandler(sys.stderr)  # stdout stays clean for --job JSON
        out.setFormatter(fmt)
        handlers.append(out)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers[:] = handlers
    for noisy in ("yfinance", "urllib3", "apscheduler.executors.default", "httpx", "peewee", "psycopg.pool"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


# ─────────────────────────────────────────────────────────────────────────────
# PID file: written by the running server itself, so it always names the real
# Python process (on Windows a venv's python.exe is a launcher that starts a
# second process). Process start time guards against PID reuse.
# ─────────────────────────────────────────────────────────────────────────────

def _pid_path(config) -> Path:
    return config.data_dir / "stocksage.pid"


def _read_pid(config) -> dict | None:
    try:
        return json.loads(_pid_path(config).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _live_process(info: dict | None):
    """The psutil.Process for a PID-file entry, if that exact process still runs."""
    if not info:
        return None
    import psutil
    try:
        p = psutil.Process(int(info["pid"]))
        if abs(p.create_time() - float(info["create_time"])) > 2 or not p.is_running():
            return None
        return p
    except (psutil.Error, KeyError, TypeError, ValueError):
        return None


def _write_pid(config, host: str, port: int) -> None:
    import psutil
    me = psutil.Process()
    info = {"pid": me.pid, "create_time": me.create_time(), "host": host, "port": port,
            "started_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    path = _pid_path(config)
    path.write_text(json.dumps(info), encoding="utf-8")

    def _cleanup() -> None:
        current = _read_pid(config)
        if current and current.get("pid") == me.pid:
            path.unlink(missing_ok=True)
    atexit.register(_cleanup)


def _url(host: str, port: int) -> str:
    return f"http://{'localhost' if host in ('127.0.0.1', '0.0.0.0', '::') else host}:{port}"


def _healthy(host: str, port: int) -> bool:
    probe = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    try:
        with urllib.request.urlopen(f"http://{probe}:{port}/api/health", timeout=3) as r:
            return r.status == 200
    except OSError:
        return False


def _port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if os.name != "nt":  # ignore a just-closed socket in TIME_WAIT, as uvicorn does
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0" if host in ("0.0.0.0", "::") else host, port))
            return True
        except OSError:
            return False


# ─────────────────────────────────────────────────────────────────────────────
# Commands
# ─────────────────────────────────────────────────────────────────────────────

def cmd_run(config, host: str, port: int) -> None:
    detached = os.environ.get(DETACHED_ENV) == "1"
    _setup_logging(config.data_dir, console=not detached)
    log = logging.getLogger("stocksage")

    running = _live_process(_read_pid(config))
    if running:
        sys.exit(f"Stock Sage is already running (PID {running.pid}). Stop it first: python -m stocksage stop")
    if not _port_free(host, port):
        sys.exit(f"Port {port} is already in use by another program. Try: --port {port + 80}")
    _write_pid(config, host, port)

    import uvicorn

    from stocksage.api import create_app
    log.info("Stock Sage on %s", _url(host, port))
    uvicorn.run(create_app(), host=host, port=port, log_config=None, access_log=False)


def cmd_start(config, host: str, port: int, no_scheduler: bool) -> int:
    running = _live_process(_read_pid(config))
    if running:
        info = _read_pid(config)
        print(f"Stock Sage is already running: {_url(info['host'], info['port'])}  (PID {running.pid})")
        return 0
    if not _port_free(host, port):
        print(f"Port {port} is already in use by another program. Try:  python -m stocksage start --port {port + 80}")
        return 1

    config.data_dir.mkdir(parents=True, exist_ok=True)
    out_path = config.data_dir / "stocksage.out"  # start-up crashes land here
    args = [sys.executable, "-m", "stocksage", "run", "--host", host, "--port", str(port)]
    if no_scheduler:
        args.append("--no-scheduler")
    env = {**os.environ, DETACHED_ENV: "1", "PYTHONIOENCODING": "utf-8"}
    root = Path(__file__).resolve().parent.parent
    with open(out_path, "ab") as out:
        kw = dict(cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=out, close_fds=True)
        if os.name == "nt":
            # Own hidden console, own process group: closing this terminal or
            # pressing Ctrl+C here doesn't touch it.
            flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            try:
                proc = subprocess.Popen(args, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **kw)
            except OSError:
                proc = subprocess.Popen(args, creationflags=flags, **kw)
        else:
            proc = subprocess.Popen(args, start_new_session=True, **kw)

    print("Starting Stock Sage", end="", flush=True)
    deadline = time.time() + 90
    while time.time() < deadline:
        if _healthy(host, port) and _live_process(_read_pid(config)):
            print()
            print(f"Stock Sage is running: {_url(host, port)}")
            print("  Monitor + Telegram alerts: " + ("OFF (website only)" if no_scheduler else "ON"))
            print("  Stop it with: .\\stop   (or: python -m stocksage stop)")
            return 0
        if proc.poll() is not None:
            break
        print(".", end="", flush=True)
        time.sleep(1)
    print()
    print("Stock Sage did not start. Last lines of the log:")
    _print_tail(out_path, 15)
    _print_tail(config.data_dir / "stocksage.log", 15)
    return 1


def cmd_stop(config) -> int:
    info = _read_pid(config)
    proc = _live_process(info)
    if not proc:
        _pid_path(config).unlink(missing_ok=True)
        print("Stock Sage is not running.")
        return 0
    import psutil
    print(f"Stopping Stock Sage (PID {proc.pid})", end="", flush=True)
    proc.terminate()
    try:
        proc.wait(timeout=15)
    except psutil.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)
    _pid_path(config).unlink(missing_ok=True)
    print(" - stopped.")
    return 0


def cmd_status(config) -> int:
    info = _read_pid(config)
    proc = _live_process(info)
    if not proc:
        print("Stock Sage is NOT running.  Start it with: .\\start   (or: python -m stocksage start)")
        return 1
    up = time.time() - proc.create_time()
    print(f"Stock Sage is running: {_url(info['host'], info['port'])}")
    print(f"  PID {proc.pid}, up {int(up // 3600)} h {int(up % 3600 // 60)} min")
    try:
        from stocksage import db, settings
        from stocksage.timeutil import ago
        interval = int(settings.get("monitor.interval_minutes"))
        last = db.one("SELECT started_at, finished_at, status FROM job_runs WHERE job = 'cycle' ORDER BY id DESC LIMIT 1")
        alerts = db.scalar("SELECT COUNT(*) FROM alerts WHERE status = 'sent' AND created_at >= ?", (ago(hours=24),))
        print(f"  Monitor round every {interval} min; last: "
              + (f"{_local(last['started_at'])} ({last['status']})" if last else "not yet"))
        print(f"  Telegram alerts sent in the last 24 h: {alerts}")
        print(f"  Database: {db.backend_name()}")
    except Exception as e:  # status must work even if the DB is busy
        print(f"  (details unavailable: {e})")
    return 0


def _local(iso_utc: str) -> str:
    from stocksage.timeutil import IST, parse_any
    dt = parse_any(iso_utc)
    return dt.astimezone(IST).strftime("%d %b %H:%M IST") if dt else iso_utc


def _print_tail(path: Path, n: int) -> None:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    for line in lines[-n:]:
        print("  " + line)


def main() -> None:
    parser = argparse.ArgumentParser(prog="stocksage", description="Stock Sage: Indian stock monitor")
    parser.add_argument("command", nargs="?", default="run",
                        choices=["run", "start", "stop", "restart", "status", "logs"])
    parser.add_argument("--host")
    parser.add_argument("--port", type=int)
    parser.add_argument("--no-scheduler", action="store_true")
    parser.add_argument("--job", help="run one background job and exit")
    parser.add_argument("-n", type=int, default=40, help="lines to show with 'logs'")
    args = parser.parse_args()
    if args.no_scheduler:
        os.environ["RUN_SCHEDULER"] = "false"

    from stocksage.config import config  # after env tweaks
    host, port = args.host or config.host, args.port or config.port

    if args.job:
        _setup_logging(config.data_dir)
        from stocksage import db, scheduler
        db.init_db()
        if args.job not in scheduler.JOBS:
            sys.exit(f"Unknown job. Choose from: {', '.join(scheduler.JOBS)}")
        print(json.dumps(scheduler.run_job(args.job), indent=2, default=str, ensure_ascii=False))
        return

    if args.command == "run":
        cmd_run(config, host, port)
    elif args.command == "start":
        sys.exit(cmd_start(config, host, port, args.no_scheduler))
    elif args.command == "stop":
        sys.exit(cmd_stop(config))
    elif args.command == "restart":
        cmd_stop(config)
        sys.exit(cmd_start(config, host, port, args.no_scheduler))
    elif args.command == "status":
        sys.exit(cmd_status(config))
    elif args.command == "logs":
        _print_tail(config.data_dir / "stocksage.log", args.n)


if __name__ == "__main__":
    main()
