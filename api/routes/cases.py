"""api/routes/cases.py - the test plan: list, read, edit, tick / untick test cases."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from api.deps import get_store, run_or_404
from api.schemas import BulkApprove, BulkResult, PlanUpdate, CaseDetail, CaseList, CasePatch, Tab
from api.services.run_store import ApiStore
from api.services.serialize import case_detail, case_out

router = APIRouter(prefix="/api", tags=["cases"])


@router.get("/runs/{run_id}/cases", response_model=CaseList)
def list_cases(
    run_id: str,
    tab: Tab = "all",
    source: Optional[str] = None,
    type: Optional[str] = None,
    page: Optional[str] = Query(None, description="page_key from /pages"),
    q: Optional[str] = Query(None, max_length=200),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
    store: ApiStore = Depends(get_store),
) -> CaseList:
    run = run_or_404(store, run_id)
    base = store.case_filter(str(run["_id"]), source=source, type_=type, page=page, q=q)
    items, total, tab_counts = store.list_cases(base, tab, offset=offset, limit=limit)
    return CaseList(items=[case_out(d) for d in items], total=total, offset=offset, limit=limit, tab_counts=tab_counts)


def _case_or_404(store: ApiStore, uid: str) -> dict:
    doc = store.get_case_ws(uid)
    if not doc:
        raise HTTPException(status_code=404, detail="Test case not found")
    return doc


@router.get("/cases/{uid}", response_model=CaseDetail)
def get_case(uid: str, store: ApiStore = Depends(get_store)) -> CaseDetail:
    doc = _case_or_404(store, uid)
    return case_detail(doc, store.page_warnings(doc["run_id"], doc.get("page_key")))


@router.patch("/cases/{uid}", response_model=CaseDetail)
def patch_case(uid: str, body: CasePatch, store: ApiStore = Depends(get_store)) -> CaseDetail:
    doc = store.review_case(_case_or_404(store, uid), review_status=body.review_status, expected_result=body.expected_result)
    return case_detail(doc, store.page_warnings(doc["run_id"], doc.get("page_key")))


@router.post("/runs/{run_id}/cases/bulk-approve", response_model=BulkResult)
def bulk_approve(run_id: str, body: BulkApprove, store: ApiStore = Depends(get_store)) -> BulkResult:
    run = run_or_404(store, run_id)
    return BulkResult(updated=store.bulk_approve(str(run["_id"]), uids=body.uids, all_ready=body.all_ready))


@router.post("/runs/{run_id}/cases/plan", response_model=BulkResult)
def update_plan(run_id: str, body: PlanUpdate, store: ApiStore = Depends(get_store)) -> BulkResult:
    run = run_or_404(store, run_id)
    return BulkResult(updated=store.set_in_plan(str(run["_id"]), uids=body.uids, all_cases=body.all, included=body.included))
