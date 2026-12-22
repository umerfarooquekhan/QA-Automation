"""api/routes/overview.py - Overview screen data and health check. Every number comes from MongoDB."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request

from api.deps import base_store, get_settings, get_store, is_operator
from api.routes.executions import ExecutionOut, _out as execution_out
from api.routes.runs import _run_out
from api.schemas import Health, Overview
from api.services.run_store import ApiStore
from api.services.serialize import run_list_item
from api.settings import ApiSettings
from config import load_llm_settings

router = APIRouter(prefix="/api", tags=["overview"])


class OverviewOut(Overview):
    latest_execution: Optional[ExecutionOut] = None      # the newest test run of latest_run (pipeline steps 3 and 4)


@router.get("/overview", response_model=OverviewOut)
def overview(recent: int = Query(5, ge=1, le=50), store: ApiStore = Depends(get_store)) -> OverviewOut:
    runs = store.list_runs(limit=recent)
    execution = None
    if runs:
        execution = store.db["executions"].find_one({"run_id": str(runs[0]["_id"]), **store._ws()},
                                                    sort=[("created_at", -1)])
    return OverviewOut(
        latest_run=_run_out(store, runs[0]) if runs else None,
        recent_runs=[run_list_item(r, store.counters(r)) for r in runs],
        latest_execution=execution_out(store, execution) if execution else None,
    )


@router.get("/health", response_model=Health, response_model_exclude_none=True)
def health(request: Request, store: ApiStore = Depends(base_store),
           settings: ApiSettings = Depends(get_settings)) -> Health:
    """Everyone learns only whether runs are being picked up. What the server is made of (database, AI key,
    encryption key) is told to the operator alone."""
    try:
        store.ping()
        mongo = True
    except Exception:
        mongo = False
    try:
        worker = store.worker_online()
    except Exception:
        worker = False
    if not is_operator(request):
        return Health(worker_online=worker)
    return Health(mongo=mongo, llm_key_configured=bool(load_llm_settings().api_key),
                  secret_key_configured=bool(settings.secret_key), worker_online=worker)
