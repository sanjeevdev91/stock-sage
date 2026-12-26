"""Deploy the latest commit to Render and wait until it is live (used by .github/workflows/tests.yml).

Needs RENDER_API_KEY and RENDER_SERVICE_ID in the environment; HEALTH_URL is optional.
Rebuilds without cache, so the newest versions allowed by requirements.txt are installed
(yfinance in particular needs updating whenever Yahoo changes its site).
Prints only deploy statuses. Exits 1 if the build or start-up fails: Render then keeps the
previous version running, and GitHub emails the repository owner about the failed run.
Standard library only.
"""
import json
import os
import sys
import time
import urllib.request

API = "https://api.render.com/v1"
KEY = os.environ["RENDER_API_KEY"].strip()
SERVICE = os.environ["RENDER_SERVICE_ID"].strip()
HEALTH = os.environ.get("HEALTH_URL", "").strip()
DONE_OK = {"live"}
DONE_BAD = {"build_failed", "update_failed", "canceled", "pre_deploy_failed"}


def call(method: str, path: str, body: dict | None = None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"Authorization": f"Bearer {KEY}", "Accept": "application/json",
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"null")


def main() -> int:
    dep = call("POST", f"/services/{SERVICE}/deploys", {"clearCache": "clear"})
    dep_id = dep["id"]
    print("deploy started:", dep_id, "commit", (dep.get("commit") or {}).get("id", "")[:7], flush=True)
    status, deadline = None, time.time() + 25 * 60
    while time.time() < deadline:
        time.sleep(20)
        try:
            new = call("GET", f"/services/{SERVICE}/deploys/{dep_id}").get("status")
        except OSError as e:  # a network blip while waiting is not a failed deploy
            print("waiting (status check failed:", type(e).__name__, ")", flush=True)
            continue
        if new != status:
            status = new
            print(time.strftime("%H:%M:%S"), status, flush=True)
        if status in DONE_OK:
            break
        if status == "deactivated":
            print("a newer deploy replaced this one")
            return 0
        if status in DONE_BAD:
            print("deploy failed: Render keeps the previous version running. See Render dashboard → Logs.")
            return 1
    else:
        print("deploy did not finish in 25 minutes")
        return 1
    if HEALTH:
        for _ in range(6):
            try:
                with urllib.request.urlopen(HEALTH, timeout=60) as r:
                    print("health:", r.status, json.loads(r.read()).get("version"))
                    return 0
            except OSError as e:
                print("health check retry:", type(e).__name__, flush=True)
                time.sleep(20)
        print("the new version is live but /api/health did not answer")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
