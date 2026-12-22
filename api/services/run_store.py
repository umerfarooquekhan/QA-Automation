"""api/services/run_store.py - ApiStore: the Phase 1 Store plus what the product UI needs.

Phase 1 collections are used as they are (explore_runs, frontier, explored_pages, generated_test_cases).
Added by the API:
  run_secrets          encrypted password per run (deleted when the run ends)
  review fields on generated_test_cases: review_status, approved_expected_result, reviewed_at
  workspace_id on every document the API creates (multi-tenancy later). Runs created by the Phase 1 CLI
  have no workspace_id and are shown in the default workspace.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlsplit

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import ASCENDING, DESCENDING

from api.services.events import ensure_event_indexes
from storage.store import Store

DONE_PAGE_STATUSES = {"generated", "skipped", "failed", "blocked"}
PENDING_REVIEW = {"review_status": {"$in": [None, "pending"]}}   # missing field = never reviewed
# Test plan (TestSprite style): every case is in the plan until the user removes it. "Removed" is stored as
# review_status="rejected", so plans made before this change keep working.
IN_PLAN = {"review_status": {"$ne": "rejected"}}
TABS: dict[str, dict] = {
    "all": {},
    "plan": IN_PLAN,
    "guessed": {"needs_review": True, **IN_PLAN},
    "removed": {"review_status": "rejected"},
    "needs_review": {"needs_review": True, **PENDING_REVIEW},
    "ready": {"needs_review": False, **PENDING_REVIEW},
    "approved": {"review_status": "approved"},
    "rejected": {"review_status": "rejected"},
}


def now() -> datetime:
    return datetime.now(timezone.utc)


def oid(value: str) -> Optional[ObjectId]:
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        return None


class ApiStore(Store):
    def __init__(self, workspace_id: str = "default", **kw: Any) -> None:
        super().__init__(**kw)
        self.workspace_id = workspace_id
        self.secrets = self.db["run_secrets"]
        self.events = self.db["run_events"]
        self.workers = self.db["workers"]

    def ensure_indexes(self) -> None:
        super().ensure_indexes()
        self.runs.create_index([("workspace_id", ASCENDING), ("created_at", DESCENDING)])
        self.runs.create_index([("status", ASCENDING), ("created_at", ASCENDING)])
        self.cases.create_index([("run_id", ASCENDING), ("review_status", ASCENDING)])
        self.secrets.create_index([("run_id", ASCENDING)], unique=True)
        ensure_event_indexes(self.events)
        self.db["live_inputs"].create_index([("live_key", ASCENDING), ("done", ASCENDING), ("created_at", ASCENDING)])

    def worker_online(self, within_s: int = 20) -> bool:
        from datetime import timedelta
        return self.workers.count_documents({"last_seen": {"$gte": now() - timedelta(seconds=within_s)}}) > 0

    # ------------------------------------------------------------ runs
    def _ws(self) -> dict:
        """Documents of this workspace. Data made before accounts existed has no workspace_id: it belongs to the
        default (local / owner) workspace only, never to another account."""
        if self.workspace_id == "default":
            return {"workspace_id": {"$in": ["default", None]}}
        return {"workspace_id": self.workspace_id}

    def create_queued_run(self, fields: dict, encrypted_password: Optional[str]) -> str:
        url = fields["start_url"]
        doc = {
            **fields,
            "host": urlsplit(url).netloc,
            "status": "queued",
            "stopped_reason": None,
            "config": {},
            "origin": "api",
            "workspace_id": self.workspace_id,
            "created_at": now(),
        }
        # the password first, the job second: a worker never sees a queued run whose password is not there yet
        doc["_id"] = ObjectId()
        run_id = str(doc["_id"])
        try:
            if encrypted_password:
                self.secrets.insert_one({"run_id": run_id, "password": encrypted_password,
                                         "workspace_id": self.workspace_id, "created_at": now()})
            self.runs.insert_one(doc)
        except Exception:
            self.secrets.delete_many({"run_id": run_id})
            raise
        return run_id

    def get_run_ws(self, run_id: str) -> Optional[dict]:
        _id = oid(run_id)
        return self.runs.find_one({"_id": _id, **self._ws()}) if _id else None

    def list_runs(self, *, limit: int, status: Optional[str] = None) -> list[dict]:
        q = self._ws()
        if status:
            q["status"] = status
        return list(self.runs.find(q).sort("created_at", DESCENDING).limit(limit))

    def counters(self, run: dict) -> dict:
        run_id = str(run["_id"])
        pages = self.page_counts(run_id)
        frontier = self.frontier_counts(run_id)
        base = {"run_id": run_id}
        by_source: dict[str, int] = {}
        for d in self.cases.find(base, {"source": 1}):
            by_source[d.get("source") or "assumed"] = by_source.get(d.get("source") or "assumed", 0) + 1
        return {
            "pages_done": sum(v for k, v in pages.items() if k in DONE_PAGE_STATUSES),
            "pages_by_status": pages,
            "queued": frontier.get("pending", 0),
            "cases": sum(by_source.values()),
            "needs_review": self.cases.count_documents({**base, **TABS["needs_review"]}),
            "in_plan": self.cases.count_documents({**base, **TABS["plan"]}),
            "guessed": self.cases.count_documents({**base, **TABS["guessed"]}),
            "approved": self.cases.count_documents({**base, **TABS["approved"]}),
            "rejected": self.cases.count_documents({**base, **TABS["rejected"]}),
            "by_source": by_source,
            "llm_calls": run.get("llm_calls", 0),
            "tokens": run.get("tokens", 0),
            # None = not recorded (runs started from the CLI keep handoffs only in summary.json)
            "human_handoffs": run.get("human_handoffs", 0) if run.get("origin") == "api" else None,
        }

    def pages_view(self, run: dict) -> list[dict]:
        """Explored pages + what is still in the queue, in visiting order."""
        run_id = str(run["_id"])
        human = run.get("human") or {}
        out, routes = [], set()
        for p in self.list_pages(run_id):
            routes.add(p.get("route"))
            status = {"generated": "done", "in_progress": "now"}.get(p["status"], p["status"])
            if status == "now" and human and human.get("url") == p.get("url"):
                status = "waiting"
            out.append({
                "page_key": p.get("page_key"), "url": p.get("url"), "route": p.get("route"), "status": status,
                "page_name": p.get("page_name") or p.get("title"), "n_cases": p.get("n_cases", 0),
                "depth": p.get("depth"), "requires_login": p.get("requires_login"),
                "reason": p.get("error"),
            })
        pending = self.frontier.find({"run_id": run_id, "status": {"$in": ["in_progress", "pending"]}}) \
            .sort([("status", ASCENDING), ("depth", ASCENDING), ("created_at", ASCENDING)])
        for f in pending:   # "in_progress" sorts before "pending"
            if f.get("route") in routes:
                continue
            status = "queued" if f["status"] == "pending" else "now"
            if status == "now" and human and human.get("url") == f.get("url"):
                status = "waiting"
            out.append({"page_key": None, "url": f["url"], "route": f["route"], "status": status, "page_name": None,
                        "n_cases": 0, "depth": f.get("depth"), "requires_login": None, "reason": None})
        return out

    def page_warnings(self, run_id: str, page_key: Optional[str]) -> list[str]:
        if not page_key:
            return []
        p = self.pages.find_one({"run_id": run_id, "page_key": page_key}, {"warnings": 1})
        return list((p or {}).get("warnings") or [])

    # ------------------------------------------------------------ cases
    @staticmethod
    def case_filter(run_id: str, *, source: Optional[str] = None, type_: Optional[str] = None,
                    page: Optional[str] = None, q: Optional[str] = None) -> dict:
        f: dict[str, Any] = {"run_id": run_id}
        if source:
            f["source"] = source
        if type_:
            f["type"] = type_
        if page:
            f["page_key"] = page
        if q:
            rx = {"$regex": re.escape(q.strip()), "$options": "i"}
            f["$or"] = [{"title": rx}, {"id": rx}, {"expected_result": rx}]
        return f

    def list_cases(self, base: dict, tab: str, *, offset: int, limit: int) -> tuple[list[dict], int, dict]:
        query = {**base, **TABS[tab]}
        total = self.cases.count_documents(query)
        items = list(self.cases.find(query).sort([("created_at", ASCENDING), ("id", ASCENDING)]).skip(offset).limit(limit))
        tab_counts = {t: self.cases.count_documents({**base, **cond}) for t, cond in TABS.items()}
        return items, total, tab_counts

    def get_case_ws(self, uid: str) -> Optional[dict]:
        _id = oid(uid)
        doc = self.cases.find_one({"_id": _id}) if _id else None
        if not doc or not self.get_run_ws(doc["run_id"]):
            return None
        return doc

    def review_case(self, doc: dict, *, review_status: Optional[str], expected_result: Optional[str]) -> dict:
        set_: dict[str, Any] = {"updated_at": now()}
        unset: dict[str, str] = {}
        if expected_result is not None:
            if expected_result.strip() == (doc.get("expected_result") or "").strip():
                unset["approved_expected_result"] = ""
            else:
                set_["approved_expected_result"] = expected_result.strip()
        if review_status is not None:
            set_["review_status"] = review_status
            set_["reviewed_at"] = now()
        update: dict[str, Any] = {"$set": set_}
        if unset:
            update["$unset"] = unset
        self.cases.update_one({"_id": doc["_id"]}, update)
        return self.cases.find_one({"_id": doc["_id"]})

    def bulk_approve(self, run_id: str, *, uids: Optional[list[str]], all_ready: bool) -> int:
        if all_ready:
            query = {"run_id": run_id, **TABS["ready"]}
        else:
            ids = [i for i in (oid(u) for u in uids or []) if i]
            if not ids:
                return 0
            query = {"run_id": run_id, "_id": {"$in": ids}}
        res = self.cases.update_many(query, {"$set": {"review_status": "approved", "reviewed_at": now(), "updated_at": now()}})
        return res.modified_count

    def set_in_plan(self, run_id: str, *, uids: Optional[list[str]], all_cases: bool, included: bool) -> int:
        """Add cases to the test plan or remove them from it (one checkbox per case, like TestSprite)."""
        query: dict[str, Any] = {"run_id": run_id}
        if not all_cases:
            ids = [i for i in (oid(u) for u in uids or []) if i]
            if not ids:
                return 0
            query["_id"] = {"$in": ids}
        if included:
            query["review_status"] = "rejected"
            update = {"review_status": "pending"}
        else:
            query.update(TABS["plan"])
            update = {"review_status": "rejected"}
        res = self.cases.update_many(query, {"$set": {**update, "reviewed_at": now(), "updated_at": now()}})
        return res.modified_count

    # ------------------------------------------------------------ estimate
    def seconds_per_page(self, sample: int = 10) -> tuple[Optional[float], int]:
        """Average wall time per explored page over the most recent finished runs (None without history)."""
        q = {**self._ws(), "status": {"$in": ["completed", "stopped"]}}
        rates = []
        for r in self.runs.find(q).sort("created_at", DESCENDING).limit(sample * 3):
            start, end = r.get("started_at") or r.get("created_at"), r.get("finished_at") or r.get("updated_at")
            if not start or not end:
                continue
            done = sum(v for k, v in self.page_counts(str(r["_id"])).items() if k in DONE_PAGE_STATUSES)
            secs = (end - start).total_seconds()
            if done > 0 and secs > 0:
                rates.append(secs / done)
            if len(rates) >= sample:
                break
        return (sum(rates) / len(rates), len(rates)) if rates else (None, 0)
