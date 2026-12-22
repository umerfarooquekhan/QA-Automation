"""The worker keeps the queue healthy when things go wrong (no browser needed: the crawl is a stand-in).
- jobs of a dead worker are recovered by a running one (not only at the next restart), with their password
  deleted and their credits returned; jobs of a live worker and its own jobs are left alone
- a job that was declared lost, or that runs past the time limit, stops instead of working on for free
- shutting down asks test runs to stop too
- one failing clean-up step does not skip the others
- the queue is fair between workspaces and between explorations and test runs
- the password is stored before a job can be taken, and a job that could not be queued costs nothing
"""
from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from bson import ObjectId

from api.tests.conftest import VALID_RUN
from api.tests.test_worker import fake_generate, fake_llm
from api.worker import Worker, _now


def make(store, tmp_path, worker_id="w-live", crawl_fn=None, **kw):
    return Worker(store=store, crawl_fn=crawl_fn or (lambda cfg, **k: SimpleNamespace(stopped_reason="finished")),
                  generate_fn=fake_generate, llm_factory=fake_llm, headless=True, data_dir=tmp_path,
                  worker_id=worker_id, **kw)


def _execution(store, run_id, status="running", worker_id="w-dead", ws="default", **extra):
    return store.db["executions"].insert_one({"run_id": run_id, "case_uids": [], "status": status, "counts": {},
                                              "worker_id": worker_id, "workspace_id": ws, "created_at": _now(),
                                              **extra}).inserted_id


def test_a_running_worker_recovers_the_jobs_of_a_dead_one(store, new_run, tmp_path):
    run = new_run()                                           # has a password (VALID_RUN)
    dead = make(store, tmp_path, "w-dead")
    assert str(dead.claim()["_id"]) == run["id"]              # the dead worker took it ... and never came back
    eid = _execution(store, run["id"])
    store.secrets.insert_one({"run_id": str(eid), "password": "x"})
    login_file = dead._login_file("run", run["id"])
    login_file.write_text("{}")
    store.workers.delete_many({})                             # no heartbeat of w-dead

    live = make(store, tmp_path, "w-live")
    live.heartbeat()
    assert live.recover_orphans() == 2
    got = store.runs.find_one({"_id": ObjectId(run["id"])})
    assert (got["status"], got["stopped_reason"]) == ("stopped", "worker_lost") and got["finished_at"]
    ex = store.db["executions"].find_one({"_id": eid})
    assert (ex["status"], ex["stopped_reason"]) == ("stopped", "worker_lost")
    assert store.secrets.count_documents({}) == 0             # both passwords are gone
    assert not login_file.exists()                            # and the saved login of the dead job
    assert live.recover_orphans() == 0                        # nothing is recovered twice


def test_jobs_of_a_live_worker_and_own_jobs_are_left_alone(store, new_run, tmp_path):
    a, b = new_run(), new_run(url="http://127.0.0.1:8801/")
    other = make(store, tmp_path, "w-other")
    other.heartbeat()                                         # alive
    assert other.claim() is not None
    me = make(store, tmp_path, "w-me")
    mine = me.claim()
    me._active.add(str(mine["_id"]))                          # this process is running it right now
    assert me.recover_orphans() == 0
    assert {store.runs.find_one({"_id": ObjectId(r["id"])})["status"] for r in (a, b)} == {"running"}
    store.workers.update_one({"_id": "w-other"}, {"$set": {"last_seen": _now() - timedelta(minutes=5)}})
    assert me.recover_orphans() == 1                          # its heartbeat went silent: now it is recovered


def test_a_job_declared_lost_stops_and_keeps_that_verdict(store, new_run, tmp_path):
    run = new_run()
    seen = {}

    def crawl_fn(cfg, *, should_stop, **kw):
        seen["before"] = should_stop()
        store.runs.update_one({"_id": ObjectId(run["id"])}, {"$set": {"status": "stopped", "stopped_reason": "worker_lost"}})
        seen["after"] = should_stop()                         # another worker took it away: stop working
        return SimpleNamespace(stopped_reason="finished")

    w = make(store, tmp_path, crawl_fn=crawl_fn)
    assert w.execute(w.claim()) == "worker_lost"
    assert seen == {"before": False, "after": True}
    got = store.runs.find_one({"_id": ObjectId(run["id"])})
    assert (got["status"], got["stopped_reason"]) == ("stopped", "worker_lost")      # not overwritten by "finished"
    assert store.secrets.count_documents({"run_id": run["id"]}) == 0


