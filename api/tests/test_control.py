"""Stop / human-continue / human-skip endpoints, the API human gate, SSE and orphan recovery (no browser)."""
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from bson import ObjectId

from api.services.events import EventLog
from api.services.gate import ApiHumanGate
from api.worker import Worker, never_touch_context
from core.blockers import Blocker


def sse_events(client, run_id, headers=None):
    out = []
    with client.stream("GET", f"/api/runs/{run_id}/events", headers=headers or {}) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        ev = {}
        for line in r.iter_lines():
            if line.startswith("event: "):
                ev["type"] = line[7:]
            elif line.startswith("id: "):
                ev["id"] = int(line[4:])
            elif line.startswith("data: "):
                ev["data"] = json.loads(line[6:])
            elif line == "" and "type" in ev:
                out.append(ev)
                ev = {}
    return out


def test_stop_queued_run_cancels_it(client, store, new_run):
    run = new_run()
    r = client.post(f"/api/runs/{run['id']}/stop")
    assert r.status_code == 202
    assert r.json()["status"] == "stopped" and r.json()["stopped_reason"] == "stopped_by_user"
    assert store.secrets.count_documents({}) == 0                 # password gone
    evs = sse_events(client, run["id"])                            # stream ends by itself
    assert [e["type"] for e in evs] == ["status", "done"]
    assert client.post(f"/api/runs/{run['id']}/stop").status_code == 409


def test_stop_active_run_sets_flag(client, store, new_run):
    run = new_run()
    store.runs.update_one({"_id": ObjectId(run["id"])}, {"$set": {"status": "running"}})
    body = client.post(f"/api/runs/{run['id']}/stop").json()
    assert body["status"] == "stopping" and body["stop_requested"] is True


def test_human_buttons_only_when_waiting(client, store, new_run):
    run = new_run()
    assert client.post(f"/api/runs/{run['id']}/human-continue").status_code == 409
    assert client.post(f"/api/runs/{run['id']}/human-skip").status_code == 409
    store.runs.update_one({"_id": ObjectId(run["id"])}, {"$set": {
        "status": "waiting_human", "human": {"kind": "otp", "url": "u", "message": "m"}}})
    assert client.post(f"/api/runs/{run['id']}/human-skip").status_code == 202
    assert store.runs.find_one({})["control"]["human_action"] == "skip"
    assert client.post("/api/runs/0123456789abcdef01234567/human-skip").status_code == 404


class FakePage:
    def __init__(self):
        self.waits = 0

    def wait_for_timeout(self, ms):
        self.waits += 1
        time.sleep(ms / 1000)

    def screenshot(self, path):
        Path(path).write_bytes(b"\x89PNG fake")


def _gate(store, run_id, tmp_path, **kw):
    ev = EventLog(store.events, run_id, "default")
    g = ApiHumanGate(store.runs, run_id, ev, screenshot_path=tmp_path / "shot.png", poll_s=0.01, **kw)
    return g, ev


def _blocker():
    return Blocker(kind="otp", detail="code input field", url="http://site/otp.html")


def test_gate_outcomes(store, new_run, tmp_path):
    run_id = new_run()["id"]
    oid = ObjectId(run_id)

    def set_control(**c):
        return lambda b, p: store.runs.update_one({"_id": oid}, {"$set": {f"control.{k}": v for k, v in c.items()}})

    cases = [
        ({"on_wait": set_control(human_action="continue")}, lambda: _blocker(), True, "continued"),
        ({"on_wait": set_control(human_action="skip")}, lambda: _blocker(), False, "skipped"),
        ({}, lambda: None, True, "done"),                                   # the page moved on by itself
        ({"timeout_s": 0.05}, lambda: _blocker(), False, "timeout"),
    ]
    for kw, check, ok, result in cases:
        g, ev = _gate(store, run_id, tmp_path, **{k: v for k, v in kw.items() if k == "timeout_s"})
        g.on_wait = kw.get("on_wait")
        assert g.wait(FakePage(), _blocker(), check) is ok
        doc = store.runs.find_one({"_id": oid})
        assert doc["status"] == "running" and "human" not in doc and "human_action" not in doc.get("control", {})
        last = list(store.events.find({"run_id": run_id}).sort("seq", -1).limit(2))
        assert last[0]["type"] == "human_resolved" and last[0]["data"]["result"] == result
        assert last[1]["type"] == "human_needed" and last[1]["data"]["kind"] == "otp" and last[1]["data"]["has_screenshot"]

    assert store.runs.find_one({"_id": oid})["human_handoffs"] == 4
    assert store.runs.find_one({"_id": oid})["screenshot"].endswith("shot.png")

    g, _ = _gate(store, run_id, tmp_path)
    g.on_wait = set_control(stop=True)
    assert g.wait(FakePage(), _blocker(), _blocker) is False
    assert store.runs.find_one({"_id": oid})["status"] == "stopping"


