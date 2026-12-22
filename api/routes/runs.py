"""api/routes/runs.py - create / list / read runs, their pages, the time estimate and the CSV export."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from api.deps import check_job_limit, get_settings, get_store, run_or_404
from api.routes.sites import site_status
from api.schemas import Estimate, PageOut, RunCreate, RunListItem, RunOut, RunStatus
from api.services.export import cases_csv
from api.services.run_store import ApiStore
from api.services.credits import Credits, NotEnoughCredits
from api.services.secrets import SecretBox, SecretKeyMissing
from api.services.serialize import run_list_item, run_out
from api.settings import ApiSettings
from core import netguard

router = APIRouter(prefix="/api/runs", tags=["runs"])


def _run_out(store: ApiStore, run: dict) -> RunOut:
    has_pw = store.secrets.count_documents({"run_id": str(run["_id"])}) > 0
    return run_out(run, store.counters(run), has_pw)


@router.post("", status_code=201, response_model=RunOut)
def create_run(body: RunCreate, store: ApiStore = Depends(get_store), settings: ApiSettings = Depends(get_settings)) -> RunOut:
    problem = netguard.url_problem(body.url)       # never localhost / an internal address (see core/netguard.py)
    if problem:
        raise HTTPException(status_code=422, detail=[{"loc": ["body", "url"], "msg": problem[:1].upper() + problem[1:] + ".",
                                                      "type": "value_error"}])
    # the agent logs in, fills forms and clicks: only on a site this workspace confirmed as its own
    site = site_status(store, settings, body.url)
    if not site.verified:
        raise HTTPException(status_code=403, detail=f"Confirm that {site.host} is your site before exploring it.")
    check_job_limit(store, settings)
    encrypted = None
    if body.password is not None:
        try:
            encrypted = SecretBox(settings.secret_key).encrypt(body.password.get_secret_value())
        except SecretKeyMissing as exc:
            raise HTTPException(status_code=503, detail=f"Server is not configured: {exc}") from None
    reserved = 0
    if settings.auth_required:
        # 1 credit per page: the most this run can use is taken now, what it does not use comes back at the end
        reserved = body.limits.max_pages
        try:
            Credits(store.db, store.workspace_id).reserve(reserved, "exploration", f"exploring {body.url}")
        except NotEnoughCredits as exc:
            raise HTTPException(status_code=402, detail=str(exc)) from None
    try:
        run_id = store.create_queued_run({
            "start_url": body.url,
            "environment": body.environment,
            "staging_confirmed": True,
            "username": body.username,
            "business_context": body.business_context,
            "never_touch": body.never_touch,
            "limits": body.limits.model_dump(),
            "options": body.options.model_dump(),
            **({"credits_reserved": reserved} if reserved else {}),
        }, encrypted)
    except Exception:
        if reserved:      # nothing was queued: the credits taken a moment ago go back
            Credits(store.db, store.workspace_id).grant(reserved, "Returned: the exploration could not be queued")
        raise
    return _run_out(store, store.get_run_ws(run_id))


@router.get("", response_model=list[RunListItem])
def list_runs(limit: int = Query(20, ge=1, le=200), status: Optional[RunStatus] = None,
              store: ApiStore = Depends(get_store)) -> list[RunListItem]:
    return [run_list_item(r, store.counters(r)) for r in store.list_runs(limit=limit, status=status)]


@router.get("/estimate", response_model=Estimate)
def estimate(max_pages: int = Query(30, ge=1, le=500), store: ApiStore = Depends(get_store)) -> Estimate:
    """Time estimate from this workspace's own past runs; null when there is no history yet."""
    spp, n = store.seconds_per_page()
    return Estimate(max_pages=max_pages, seconds_per_page=round(spp, 1) if spp else None,
                    estimate_seconds=int(spp * max_pages) if spp else None, based_on_runs=n)


@router.get("/{run_id}", response_model=RunOut)
def get_run(run_id: str, store: ApiStore = Depends(get_store)) -> RunOut:
    return _run_out(store, run_or_404(store, run_id))


@router.get("/{run_id}/pages", response_model=list[PageOut])
def get_pages(run_id: str, store: ApiStore = Depends(get_store)) -> list[PageOut]:
    return [PageOut(**p) for p in store.pages_view(run_or_404(store, run_id))]


@router.get("/{run_id}/export.csv")
def export_csv(run_id: str, store: ApiStore = Depends(get_store)) -> Response:
    run = run_or_404(store, run_id)
    body = cases_csv(store.list_test_cases(str(run["_id"])), start_url=run.get("start_url"),
                     username=run.get("username"))
    return Response(content=body.encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="test_cases_{run_id}.csv"'})
