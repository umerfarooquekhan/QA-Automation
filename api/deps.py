"""api/deps.py - FastAPI dependencies.

With accounts on (AUTH_REQUIRED=1), every request is tied to the logged-in user's workspace: get_store returns
the store limited to that workspace, so every route sees only that user's runs, tests and results.
"""
from __future__ import annotations

import copy

from fastapi import HTTPException, Request

from api.services.auth import SESSION_COOKIE, Accounts
from api.services.run_store import ApiStore
from api.settings import ApiSettings


def base_store(request: Request) -> ApiStore:
    return request.app.state.store


def current_user(request: Request) -> dict:
    """The logged-in user, or 401."""
    cached = getattr(request.state, "user", None)
    if cached is not None:
        return cached
    user = Accounts(request.app.state.store.db).user_for(request.cookies.get(SESSION_COOKIE))
    if not user:
        raise HTTPException(status_code=401, detail="Please log in")
    request.state.user = user
    return user


def is_operator(request: Request) -> bool:
    """The person who runs this server: sees its system status. With accounts off that is the only user;
    with accounts on it is the account of OWNER_EMAIL. Never raises (an anonymous visitor is not the operator)."""
    settings: ApiSettings = request.app.state.settings
    if not settings.auth_required:
        return True
    if not settings.owner_email:
        return False
    try:
        user = current_user(request)
    except HTTPException:
        return False
    return Accounts.is_verified(user) and (user.get("email") or "").strip().lower() == settings.owner_email.strip().lower()


def get_store(request: Request) -> ApiStore:
    store: ApiStore = request.app.state.store
    if not request.app.state.settings.auth_required:
        return store
    user = current_user(request)
    if not Accounts.is_verified(user):
        # an account whose email address was never confirmed can log in (to ask for the link again), nothing more
        raise HTTPException(status_code=403, detail="Confirm your email address first: open the link we sent you.")
    scoped = copy.copy(store)              # same database connection, this user's workspace
    scoped.workspace_id = user["workspace_id"]
    return scoped


def get_settings(request: Request) -> ApiSettings:
    return request.app.state.settings


def run_or_404(store: ApiStore, run_id: str) -> dict:
    run = store.get_run_ws(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return run


def check_job_limit(store: ApiStore, settings: ApiSettings) -> None:
    """One workspace may not fill the whole queue: at most N explorations + test runs waiting or running."""
    limit = settings.max_waiting_jobs
    if limit <= 0:
        return
    q = {"workspace_id": store.workspace_id, "status": {"$in": ["queued", "running", "waiting_human", "stopping"]}}
    n = store.runs.count_documents(q) + store.db["executions"].count_documents(q)
    if n >= limit:
        raise HTTPException(status_code=429, detail=(
            f"You already have {n} explorations and test runs waiting or running. "
            "Wait for one to finish, or stop one, before starting another."))
