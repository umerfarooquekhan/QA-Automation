"""storage/store.py - MongoDB persistence for exploration progress.

Collections
  explore_runs    one doc per run (start url, settings, status)
  frontier        URLs waiting to be visited, unique per (run_id, route template)
  explored_pages  one doc per visited page state, unique per (run_id, page_key);
                  status == "generated" means test cases were produced for it
  generated_test_cases  one doc per test case, unique per (run_id, id)

Everything is scoped by run_id so runs never interfere. After a crash call
reset_stale_frontier(run_id) and continue with claim_next_frontier().
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from bson import ObjectId
from pymongo import ASCENDING, ReturnDocument, MongoClient
from pymongo.errors import DuplicateKeyError

from config import MongoSettings, load_mongo_settings
from explorer.fingerprint import route_template

PAGE_STATUSES = {"in_progress", "generated", "skipped", "blocked", "failed"}
FRONTIER_STATUSES = {"pending", "in_progress", "done", "skipped", "failed"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Store:
    def __init__(self, settings: Optional[MongoSettings] = None) -> None:
        self.settings = settings or load_mongo_settings()
        self._client = MongoClient(self.settings.uri, serverSelectionTimeoutMS=3000)
        self.db = self._client[self.settings.db_name]
        self.runs = self.db["explore_runs"]
        self.frontier = self.db["frontier"]
        self.pages = self.db["explored_pages"]
        self.cases = self.db["generated_test_cases"]

    # -- connection --------------------------------------------------------
    def ping(self) -> None:
        """Raises if MongoDB is not reachable."""
        self._client.admin.command("ping")

    def ensure_indexes(self) -> None:
        self.frontier.create_index([("run_id", ASCENDING), ("route", ASCENDING)], unique=True)
        self.frontier.create_index([("run_id", ASCENDING), ("status", ASCENDING), ("depth", ASCENDING)])
        self.pages.create_index([("run_id", ASCENDING), ("page_key", ASCENDING)], unique=True)
        self.cases.create_index([("run_id", ASCENDING), ("id", ASCENDING)], unique=True)

    def close(self) -> None:
        self._client.close()

    # -- runs --------------------------------------------------------------
    def create_run(self, start_url: str, config: Optional[dict] = None) -> str:
        res = self.runs.insert_one(
            {"start_url": start_url, "config": config or {}, "status": "running", "created_at": _now()}
        )
        return str(res.inserted_id)

    def get_run(self, run_id: str) -> Optional[dict]:
        return self.runs.find_one({"_id": ObjectId(run_id)})

    def update_run(self, run_id: str, **fields: Any) -> None:
        self.runs.update_one({"_id": ObjectId(run_id)}, {"$set": {**fields, "updated_at": _now()}})

    def delete_run(self, run_id: str) -> None:
        self.pages.delete_many({"run_id": run_id})
        self.cases.delete_many({"run_id": run_id})
        self.frontier.delete_many({"run_id": run_id})
        self.runs.delete_one({"_id": ObjectId(run_id)})

    # -- frontier (URLs to visit) -----------------------------------------
    def add_frontier(self, run_id: str, url: str, depth: int, parent_url: Optional[str] = None) -> bool:
        """Queue a URL. Returns False if a URL with the same route template is already queued/seen."""
        try:
            self.frontier.insert_one(
                {
                    "run_id": run_id,
                    "route": route_template(url),
                    "url": url,
                    "depth": depth,
                    "parent_url": parent_url,
                    "status": "pending",
                    "created_at": _now(),
                }
            )
            return True
        except DuplicateKeyError:
            return False

    def requeue_frontier(self, run_id: str, url: str, depth: int = 0) -> bool:
        """Visit a page AGAIN that was already done (the page after login is often the start page, which was
        explored before as a visitor). True if it is pending now."""
        res = self.frontier.update_one(
            {"run_id": run_id, "route": route_template(url), "status": {"$ne": "in_progress"}},
            {"$set": {"status": "pending", "url": url, "depth": depth, "created_at": _now()},
             "$unset": {"error": "", "finished_at": ""}})
        return res.matched_count > 0 or self.add_frontier(run_id, url, depth)

    def claim_next_frontier(self, run_id: str) -> Optional[dict]:
        """Atomically take the next pending URL (shallowest first, then oldest)."""
        return self.frontier.find_one_and_update(
            {"run_id": run_id, "status": "pending"},
            {"$set": {"status": "in_progress", "claimed_at": _now()}},
            sort=[("depth", ASCENDING), ("created_at", ASCENDING)],
            return_document=ReturnDocument.AFTER,
        )

    def finish_frontier(self, run_id: str, route: str, status: str, **extra: Any) -> None:
        if status not in FRONTIER_STATUSES:
            raise ValueError(f"bad frontier status: {status}")
        self.frontier.update_one(
            {"run_id": run_id, "route": route}, {"$set": {"status": status, "finished_at": _now(), **extra}}
        )

    def reset_stale_frontier(self, run_id: str) -> int:
        """Resume helper: URLs left 'in_progress' by a crash go back to 'pending'."""
        res = self.frontier.update_many(
            {"run_id": run_id, "status": "in_progress"}, {"$set": {"status": "pending"}}
        )
        return res.modified_count

    def requeue_failed(self, run_id: str) -> int:
        """Retry helper: URLs that failed go back to 'pending' and their failed page records are removed."""
        res = self.frontier.update_many(
            {"run_id": run_id, "status": "failed"}, {"$set": {"status": "pending"}, "$unset": {"error": ""}}
        )
        self.pages.delete_many({"run_id": run_id, "status": "failed"})
        return res.modified_count

    def frontier_counts(self, run_id: str) -> dict[str, int]:
        return self._counts(self.frontier, run_id)

    # -- explored pages ----------------------------------------------------
    def upsert_page(
        self, run_id: str, page_key: str, *, status: str, url: str, route: str, signature: str, **fields: Any
    ) -> None:
        if status not in PAGE_STATUSES:
            raise ValueError(f"bad page status: {status}")
        self.pages.update_one(
            {"run_id": run_id, "page_key": page_key},
            {
                "$set": {
                    "status": status,
                    "url": url,
                    "route": route,
                    "signature": signature,
                    "updated_at": _now(),
                    **fields,
                },
                "$setOnInsert": {"created_at": _now()},
            },
            upsert=True,
        )

    def get_page(self, run_id: str, page_key: str) -> Optional[dict]:
        return self.pages.find_one({"run_id": run_id, "page_key": page_key})

    def is_generated(self, run_id: str, page_key: str) -> bool:
        """True once test cases for this page state have been produced."""
        return self.pages.count_documents({"run_id": run_id, "page_key": page_key, "status": "generated"}) > 0

    def list_pages(self, run_id: str) -> list[dict]:
        return list(self.pages.find({"run_id": run_id}).sort("created_at", ASCENDING))

    def page_counts(self, run_id: str) -> dict[str, int]:
        return self._counts(self.pages, run_id)

    # -- test cases --------------------------------------------------------
    def save_test_cases(self, run_id: str, cases: list) -> None:
        """cases: GeneratedTestCase objects. Upsert by (run_id, id)."""
        for c in cases:
            doc = c.model_dump()
            doc["run_id"] = run_id
            self.cases.update_one(
                {"run_id": run_id, "id": c.id}, {"$set": doc, "$setOnInsert": {"created_at": _now()}}, upsert=True
            )

    def list_test_cases(self, run_id: str) -> list[dict]:
        return list(self.cases.find({"run_id": run_id}).sort([("created_at", ASCENDING), ("id", ASCENDING)]))

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def _counts(coll: Any, run_id: str) -> dict[str, int]:
        out: dict[str, int] = {}
        for doc in coll.find({"run_id": run_id}, {"status": 1}):
            out[doc["status"]] = out.get(doc["status"], 0) + 1
        return out