"""api/services/auth.py - accounts: users, login sessions and workspaces.

  users        {email (unique, lower case), name, password_hash, workspace_id, created_at, last_login_at}
  sessions     {token_hash (unique), user_id, workspace_id, created_at, expires_at}   - TTL index removes old ones
  workspaces   {_id: workspace_id, owner_user_id, name, credits, created_at}       - credits: api/services/credits.py
  auth_failures {email, at}                                                         - slows down password guessing

Passwords are stored as scrypt hashes (Python's hashlib, memory-hard). The browser only ever holds a random
session token in an httpOnly cookie; the database keeps its SHA-256, so a database leak gives no usable token.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from bson import ObjectId
from pymongo import ASCENDING
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

SESSION_COOKIE = "qa_session"
SESSION_DAYS = 30
MAX_FAILURES = 10                 # wrong passwords per email ...
FAILURE_WINDOW = timedelta(minutes=15)   # ... in this window, then login waits
VERIFY_LINK_LIFETIME = timedelta(hours=24)
_N, _R, _P = 2 ** 14, 8, 1        # scrypt cost (about 16 MB of memory per hash)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class AuthError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _now() -> datetime:
    return datetime.now(timezone.utc)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, dk = stored.split("$")
        if algo != "scrypt":
            return False
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(got, base64.b64decode(dk))
    except (ValueError, TypeError):
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Accounts:
    def __init__(self, db: Database) -> None:
        self.users = db["users"]
        self.sessions = db["sessions"]
        self.workspaces = db["workspaces"]
        self.failures = db["auth_failures"]

    def ensure_indexes(self) -> None:
        self.users.create_index([("email", ASCENDING)], unique=True)
        self.users.create_index([("verify_token_hash", ASCENDING)], sparse=True)
        self.sessions.create_index([("token_hash", ASCENDING)], unique=True)
        self.sessions.create_index([("expires_at", ASCENDING)], expireAfterSeconds=0)
        self.failures.create_index([("email", ASCENDING), ("at", ASCENDING)])
        self.failures.create_index([("at", ASCENDING)], expireAfterSeconds=int(FAILURE_WINDOW.total_seconds()))

    # ------------------------------------------------------------ sign up / log in
    def signup(self, email: str, password: str, name: str, *, owner_email: str = "",
               free_credits: int = 0, verify_email: bool = False) -> dict:
        """verify_email: the account is created unconfirmed and gets its free credits only when the emailed
        link is opened (confirm_email). Without it a script could create accounts with made-up addresses and
        collect free credits forever."""
        email = email.strip().lower()
        if not EMAIL_RE.match(email):
            raise AuthError(422, "Enter a valid email address")
        if len(password) < 8:
            raise AuthError(422, "The password needs at least 8 characters")
        if len(password) > 200:
            raise AuthError(422, "The password is too long")
        name = (name or "").strip()[:80] or email.split("@")[0]
        # the owner of a self-hosted install keeps the data made before accounts existed (workspace "default")
        owns_default = bool(owner_email) and email == owner_email.strip().lower() \
            and self.workspaces.find_one({"_id": "default"}) is None
        workspace_id = "default" if owns_default else f"ws_{ObjectId()}"
        user = {"email": email, "name": name, "password_hash": hash_password(password),
                "workspace_id": workspace_id, "created_at": _now(), "last_login_at": None,
                "email_verified": not verify_email,
                **({"pending_credits": free_credits} if verify_email else {})}
        try:
            user["_id"] = self.users.insert_one(user).inserted_id
        except DuplicateKeyError:
            raise AuthError(409, "An account with this email already exists. Log in instead.") from None
        self.workspaces.update_one({"_id": workspace_id}, {"$setOnInsert": {
            "owner_user_id": str(user["_id"]), "name": f"{name}'s workspace", "credits": 0, "created_at": _now()}},
            upsert=True)
        if free_credits > 0 and not verify_email:
            from api.services.credits import Credits
            Credits(self.users.database, workspace_id).grant(free_credits, "Free credits for signing up")
        return user

    # ------------------------------------------------------------ email verification
    def new_email_token(self, user: dict) -> str:
        """A fresh link token (the older one stops working). Only its SHA-256 is stored."""
        token = secrets.token_urlsafe(32)
        self.users.update_one({"_id": user["_id"]}, {"$set": {
            "verify_token_hash": _token_hash(token), "verify_expires_at": _now() + VERIFY_LINK_LIFETIME}})
        return token

    def confirm_email(self, token: str) -> dict:
        """The emailed link was opened: the account is confirmed and gets its free credits - exactly once."""
        user = self.users.find_one({"verify_token_hash": _token_hash(token or "")}) if token else None
        if not user:
            raise AuthError(400, "This link is not valid any more. Log in and ask for a new one.")
        exp = user.get("verify_expires_at")
        if exp and (exp if exp.tzinfo else exp.replace(tzinfo=timezone.utc)) < _now():
            raise AuthError(400, "This link has expired. Log in and ask for a new one.")
        done = self.users.update_one({"_id": user["_id"], "email_verified": False},
                                     {"$set": {"email_verified": True, "email_verified_at": _now()},
                                      "$unset": {"verify_token_hash": "", "verify_expires_at": "", "pending_credits": ""}})
        if done.modified_count and int(user.get("pending_credits") or 0) > 0:      # only the request that flipped it
            from api.services.credits import Credits
            Credits(self.users.database, user["workspace_id"]).grant(int(user["pending_credits"]),
                                                                     "Free credits for signing up")
        return self.users.find_one({"_id": user["_id"]}) or user

    @staticmethod
    def is_verified(user: dict) -> bool:
        return user.get("email_verified") is not False       # accounts made before verification existed count

    def login(self, email: str, password: str) -> dict:
        email = email.strip().lower()
        if self.failures.count_documents({"email": email, "at": {"$gte": _now() - FAILURE_WINDOW}}) >= MAX_FAILURES:
            raise AuthError(429, "Too many wrong passwords. Wait 15 minutes and try again.")
        user = self.users.find_one({"email": email})
        if not user or not verify_password(password, user.get("password_hash") or ""):
            self.failures.insert_one({"email": email, "at": _now()})
            raise AuthError(401, "Wrong email or password")
        self.users.update_one({"_id": user["_id"]}, {"$set": {"last_login_at": _now()}})
        return user

    # ------------------------------------------------------------ sessions
    def new_session(self, user: dict) -> str:
        token = secrets.token_urlsafe(32)
        self.sessions.insert_one({"token_hash": _token_hash(token), "user_id": str(user["_id"]),
                                  "workspace_id": user["workspace_id"], "created_at": _now(),
                                  "expires_at": _now() + timedelta(days=SESSION_DAYS)})
        return token

    def user_for(self, token: Optional[str]) -> Optional[dict]:
        if not token:
            return None
        s = self.sessions.find_one({"token_hash": _token_hash(token)})
        if not s:
            return None
        exp = s["expires_at"]
        if (exp if exp.tzinfo else exp.replace(tzinfo=timezone.utc)) < _now():
            return None
        try:
            return self.users.find_one({"_id": ObjectId(s["user_id"])})
        except Exception:
            return None

    def end_session(self, token: Optional[str]) -> None:
        if token:
            self.sessions.delete_one({"token_hash": _token_hash(token)})

    @staticmethod
    def public(user: dict) -> dict[str, Any]:
        return {"id": str(user["_id"]), "email": user["email"], "name": user.get("name") or "",
                "workspace_id": user["workspace_id"]}
