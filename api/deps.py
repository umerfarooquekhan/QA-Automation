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


def get_store(request: Request) -> ApiStore:
    store: ApiStore = request.app.state.store
    if not request.app.state.settings.auth_required:
        return store
    user = current_user(request)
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
