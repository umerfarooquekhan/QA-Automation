"""Helper made by Claude: creates one small run against the demo site and records the live SSE stream."""
import json, time, urllib.request
from pathlib import Path

LOG = Path(__file__).resolve().parent / "data" / "claude_logs" / "try_run.log"
API = "http://127.0.0.1:8001"


def log(msg):
    with LOG.open("a", encoding="utf-8") as f:
        f.write(msg + "\n")


LOG.write_text("", encoding="utf-8")
log("health: " + urllib.request.urlopen(API + "/api/health").read().decode())
body = {"url": "http://127.0.0.1:8800/", "environment": "staging", "staging_confirmed": True,
        "username": "demo", "password": "demo123",
        "limits": {"max_pages": 5, "max_depth": 2, "max_public": 2},
        "options": {"use_vision": False, "explore_public_pages": True, "click_discovery": True}}
req = urllib.request.Request(API + "/api/runs", data=json.dumps(body).encode(), method="POST",
                             headers={"Content-Type": "application/json"})
run = json.loads(urllib.request.urlopen(req).read())
log(f"created run {run['id']} status={run['status']} has_password={run['has_password']}")
t0 = time.time()
with urllib.request.urlopen(f"{API}/api/runs/{run['id']}/events", timeout=900) as r:
    event = ""
    for raw in r:
        line = raw.decode("utf-8").rstrip("\n")
        if line.startswith("event: "):
            event = line[7:]
        elif line.startswith("data: "):
            log(f"[{time.time() - t0:6.1f}s] {event:<15} {line[6:][:300]}")
            if event == "done":
                break
final = json.loads(urllib.request.urlopen(f"{API}/api/runs/{run['id']}").read())
log("FINAL " + json.dumps({k: final[k] for k in ("status", "stopped_reason", "counters")}))
cases = json.loads(urllib.request.urlopen(f"{API}/api/runs/{run['id']}/cases?limit=3").read())
log("tab_counts " + json.dumps(cases["tab_counts"]))
csv = urllib.request.urlopen(f"{API}/api/runs/{run['id']}/export.csv").read().decode("utf-8-sig")
log("csv header " + csv.splitlines()[0])
log("DONE")
