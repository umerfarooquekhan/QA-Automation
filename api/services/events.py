"""api/services/events.py - run events in MongoDB (`run_events`), written by the worker, read by SSE.

One document per event: {run_id, seq, ts, type, data, workspace_id}. seq grows by 1 per run, so the
SSE stream can resume after a reconnect with Last-Event-ID. Types:
  log            {message}
  page           {status, url, depth, n_cases, reason, pages_done, max_pages}
  progress       counters snapshot (pages_done, max_pages, cases, needs_review, llm_calls, tokens)
  human_needed   {kind, url, message, since, timeout_s, has_screenshot}
  human_resolved {result: done | continued | skipped | timeout | stopped}
  status         {status, stopped_reason}
  done           {status, stopped_reason}   - always the last event of a run
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pymongo import ASCENDING, DESCENDING
from pymongo.collection import Collection

TERMINAL_EVENT = "done"


class EventLog:
    """Writer for one run (used by the worker, single-threaded)."""

    def __init__(self, coll: Collection, run_id: str, workspace_id: str) -> None:
        self.coll, self.run_id, self.workspace_id = coll, run_id, workspace_id
        last = coll.find_one({"run_id": run_id}, {"seq": 1}, sort=[("seq", DESCENDING)])
        self.seq = last["seq"] if last else 0

    def emit(self, type_: str, **data: Any) -> int:
        self.seq += 1
        self.coll.insert_one({"run_id": self.run_id, "seq": self.seq, "ts": datetime.now(timezone.utc),
                              "type": type_, "data": data, "workspace_id": self.workspace_id})
        return self.seq


def ensure_event_indexes(coll: Collection) -> None:
    coll.create_index([("run_id", ASCENDING), ("seq", ASCENDING)], unique=True)


def events_after(coll: Collection, run_id: str, after: int, limit: int = 500) -> list[dict]:
    return list(coll.find({"run_id": run_id, "seq": {"$gt": after}}, {"_id": 0}).sort("seq", ASCENDING).limit(limit))
