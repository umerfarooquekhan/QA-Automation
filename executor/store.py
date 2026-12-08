"""executor/store.py - MongoDB collections of the executor (new; Phase 1 collections are only read).

case_recordings     one per test case: the replayable steps + proven checks
executions          one per "run these test cases" request
execution_results   one per test case per execution, with evidence paths
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from bson import ObjectId
from pymongo import ASCENDING, DESCENDING
from pymongo.database import Database

from executor.models import CaseResult, Recording


def _now() -> datetime:
    return datetime.now(timezone.utc)


class ExecStore:
    def __init__(self, db: Database, workspace_id: str = "default") -> None:
        self.db = db
        self.workspace_id = workspace_id
        self.recordings = db["case_recordings"]
        self.executions = db["executions"]
        self.results = db["execution_results"]

    def ensure_indexes(self) -> None:
        self.recordings.create_index([("case_uid", ASCENDING)], unique=True)
        self.executions.create_index([("run_id", ASCENDING), ("created_at", DESCENDING)])
        self.results.create_index([("execution_id", ASCENDING), ("case_uid", ASCENDING)])
        self.results.create_index([("case_uid", ASCENDING), ("started_at", DESCENDING)])

    # -- recordings
    def get_recording(self, case_uid: str) -> Optional[Recording]:
        doc = self.recordings.find_one({"case_uid": case_uid}, {"_id": 0})
        return Recording.model_validate(doc) if doc else None

    def save_recording(self, rec: Recording) -> None:
        self.recordings.update_one({"case_uid": rec.case_uid},
                                   {"$set": {**rec.model_dump(), "workspace_id": self.workspace_id, "updated_at": _now()}},
                                   upsert=True)

    def delete_recording(self, case_uid: str) -> None:
        self.recordings.delete_one({"case_uid": case_uid})

    # -- executions
    def create_execution(self, run_id: str, case_uids: list[str], options: Optional[dict[str, Any]] = None) -> str:
        return str(self.executions.insert_one({
            "run_id": run_id, "case_uids": case_uids, "options": options or {}, "status": "queued",
            "counts": {}, "workspace_id": self.workspace_id, "created_at": _now(),
        }).inserted_id)

    def update_execution(self, execution_id: str, **fields: Any) -> None:
        self.executions.update_one({"_id": ObjectId(execution_id)}, {"$set": {**fields, "updated_at": _now()}})

    def save_result(self, execution_id: str, result: CaseResult) -> None:
        self.results.insert_one({**result.model_dump(mode="python"), "execution_id": execution_id,
                                 "workspace_id": self.workspace_id})

    def list_results(self, execution_id: str) -> list[dict]:
        return list(self.results.find({"execution_id": execution_id}).sort("started_at", ASCENDING))
