"""Old files are removed, results are kept (api/services/retention.py)."""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone

from bson import ObjectId

from api.services.retention import cleanup

NOW = datetime.now(timezone.utc)


def _execution(store, data, days_ago, status="completed"):
    eid = store.db["executions"].insert_one({"run_id": "r", "case_uids": ["c1"], "status": status, "counts": {"passed": 1},
                                             "workspace_id": "default", "created_at": NOW - timedelta(days=days_ago),
                                             "finished_at": NOW - timedelta(days=days_ago) if status in ("completed", "stopped") else None}).inserted_id
    folder = data / "executions" / str(eid) / "TC_1"
    folder.mkdir(parents=True)
    for name in ("final.jpg", "step_01.jpg", "trace.zip", "video.webm"):
        (folder / name).write_bytes(b"x" * 10)
    store.db["execution_results"].insert_one({
        "execution_id": str(eid), "case_uid": "c1", "case_id": "TC_1", "title": "t", "expected": "e", "status": "passed",
        "mode": "ai", "reason": "Proven by: text 'x' is visible", "started_at": NOW,
        "steps": [{"step": {"action": "click", "element": "button 'Go'"}, "ok": True, "screenshot": str(folder / "step_01.jpg")}],
        "assertions": [], "evidence": {"trace": str(folder / "trace.zip"), "video": str(folder / "video.webm"),
                                       "final_screenshot": str(folder / "final.jpg")}})
    return str(eid)


def _aged(path, days):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    old = time.time() - days * 86400
    os.utime(path, (old, old))
    return path


def test_old_evidence_is_deleted_and_the_result_stays(client, store, tmp_path):
    old, fresh, running = _execution(store, tmp_path, 45), _execution(store, tmp_path, 3), _execution(store, tmp_path, 45, "running")
    out = cleanup(store.db, tmp_path, days=30, now=NOW)
    assert out["executions"] == 1
    assert not (tmp_path / "executions" / old).exists()
    assert (tmp_path / "executions" / fresh / "TC_1" / "video.webm").exists()      # not old enough
    assert (tmp_path / "executions" / running / "TC_1" / "video.webm").exists()    # never an active one

    r = store.db["execution_results"].find_one({"execution_id": old})
    assert r["status"] == "passed" and r["reason"].startswith("Proven by")         # the result is kept
    assert r["evidence"] == {"trace": None, "video": None, "final_screenshot": None} and r["steps"][0]["screenshot"] is None
    assert store.db["executions"].find_one({"_id": ObjectId(old)})["files_deleted_at"]

    api = client.get(f"/api/executions/{old}/results").json()[0]
    assert api["evidence_deleted"] is True and api["video"] is None and api["steps"][0]["screenshot"] is None
    rep = client.get(f"/api/executions/{old}/report").json()
    assert rep["evidence_deleted"] is True and rep["tests"][0]["evidence_deleted"] is True and rep["counts"]["passed"] == 1
    assert client.get(f"/api/executions/{fresh}/results").json()[0]["evidence_deleted"] is False

    assert cleanup(store.db, tmp_path, days=30, now=NOW)["executions"] == 0         # once


def test_run_files_and_temporary_files(store, new_run, tmp_path):
    run = new_run()
    rid = ObjectId(run["id"])
    store.runs.update_one({"_id": rid}, {"$set": {"status": "completed", "finished_at": NOW - timedelta(days=60),
                                                  "screenshot": str(tmp_path / "runs" / run["id"] / "human_step.png")}})
    _aged(tmp_path / "runs" / run["id"] / "human_step.png", 60)
    old_live, new_live = _aged(tmp_path / "live" / "run-old.jpg", 3), _aged(tmp_path / "live" / "run-new.jpg", 0)
    old_log, new_log = _aged(tmp_path / "logs" / "llm_failures" / "a.txt", 10), _aged(tmp_path / "logs" / "llm_failures" / "b.txt", 2)
    active = store.runs.insert_one({"start_url": "http://x/", "status": "running", "origin": "api", "workspace_id": "default"}).inserted_id
    stray = _aged(tmp_path / "sessions" / "jobs" / f"run-{ObjectId()}.json", 3)             # its job is long gone
    kept = _aged(tmp_path / "sessions" / "jobs" / f"run-{active}.json", 3)                   # still running
    mine = _aged(tmp_path / "sessions" / "jobs" / "exec-abc.json", 3)                        # this worker runs it now
    young = _aged(tmp_path / "sessions" / "jobs" / f"exec-{ObjectId()}.json", 0)

    out = cleanup(store.db, tmp_path, days=30, keep_job_ids={"abc"}, now=NOW)
    assert out == {"executions": 0, "runs": 1, "live": 1, "logins": 1, "ai_logs": 1}
    assert not (tmp_path / "runs" / run["id"]).exists() and "screenshot" not in store.runs.find_one({"_id": rid})
    assert store.cases.count_documents({}) == store.cases.count_documents({})                # the plan is untouched
    assert not old_live.exists() and new_live.exists()
    assert not old_log.exists() and new_log.exists()
    assert not stray.exists() and kept.exists() and mine.exists() and young.exists()


def test_zero_days_keeps_evidence_for_ever(store, tmp_path):
    old = _execution(store, tmp_path, 400)
    _aged(tmp_path / "live" / "x.jpg", 3)
    out = cleanup(store.db, tmp_path, days=0, now=NOW)
    assert out["executions"] == 0 and out["live"] == 1
    assert (tmp_path / "executions" / old / "TC_1" / "trace.zip").exists()


def test_only_folders_inside_the_data_folder_are_deleted(store, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("x")
    from api.services.retention import _rmtree
    assert _rmtree(outside, tmp_path / "data" / "executions") is False and (outside / "keep.txt").exists()
    assert _rmtree(tmp_path / "data" / "executions" / ".." / ".." / "outside", tmp_path / "data" / "executions") is False


def test_worker_runs_the_cleanup(store, tmp_path):
    from api.tests.test_worker_resilience import make
    old = _execution(store, tmp_path, 45)
    w = make(store, tmp_path)
    w._housekeeping()
    assert not (tmp_path / "executions" / old).exists()
    assert w._last_cleanup > 0