def test_a_job_stops_at_the_time_limit(store, new_run, tmp_path):
    run = new_run()
    seen = {}

    def crawl_fn(cfg, *, should_stop, **kw):
        seen["stop"] = should_stop()
        return SimpleNamespace(stopped_reason="finished")

    w = make(store, tmp_path, crawl_fn=crawl_fn)
    w.job_time_limit_s = -1                                   # already over
    assert w.execute(w.claim()) == "time_limit" and seen["stop"] is True
    got = store.runs.find_one({"_id": ObjectId(run["id"])})
    assert (got["status"], got["stopped_reason"]) == ("stopped", "time_limit")
    log = " ".join(str(e["data"]) for e in store.events.find({"run_id": run["id"], "type": "log"}))
    assert "time limit" in log


def test_shutdown_asks_test_runs_to_stop_too(store, new_run, tmp_path):
    run = new_run()
    w = make(store, tmp_path)
    claimed = w.claim()
    eid = _execution(store, run["id"], worker_id=w.worker_id)
    w._active.update({str(claimed["_id"]), str(eid)})
    w.shutdown()
    assert store.runs.find_one({"_id": claimed["_id"]})["control"]["stop"] is True
    ex = store.db["executions"].find_one({"_id": eid})
    assert ex["control"]["stop"] is True and ex["status"] == "stopping"


def test_one_failing_cleanup_step_does_not_skip_the_others(store, new_run, tmp_path, monkeypatch):
    run = new_run()
    w = make(store, tmp_path)
    claimed = w.claim()
    login_file = w._login_file("run", run["id"])
    login_file.write_text("{}")
    real = store.secrets.delete_many
    calls = []

    def flaky(*a, **k):
        calls.append(1)
        raise RuntimeError("database hiccup")

    monkeypatch.setattr(store.secrets, "delete_many", flaky)
    assert w.execute(claimed) == "finished"
    monkeypatch.setattr(store.secrets, "delete_many", real)
    got = store.runs.find_one({"_id": ObjectId(run["id"])})
    assert calls and got["status"] == "completed"             # the failing step ran, the run is still marked done
    assert not login_file.exists()                            # and the steps after it ran too
    types = [e["type"] for e in store.events.find({"run_id": run["id"]})]
    assert types[-1] == "done"


def _queued_run(store, ws, minutes_ago):
    return store.runs.insert_one({"start_url": "http://127.0.0.1:1/", "status": "queued", "origin": "api",
                                  "workspace_id": ws, "created_at": _now() - timedelta(minutes=minutes_ago)}).inserted_id


def test_queue_is_fair_between_workspaces(store, tmp_path):
    a1, a2, a3 = (_queued_run(store, "ws_a", m) for m in (30, 29, 28))        # one user queued three, long ago
    b1 = _queued_run(store, "ws_b", 5)                                        # another user, just now
    w = make(store, tmp_path)
    w.jobs_per_workspace = 1
    order = []
    for _ in range(2):
        kind, doc = w.claim_next()
        order.append(doc["_id"])
    assert order == [a1, b1]                    # ws_a has its share running: ws_b goes next, not ws_a's second job
    assert w.claim_next() is None               # both workspaces are busy now
    store.runs.update_one({"_id": a1}, {"$set": {"status": "completed"}})
    assert w.claim_next()[1]["_id"] == a2       # a slot of ws_a is free again
    assert store.runs.find_one({"_id": a3})["status"] == "queued"


def test_test_runs_do_not_wait_behind_newer_explorations(store, tmp_path):
    eid = _execution(store, "r1", status="queued", worker_id=None, ws="ws_a",
                     created_at=_now() - timedelta(minutes=10))
    store.db["executions"].update_one({"_id": eid}, {"$set": {"created_at": _now() - timedelta(minutes=10)}})
    run_id = _queued_run(store, "ws_b", 1)
    w = make(store, tmp_path)
    first, second = w.claim_next(), w.claim_next()
    assert (first[0], first[1]["_id"]) == ("execution", eid)                 # it waited longest
    assert (second[0], second[1]["_id"]) == ("run", run_id)


def test_single_workspace_install_uses_every_slot(store, tmp_path, monkeypatch):
    for m in (3, 2, 1):
        _queued_run(store, "default", m)
    assert make(store, tmp_path).jobs_per_workspace == 2       # accounts on (the default): a share per workspace
    monkeypatch.setenv("AUTH_REQUIRED", "0")                    # one local workspace: nobody to be fair to
    w = make(store, tmp_path)
    assert w.jobs_per_workspace == w.max_jobs == 3
    assert all(w.claim_next() is not None for _ in range(3))


