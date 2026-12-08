"""api/routes/overview.py - Overview screen data and health check. Every number comes from MongoDB."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from api.deps import base_store, get_settings, get_store
from api.routes.runs import _run_out
from api.schemas import Health, Overview
from api.services.run_store import ApiStore
from api.services.serialize import run_list_item
from api.settings import ApiSettings
from config import load_llm_settings

router = APIRouter(prefix="/api", tags=["overview"])


@router.get("/overview", response_model=Overview)
def overview(recent: int = Query(5, ge=1, le=50), store: ApiStore = Depends(get_store)) -> Overview:
    runs = store.list_runs(limit=recent)
    return Overview(
        latest_run=_run_out(store, runs[0]) if runs else None,
        recent_runs=[run_list_item(r, store.counters(r)) for r in runs],
    )


@router.get("/health", response_model=Health)
def health(store: ApiStore = Depends(base_store), settings: ApiSettings = Depends(get_settings)) -> Health:
    try:
        store.ping()
        mongo = True
    except Exception:
        mongo = False
    return Health(mongo=mongo, llm_key_configured=bool(load_llm_settings().api_key),
                  secret_key_configured=bool(settings.secret_key), worker_online=store.worker_online())
