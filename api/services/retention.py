"""api/services/retention.py - old files do not stay on the disk for ever.

Every test leaves a video, a trace and screenshots; every run a screenshot and its exports. Nothing ever removed
them, so the disk of the worker filled up and old logins and page content stayed around indefinitely.

cleanup() is called by the worker once an hour:
  evidence of test runs      data/executions/<id>/   deleted EVIDENCE_RETENTION_DAYS after the test run ended
  files of explorations      data/runs/<id>/         same age (the test plan itself stays in the database)
  live view pictures         data/live/*.jpg         older than a day
  saved logins of jobs       data/sessions/jobs/     older than a day and not of a job that is still active
  raw AI replies kept after an error  data/logs/llm_failures/   older than a week (they contain page content)

The results (passed / failed, the reason, the checks) are kept: only the files go, and the result says so.
EVIDENCE_RETENTION_DAYS=0 keeps evidence for ever (the temporary files are still cleaned).
"""
from __future__ import annotations

import os
import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from bson import ObjectId
from pymongo.database import Database

FINISHED = ["completed", "stopped"]
ACTIVE = ["queued", "running", "waiting_human", "stopping"]
DAY = 24 * 3600


def retention_days() -> int:
    try:
        return max(0, int(os.getenv("EVIDENCE_RETENTION_DAYS", "30")))
    except ValueError:
        return 30


def _rmtree(folder: Path, root: Path) -> bool:
    """Delete a folder, only if it really is inside root (ids come from the database, never trust a path)."""
    try:
        folder, root = folder.resolve(), root.resolve()
        if root not in folder.parents or not folder.is_dir():
            return False
        shutil.rmtree(folder, ignore_errors=True)
        return not folder.exists()
    except OSError:
        return False


def _old_files(folder: Path, older_than_s: float) -> Iterable[Path]:
    if not folder.is_dir():
        return []
    limit = time.time() - older_than_s
    out = []
    for f in folder.iterdir():
        try:
            if f.is_file() and f.stat().st_mtime < limit:
                out.append(f)
        except OSError:
            pass
    return out


def _unlink(f: Path) -> bool:
    try:
        f.unlink()
        return True
    except OSError:
        return False


def cleanup(db: Database, data_dir: Path, *, days: int | None = None, keep_job_ids: Iterable[str] = (),
            now: datetime | None = None) -> dict[str, int]:
    """Returns how many of each were removed. Never raises for a single file or job."""
    data_dir = Path(data_dir)
    days = retention_days() if days is None else days
    now = now or datetime.now(timezone.utc)
    keep = set(keep_job_ids)
    out = {"executions": 0, "runs": 0, "live": 0, "logins": 0, "ai_logs": 0}

    if days > 0:
        cutoff = now - timedelta(days=days)
        old: dict[str, Any] = {"status": {"$in": FINISHED}, "finished_at": {"$lt": cutoff}, "files_deleted_at": {"$exists": False}}
        for ex in db["executions"].find(old, {"_id": 1}):
            eid = str(ex["_id"])
            if eid in keep:
                continue
            _rmtree(data_dir / "executions" / eid, data_dir / "executions")
            for r in db["execution_results"].find({"execution_id": eid}, {"steps": 1}):
                steps = [{**s, "screenshot": None} for s in r.get("steps") or []]
                db["execution_results"].update_one({"_id": r["_id"]}, {"$set": {
                    "steps": steps, "evidence": {"trace": None, "video": None, "final_screenshot": None},
                    "evidence_deleted": True}})
            db["executions"].update_one({"_id": ex["_id"]}, {"$set": {"files_deleted_at": now}})
            out["executions"] += 1
        for run in db["explore_runs"].find(old, {"_id": 1}):
            rid = str(run["_id"])
            if rid in keep:
                continue
            _rmtree(data_dir / "runs" / rid, data_dir / "runs")
            db["explore_runs"].update_one({"_id": run["_id"]}, {"$set": {"files_deleted_at": now}, "$unset": {"screenshot": ""}})
            out["runs"] += 1

    out["live"] = sum(_unlink(f) for f in _old_files(data_dir / "live", DAY))
    out["ai_logs"] = sum(_unlink(f) for f in _old_files(data_dir / "logs" / "llm_failures", 7 * DAY))
    for f in _old_files(data_dir / "sessions" / "jobs", DAY):
        kind, _, job_id = f.stem.partition("-")              # "run-<id>.json" / "exec-<id>.json"
        if job_id in keep or _is_active(db, kind, job_id):
            continue
        out["logins"] += _unlink(f)
    return out


def _is_active(db: Database, kind: str, job_id: str) -> bool:
    try:
        coll = db["executions"] if kind == "exec" else db["explore_runs"]
        return coll.count_documents({"_id": ObjectId(job_id), "status": {"$in": ACTIVE}}) > 0
    except Exception:      # noqa: BLE001 - not an id of ours: an old stray file
        return False