def test_password_is_stored_before_the_job_can_be_taken(client, store, monkeypatch):
    order = []
    real_secret, real_run = store.secrets.insert_one, store.runs.insert_one
    monkeypatch.setattr(store.secrets, "insert_one", lambda d, *a, **k: (order.append("secret"), real_secret(d, *a, **k))[1])
    monkeypatch.setattr(store.runs, "insert_one", lambda d, *a, **k: (order.append("run"), real_run(d, *a, **k))[1])
    r = client.post("/api/runs", json=VALID_RUN)
    assert r.status_code == 201 and order == ["secret", "run"]
    assert store.secrets.find_one({})["run_id"] == r.json()["id"]


def test_a_run_that_could_not_be_queued_keeps_no_password(client, store, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("database down")

    monkeypatch.setattr(store.runs, "insert_one", boom)
    with pytest.raises(RuntimeError):
        client.post("/api/runs", json=VALID_RUN)
    assert store.secrets.count_documents({}) == 0


def test_a_run_that_could_not_be_queued_costs_no_credits(store, monkeypatch):
    from fastapi.testclient import TestClient

    from api.main import create_app
    from api.tests.test_accounts import PW, _settings
    with TestClient(create_app(store=store, settings=_settings())) as c:
        assert c.post("/api/auth/signup", json={"email": "a@example.com", "password": PW, "name": "A"}).status_code == 201

        def boom(*a, **k):
            raise RuntimeError("database down")

        monkeypatch.setattr(store.runs, "insert_one", boom)
        with pytest.raises(RuntimeError):
            c.post("/api/runs", json=VALID_RUN)
        monkeypatch.undo()
        assert c.get("/api/auth/me").json()["credits"] == 100
        assert store.secrets.count_documents({}) == 0


# ---------------------------------------------------------------- nobody at the screen, and the size of the queue
def test_gate_stops_asking_when_nobody_answers(store, new_run, tmp_path):
    """Two human steps in a row ran into the timeout: the third (and every later one) is not waited for."""
    import time as _time

    from api.tests.test_control import FakePage, _blocker, _gate
    run_id = new_run()["id"]
    g, _ = _gate(store, run_id, tmp_path, timeout_s=0.05)
    assert g.wait(FakePage(), _blocker(), _blocker) is False and g.last_result == "timeout"
    assert g.wait(FakePage(), _blocker(), _blocker) is False and g.last_result == "timeout"
    asked = store.events.count_documents({"run_id": run_id, "type": "human_needed"})
    assert asked == 2

    g.timeout_s = 30                                   # a third wait would take 30 s ...
    t0 = _time.monotonic()
    for _ in range(5):
        assert g.wait(FakePage(), _blocker(), _blocker) is False and g.last_result == "nobody_there"
    assert _time.monotonic() - t0 < 2                  # ... but it is not waited for at all
    assert store.events.count_documents({"run_id": run_id, "type": "human_needed"}) == asked     # and nobody is asked
    logs = " ".join(str(e["data"]) for e in store.events.find({"run_id": run_id, "type": "log"}))
    assert "Nobody answered the last 2 human steps" in logs
    assert store.runs.find_one({"_id": ObjectId(run_id)})["status"] == "running"                 # never left "waiting"


def test_an_answered_step_resets_the_count(store, new_run, tmp_path):
    from api.tests.test_control import FakePage, _blocker, _gate
    run_id = new_run()["id"]
    g, _ = _gate(store, run_id, tmp_path, timeout_s=0.05)
    assert g.wait(FakePage(), _blocker(), _blocker) is False            # nobody (1)
    assert g.wait(FakePage(), _blocker(), lambda: None) is True         # somebody solved this one
    assert g.unanswered == 0
    assert g.wait(FakePage(), _blocker(), _blocker) is False and g.last_result == "timeout"     # asked again


def test_a_workspace_can_not_fill_the_queue(store):
    from fastapi.testclient import TestClient

    from api.main import create_app
    from api.tests.test_accounts import PW, _settings
    app = create_app(store=store, settings=_settings(max_waiting_jobs=2, free_credits=500))
    with TestClient(app) as ann, TestClient(app) as bob:
        for c, email in ((ann, "ann@example.com"), (bob, "bob@example.com")):
            assert c.post("/api/auth/signup", json={"email": email, "password": PW, "name": "T"}).status_code == 201
        codes = [ann.post("/api/runs", json=VALID_RUN).status_code for _ in range(3)]
        assert codes == [201, 201, 429]
        assert ann.get("/api/auth/me").json()["credits"] == 500 - 2 * 30            # the refused one reserved nothing
        assert bob.post("/api/runs", json=VALID_RUN).status_code == 201             # another workspace is not affected
        first = ann.get("/api/runs").json()[-1]["id"]
        assert ann.post(f"/api/runs/{first}/stop").status_code in (200, 202)         # one stopped: room again
        assert ann.post("/api/runs", json=VALID_RUN).status_code == 201
