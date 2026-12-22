"""api/routes/executions.py - run the test plan and read the results (Phase 2 execution).

POST /api/runs/{run_id}/executions          start: which cases + the test account password (kept encrypted
                                            only while the execution runs)
GET  /api/executions                        recent executions of the workspace
GET  /api/runs/{run_id}/executions          executions of one run
GET  /api/executions/{id}                   status, progress, counts, human step
GET  /api/executions/{id}/results           one result per test case (evidence as URLs)
GET  /api/executions/{id}/events            live events (SSE)
GET  /api/executions/{id}/files/{case}/{f}  evidence: final.jpg, step_01.jpg, video, trace.zip
GET  /api/executions/{id}/report            the run report in plain words (summary, causes, pages, tests)
GET  /api/executions/{id}/report.pdf        the same report as an A4 PDF
POST /api/executions/{id}/stop | human-continue | human-skip
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

import anyio
from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from api.deps import check_job_limit, get_settings, get_store, run_or_404
from api.routes.control import event_stream
from api.services.events import EventLog
from api.services.run_store import ApiStore, oid
from api.services.credits import Credits, NotEnoughCredits
from api.services.secrets import SecretBox, SecretKeyMissing
from api.services.serialize import utc
from api.settings import ApiSettings
from config import DATA_DIR
from executor.case_input import account_placeholders

router = APIRouter(prefix="/api", tags=["executions"])
ACTIVE = ["queued", "running", "waiting_human", "stopping"]
EVIDENCE_ROOT = DATA_DIR / "executions"


def _now() -> datetime:
    return datetime.now(timezone.utc)


class ExecutionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: Literal["plan", "approved", "all", "selected"] = "plan"   # plan = every case not removed
    case_uids: list[str] = Field(default_factory=list, max_length=2000)
    password: Optional[SecretStr] = None
    rerecord: bool = False
    workers: int = Field(3, ge=1, le=5)


class ExecutionOut(BaseModel):
    id: str
    run_id: str
    host: str
    status: str
    stopped_reason: Optional[str]
    total: int
    done: int
    counts: dict[str, int]
    workers: int
    rerecord: bool
    current: dict[str, Any]
    human: Optional[dict[str, Any]]
    stop_requested: bool
    created_at: Optional[datetime]
    started_at: Optional[datetime]
    finished_at: Optional[datetime]


def _exec_or_404(store: ApiStore, eid: str) -> dict:
    _id = oid(eid)
    doc = store.db["executions"].find_one({"_id": _id, **store._ws()}) if _id else None
    if not doc:
        raise HTTPException(status_code=404, detail="Execution not found")
    return doc


def _out(store: ApiStore, d: dict) -> ExecutionOut:
    counts = d.get("counts") or {}
    run = store.runs.find_one({"_id": oid(d["run_id"])}, {"host": 1, "start_url": 1}) or {}
    human = d.get("human")
    if human:
        human = {**human, "since": utc(human.get("since"))}
    return ExecutionOut(
        id=str(d["_id"]), run_id=d["run_id"], host=run.get("host") or "", status=d.get("status", "queued"),
        stopped_reason=d.get("stopped_reason"), total=len(d.get("case_uids") or []), done=sum(counts.values()),
        counts=counts, workers=(d.get("options") or {}).get("workers", 1), rerecord=bool((d.get("options") or {}).get("rerecord")),
        current=d.get("current") or {}, human=human, stop_requested=bool((d.get("control") or {}).get("stop")),
        created_at=utc(d.get("created_at")), started_at=utc(d.get("started_at")), finished_at=utc(d.get("finished_at")),
    )


@router.post("/runs/{run_id}/executions", status_code=201, response_model=ExecutionOut)
def create_execution(run_id: str, body: ExecutionCreate, store: ApiStore = Depends(get_store),
                     settings: ApiSettings = Depends(get_settings)) -> ExecutionOut:
    run = run_or_404(store, run_id)
    check_job_limit(store, settings)
    q: dict[str, Any] = {"run_id": run_id}
    if body.scope == "plan":
        q["review_status"] = {"$ne": "rejected"}
    elif body.scope == "approved":
        q["review_status"] = "approved"
    elif body.scope == "selected":
        ids = [i for i in (oid(u) for u in body.case_uids) if i]
        if not ids:
            raise HTTPException(status_code=422, detail="Select at least one test case")
        q["_id"] = {"$in": ids}
    docs = list(store.cases.find(q, {"_id": 1, "requires_login": 1, "steps.value": 1}).sort([("created_at", 1), ("id", 1)]))
    if not docs:
        raise HTTPException(status_code=422, detail="No test cases to run" + ({"approved": " - approve some first", "plan": " - every case was removed from the plan"}.get(body.scope, "")))
    needs_login = any(d.get("requires_login") for d in docs)
    # tests of the login page itself type the account too ({{USERNAME}} / {{PASSWORD}}) without "requires_login"
    types_password = any("{{PASSWORD}}" in account_placeholders(s.get("value") for s in d.get("steps") or [])
                         for d in docs)
    has_password = body.password is not None and bool(body.password.get_secret_value())
    encrypted = None
    if needs_login and not run.get("username"):
        raise HTTPException(status_code=422, detail="These tests need a logged-in user, but the run has no test account")
    # Without a test account the tests that type it are not run with empty fields: the executor reports them as
    # "could not run" (no credit), and the other tests of the plan still run.
    if run.get("username") and (needs_login or types_password) and not has_password:
        raise HTTPException(status_code=422, detail="Enter the password of the test account to run these tests")
    if run.get("username") and has_password:
        try:
            encrypted = SecretBox(settings.secret_key).encrypt(body.password.get_secret_value())
        except SecretKeyMissing as exc:
            raise HTTPException(status_code=503, detail=f"Server is not configured: {exc}") from None
    reserved = 0
    if settings.auth_required:
        reserved = len(docs)                   # 1 credit per test case run
        try:
            Credits(store.db, store.workspace_id).reserve(reserved, "test run", f"running {reserved} tests")
        except NotEnoughCredits as exc:
            raise HTTPException(status_code=402, detail=str(exc)) from None
    # The password is stored BEFORE the job becomes visible to the workers. The other way round a worker could
    # take the job in between, find no password, fail every login test - and the password, stored a moment
    # later, would never be deleted.
    new_id = ObjectId()
    eid = str(new_id)
    try:
        if encrypted:
            store.secrets.insert_one({"run_id": eid, "password": encrypted, "workspace_id": store.workspace_id,
                                      "created_at": _now()})
        store.db["executions"].insert_one({
            "_id": new_id,
            "run_id": run_id, "case_uids": [str(d["_id"]) for d in docs], "status": "queued", "counts": {},
            "options": {"rerecord": body.rerecord, "workers": body.workers}, "origin": "api",
            "workspace_id": store.workspace_id, "created_at": _now(),
            **({"credits_reserved": reserved} if reserved else {}),
        })
    except Exception:
        store.secrets.delete_many({"run_id": eid})            # nothing was queued: keep no password ...
        if reserved:                                          # ... and give the credits back
            Credits(store.db, store.workspace_id).grant(reserved, "Returned: the test run could not be queued")
        raise
    return _out(store, _exec_or_404(store, eid))


@router.get("/executions", response_model=list[ExecutionOut])
def list_executions(limit: int = 20, store: ApiStore = Depends(get_store)) -> list[ExecutionOut]:
    docs = store.db["executions"].find(store._ws()).sort("created_at", -1).limit(min(limit, 100))
    return [_out(store, d) for d in docs]


@router.get("/runs/{run_id}/executions", response_model=list[ExecutionOut])
def run_executions(run_id: str, store: ApiStore = Depends(get_store)) -> list[ExecutionOut]:
    run_or_404(store, run_id)
    return [_out(store, d) for d in store.db["executions"].find({"run_id": run_id}).sort("created_at", -1).limit(50)]


@router.get("/executions/{eid}", response_model=ExecutionOut)
def get_execution(eid: str, store: ApiStore = Depends(get_store)) -> ExecutionOut:
    return _out(store, _exec_or_404(store, eid))


def _file_url(eid: str, case_uid: str, path: Optional[str]) -> Optional[str]:
    return f"/api/executions/{eid}/files/{case_uid}/{Path(path).name}" if path else None


@router.get("/executions/{eid}/results")
def results(eid: str, store: ApiStore = Depends(get_store)) -> list[dict]:
    _exec_or_404(store, eid)
    out = []
    for d in store.db["execution_results"].find({"execution_id": eid}).sort("started_at", 1):
        ev = d.get("evidence") or {}
        out.append({
            "case_uid": d["case_uid"], "case_id": d["case_id"], "title": d["title"], "expected": d["expected"],
            "status": d["status"], "mode": d["mode"], "reason": d.get("reason", ""), "actual": d.get("actual", ""),
            "cause": d.get("cause"), "fix": d.get("fix") or "",      # where the report says to fix it
            "evidence_deleted": bool(d.get("evidence_deleted")),     # video / trace / screenshots removed after the retention time
            "duration_s": d.get("duration_s", 0), "llm_calls": d.get("llm_calls", 0), "timings": d.get("timings") or {},
            "started_at": utc(d.get("started_at")),
            "checks": [{"text": _describe(a["assertion"]), "passed": a["passed"], "actual": a.get("actual", "")}
                       for a in d.get("assertions") or []],
            "steps": [{"text": _step_text(s["step"]), "ok": s["ok"], "error": s.get("error"),
                       "screenshot": _file_url(eid, d["case_uid"], s.get("screenshot"))} for s in d.get("steps") or []],
            "final_screenshot": _file_url(eid, d["case_uid"], ev.get("final_screenshot")),
            "video": _file_url(eid, d["case_uid"], ev.get("video")),
            "trace": _file_url(eid, d["case_uid"], ev.get("trace")),
        })
    return out


def _describe(a: dict) -> str:
    from executor.models import Assertion
    try:
        return Assertion.model_validate(a).describe()
    except Exception:
        return str(a.get("type"))


def _step_text(s: dict) -> str:
    from executor.models import RecordedStep
    try:
        return RecordedStep.model_validate(s).describe()
    except Exception:
        return str(s.get("action"))


@router.get("/executions/{eid}/files/{case_uid}/{name}")
def evidence_file(eid: str, case_uid: str, name: str, store: ApiStore = Depends(get_store)) -> FileResponse:
    _exec_or_404(store, eid)
    d = store.db["execution_results"].find_one({"execution_id": eid, "case_uid": case_uid})
    if not d:
        raise HTTPException(status_code=404, detail="No such result")
    ev = d.get("evidence") or {}
    paths = [ev.get("final_screenshot"), ev.get("video"), ev.get("trace")] + [s.get("screenshot") for s in d.get("steps") or []]
    match = next((p for p in paths if p and Path(p).name == name), None)
    if not match:
        raise HTTPException(status_code=404, detail="No such file")
    p = Path(match).resolve()
    if not p.is_file() or EVIDENCE_ROOT.resolve() not in p.parents:
        raise HTTPException(status_code=404, detail="File not available")
    media = {".jpg": "image/jpeg", ".png": "image/png", ".webm": "video/webm", ".zip": "application/zip"}.get(p.suffix, "application/octet-stream")
    headers = {"Content-Disposition": f'attachment; filename="{d["case_id"]}_{p.name}"'} if p.suffix == ".zip" else {}
    return FileResponse(p, media_type=media, headers=headers)


def _evidence_path(path: Optional[str]) -> Optional[str]:
    """A stored evidence path, only if it is a file inside the evidence folder."""
    if not path:
        return None
    p = Path(path).resolve()
    return str(p) if p.is_file() and EVIDENCE_ROOT.resolve() in p.parents else None


@router.get("/executions/{eid}/report")
def report(eid: str, store: ApiStore = Depends(get_store)) -> dict:
    from api.services.report import build_report
    ex = _exec_or_404(store, eid)
    r = build_report(store.db, ex, lambda uid, path: _file_url(eid, uid, path))
    for k in ("created_at", "started_at", "finished_at"):
        r[k] = utc(r[k])
    return r


@router.get("/executions/{eid}/report.pdf")
def report_pdf(eid: str, store: ApiStore = Depends(get_store)) -> Response:
    from api.services.report import build_report
    from api.services.report_pdf import render_pdf
    ex = _exec_or_404(store, eid)
    r = build_report(store.db, ex, lambda uid, path: _evidence_path(path))
    try:
        pdf = render_pdf(r)
    except Exception as exc:   # noqa: BLE001 - Chromium missing or crashed: say so instead of a 500 page
        raise HTTPException(status_code=503, detail=f"The PDF could not be made: {type(exc).__name__}") from exc
    day = (r.get("started_at") or r.get("created_at") or _now()).strftime("%Y-%m-%d")
    host = "".join(ch if ch.isalnum() or ch in "-." else "-" for ch in (r.get("host") or "site"))
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="proofrun-report-{host}-{day}.pdf"'})


@router.get("/executions/{eid}/events")
async def execution_events(eid: str, request: Request, after: Optional[int] = None,
                           store: ApiStore = Depends(get_store)) -> StreamingResponse:
    await anyio.to_thread.run_sync(_exec_or_404, store, eid)
    return event_stream(store, eid, request, after)


@router.post("/executions/{eid}/stop", status_code=202, response_model=ExecutionOut)
def stop_execution(eid: str, store: ApiStore = Depends(get_store)) -> ExecutionOut:
    d = _exec_or_404(store, eid)
    coll = store.db["executions"]
    if coll.update_one({"_id": d["_id"], "status": "queued"},
                       {"$set": {"status": "stopped", "stopped_reason": "stopped_by_user", "finished_at": _now()}}).modified_count:
        store.secrets.delete_many({"run_id": eid})
        ev = EventLog(store.db["run_events"], eid, d.get("workspace_id") or store.workspace_id)
        ev.emit("done", status="stopped", stopped_reason="stopped_by_user")
    elif not coll.update_one({"_id": d["_id"], "status": {"$in": ACTIVE}},
                             {"$set": {"control.stop": True, "status": "stopping"}}).matched_count:
        raise HTTPException(status_code=409, detail="This execution is not running")
    return _out(store, _exec_or_404(store, eid))


def _human(store: ApiStore, eid: str, action: str) -> ExecutionOut:
    d = _exec_or_404(store, eid)
    if not store.db["executions"].update_one({"_id": d["_id"], "status": "waiting_human", "human": {"$ne": None}},
                                             {"$set": {"control.human_action": action}}).matched_count:
        raise HTTPException(status_code=409, detail="No human step is waiting")
    return _out(store, _exec_or_404(store, eid))


@router.post("/executions/{eid}/human-continue", status_code=202, response_model=ExecutionOut)
def human_continue(eid: str, store: ApiStore = Depends(get_store)) -> ExecutionOut:
    return _human(store, eid, "continue")


@router.post("/executions/{eid}/human-skip", status_code=202, response_model=ExecutionOut)
def human_skip(eid: str, store: ApiStore = Depends(get_store)) -> ExecutionOut:
    return _human(store, eid, "skip")
