"""api/services/ratelimit.py - "at most N of these per window", counted in MongoDB (shared by every API process).

  rate_limits  {key, at}   - a TTL index removes entries after a day

Used for: sign-ups per IP address (free credits), verification emails per account, assistant messages per
workspace (each one costs AI calls that no credit pays for).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from pymongo import ASCENDING
from pymongo.database import Database

KEEP_SECONDS = 24 * 3600


def ensure_indexes(db: Database) -> None:
    db["rate_limits"].create_index([("key", ASCENDING), ("at", ASCENDING)])
    db["rate_limits"].create_index([("at", ASCENDING)], expireAfterSeconds=KEEP_SECONDS)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def used(db: Database, key: str, window_s: int) -> int:
    return db["rate_limits"].count_documents({"key": key, "at": {"$gte": _now() - timedelta(seconds=window_s)}})


def allowed(db: Database, key: str, limit: int, window_s: int) -> bool:
    """True while fewer than `limit` were recorded in the window. limit <= 0 means "no limit"."""
    return limit <= 0 or used(db, key, window_s) < limit


def record(db: Database, key: str) -> None:
    db["rate_limits"].insert_one({"key": key, "at": _now()})


def take(db: Database, key: str, limit: int, window_s: int) -> bool:
    """Check and record in one go: False when the limit is reached (nothing is recorded then)."""
    if not allowed(db, key, limit, window_s):
        return False
    if limit > 0:
        record(db, key)
    return True
