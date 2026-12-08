"""api/services/credits.py - credits per workspace.

1 credit = 1 page explored (a page the agent read and wrote tests for) or 1 test case run.

A run or an execution RESERVES the most it can use when it is queued (max pages / number of tests), so a
workspace can never spend more than it has, even with several runs at once. When it ends, what it did not use
goes back ("settle"). Settling is idempotent and safe to call from anywhere: the worker calls it when a job ends,
the orphan recovery calls it, and reading the balance settles any finished job that was missed.

  workspaces.credits        the balance
  credit_ledger             one line per change: {workspace_id, delta, reason, ref, at, balance}
  runs / executions         credits_reserved (int), credits_settled (bool), credits_used (int)
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from bson import ObjectId
from pymongo import ASCENDING, DESCENDING, ReturnDocument
from pymongo.database import Database

FINISHED = {"completed", "stopped", "failed", "error", "cancelled"}


class NotEnoughCredits(Exception):
    def __init__(self, needed: int, balance: int, what: str) -> None:
        self.needed, self.balance = needed, balance
        if balance <= 0:
            msg = "You have no credits left. Add credits to start a new " + what + "."
        else:
            unit = "pages" if what == "exploration" else "tests"
            msg = (f"This {what} can use up to {needed} credits and you have {balance}. "
                   f"Lower it to {balance} {unit} or fewer, or add credits.")
        super().__init__(msg)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Credits:
    def __init__(self, db: Database, workspace_id: str) -> None:
        self.db = db
        self.ws = workspace_id
        self.workspaces = db["workspaces"]
        self.ledger = db["credit_ledger"]

    @staticmethod
    def ensure_indexes(db: Database) -> None:
        db["credit_ledger"].create_index([("workspace_id", ASCENDING), ("at", DESCENDING)])

    def balance(self) -> int:
        doc = self.workspaces.find_one({"_id": self.ws}, {"credits": 1}) or {}
        return int(doc.get("credits") or 0)

    def _log(self, delta: int, reason: str, ref: Optional[str], balance: int) -> None:
        self.ledger.insert_one({"workspace_id": self.ws, "delta": delta, "reason": reason, "ref": ref,
                                "at": _now(), "balance": balance})

    def grant(self, n: int, reason: str, ref: Optional[str] = None) -> int:
        doc = self.workspaces.find_one_and_update({"_id": self.ws}, {"$inc": {"credits": int(n)}},
                                                  upsert=True, return_document=ReturnDocument.AFTER)
        self._log(int(n), reason, ref, int(doc["credits"]))
        return int(doc["credits"])

    def reserve(self, n: int, what: str, ref_text: str) -> int:
        """Take n credits now or raise NotEnoughCredits. Returns the new balance."""
        n = int(n)
        doc = self.workspaces.find_one_and_update({"_id": self.ws, "credits": {"$gte": n}}, {"$inc": {"credits": -n}},
                                                  return_document=ReturnDocument.AFTER)
        if doc is None:
            raise NotEnoughCredits(n, self.balance(), what)
        self._log(-n, f"Reserved for {ref_text}", None, int(doc["credits"]))
        return int(doc["credits"])

    def history(self, limit: int = 50) -> list[dict]:
        return list(self.ledger.find({"workspace_id": self.ws}, {"_id": 0}).sort("at", DESCENDING).limit(limit))


# ------------------------------------------------------------ settle a finished job
def _used_by_run(db: Database, run_id: str) -> int:
    return db["explored_pages"].count_documents({"run_id": run_id, "status": "generated"})


def _used_by_execution(db: Database, execution_id: str) -> int:
    # a test that could not run (blocked by the site, or an error on our side) is not charged
    return len(db["execution_results"].distinct("case_uid", {"execution_id": execution_id, "status": {"$nin": ["blocked", "error"]}}))


def settle(db: Database, kind: str, doc_id) -> Optional[int]:
    """Give back what a finished run ('run') or execution ('execution') reserved but did not use. Runs once."""
    coll = db["explore_runs"] if kind == "run" else db["executions"]
    _id = doc_id if isinstance(doc_id, ObjectId) else ObjectId(str(doc_id))
    doc = coll.find_one_and_update(
        {"_id": _id, "credits_reserved": {"$gt": 0}, "credits_settled": {"$ne": True}, "status": {"$in": list(FINISHED)}},
        {"$set": {"credits_settled": True}}, return_document=ReturnDocument.AFTER)
    if doc is None:
        return None
    reserved = int(doc["credits_reserved"])
    used = min(reserved, _used_by_run(db, str(_id)) if kind == "run" else _used_by_execution(db, str(_id)))
    coll.update_one({"_id": _id}, {"$set": {"credits_used": used}})
    back = reserved - used
    if back > 0 and doc.get("workspace_id"):
        Credits(db, doc["workspace_id"]).grant(back, f"Unused credits returned ({used} of {reserved} used)", str(_id))
    return back


def settle_finished(db: Database, workspace_id: str) -> int:
    """Settle every finished job of a workspace that was not settled yet (a worker crash, a cancelled queue item)."""
    n = 0
    q = {"workspace_id": workspace_id, "credits_reserved": {"$gt": 0}, "credits_settled": {"$ne": True},
         "status": {"$in": list(FINISHED)}}
    for kind, coll in (("run", db["explore_runs"]), ("execution", db["executions"])):
        for d in coll.find(q, {"_id": 1}):
            if settle(db, kind, d["_id"]) is not None:
                n += 1
    return n