def test_waiting_state_visible_through_api(client, store, new_run, tmp_path):
    run_id = new_run()["id"]
    seen = {}

    def ui(b, p):  # what the browser UI would see while the agent waits, then the click
        seen["run"] = client.get(f"/api/runs/{run_id}").json()
        seen["shot"] = client.get(f"/api/runs/{run_id}/screenshot")
        seen["continue"] = client.post(f"/api/runs/{run_id}/human-continue").status_code

    g, _ = _gate(store, run_id, tmp_path)
    g.on_wait = ui
    assert g.wait(FakePage(), _blocker(), _blocker) is True
    assert seen["run"]["status"] == "waiting_human" and seen["run"]["human"]["kind"] == "otp"
    assert seen["run"]["human"]["timeout_s"] == 600 and seen["run"]["has_screenshot"] is True
    assert seen["shot"].status_code == 200 and seen["shot"].content.startswith(b"\x89PNG")
    assert seen["continue"] == 202


def test_sse_resume_and_live_delivery(client, store, new_run):
    run_id = new_run()["id"]
    ev = EventLog(store.events, run_id, "default")
    for i in range(3):
        ev.emit("log", message=f"line {i}")

    def later():
        time.sleep(0.6)
        ev.emit("page", status="generated", url="u", n_cases=2)
        ev.emit("done", status="completed", stopped_reason="finished")

    threading.Thread(target=later).start()
    evs = sse_events(client, run_id, headers={"Last-Event-ID": "2"})
    assert [(e["id"], e["type"]) for e in evs] == [(3, "log"), (4, "page"), (5, "done")]
    assert evs[0]["data"]["message"] == "line 2" and evs[1]["data"]["n_cases"] == 2
    assert [e["id"] for e in sse_events(client, run_id)] == [1, 2, 3, 4, 5]


def test_sse_for_cli_run_ends_at_once(client, store):
    run_id = store.create_run("http://cli.example/", {})
    store.update_run(run_id, status="completed", stopped_reason="finished")
    evs = sse_events(client, run_id)
    assert len(evs) == 1 and evs[0]["type"] == "done" and evs[0]["data"]["stopped_reason"] == "finished"
    assert client.get(f"/api/runs/{run_id}/screenshot").status_code == 404


def test_worker_claims_oldest_and_recovers_orphans(store, new_run):
    a, b, c = new_run(), new_run(), new_run()
    store.runs.update_one({"_id": ObjectId(c["id"])}, {"$set": {"status": "running", "worker_id": "ghost"}})
    store.workers.insert_one({"_id": "alive", "last_seen": datetime.now(timezone.utc)})
    store.runs.update_one({"_id": ObjectId(b["id"])}, {"$set": {"status": "running", "worker_id": "alive"}})
    store.workers.insert_one({"_id": "ghost", "last_seen": datetime.now(timezone.utc) - timedelta(minutes=5)})

    w = Worker(store=store, worker_id="me")
    assert w.recover_orphans() == 1
    orphan = store.runs.find_one({"_id": ObjectId(c["id"])})
    assert (orphan["status"], orphan["stopped_reason"]) == ("stopped", "worker_lost")
    assert store.secrets.count_documents({"run_id": c["id"]}) == 0
    assert store.events.find_one({"run_id": c["id"], "type": "done"})
    assert store.runs.find_one({"_id": ObjectId(b["id"])})["status"] == "running"      # alive worker keeps it

    claimed = w.claim()
    assert str(claimed["_id"]) == a["id"] and claimed["status"] == "running" and claimed["worker_id"] == "me"
    assert w.claim() is None
    w.heartbeat()
    assert store.worker_online()


def test_never_touch_words_become_a_prompt_rule():
    assert never_touch_context("App.", ["Delete", "Log out"]) == "App."                 # already enforced by safety.py
    out = never_touch_context("App.", ["Delete", "Archive", "Export all"])
    assert out.startswith("App.\n\n") and "'Archive', 'Export all'" in out and "Delete" not in out
