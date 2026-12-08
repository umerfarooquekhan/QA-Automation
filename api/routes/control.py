"""api/routes/control.py - stop a run, answer a human step, live events (SSE), the human-step screenshot."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse

from api.deps import get_store, run_or_404
from api.routes.runs import _run_out
from api.schemas import RunOut
from api.services.events import TERMINAL_EVENT, EventLog, events_after
from api.services.run_store import ApiStore

router = APIRouter(prefix="/api/runs", tags=["live"])

ACTIVE = ["running", "waiting_human", "stopping"]
SSE_POLL_S = 0.5
SSE_PING_S = 15.0


def _now() -> datetime:
    return datetime.now(timezone.utc)


@router.post("/{run_id}/stop", status_code=202, response_model=RunOut)
def stop_run(run_id: str, store: ApiStore = Depends(get_store)) -> RunOut:
    run = run_or_404(store, run_id)
    # not started yet: cancel it here (the conditional update wins or loses cleanly against the worker's claim)
    res = store.runs.update_one({"_id": run["_id"], "status": "queued"}, {"$set": {
        "status": "stopped", "stopped_reason": "stopped_by_user", "finished_at": _now(), "updated_at": _now()}})
    if res.modified_count:
        store.secrets.delete_many({"run_id": run_id})
        ev = EventLog(store.db["run_events"], run_id, run.get("workspace_id") or store.workspace_id)
        ev.emit("status", status="stopped", stopped_reason="stopped_by_user")
        ev.emit("done", status="stopped", stopped_reason="stopped_by_user")
    else:
        res = store.runs.update_one({"_id": run["_id"], "status": {"$in": ACTIVE}},
                                    {"$set": {"control.stop": True, "status": "stopping", "updated_at": _now()}})
        if not res.matched_count:
            raise HTTPException(status_code=409, detail="This run is not running")
    return _run_out(store, store.get_run_ws(run_id))


def _human_action(store: ApiStore, run_id: str, action: str) -> RunOut:
    run = run_or_404(store, run_id)
    res = store.runs.update_one({"_id": run["_id"], "status": "waiting_human", "human": {"$ne": None}},
                                {"$set": {"control.human_action": action, "updated_at": _now()}})
    if not res.matched_count:
        raise HTTPException(status_code=409, detail="No human step is waiting")
    return _run_out(store, store.get_run_ws(run_id))


@router.post("/{run_id}/human-continue", status_code=202, response_model=RunOut)
def human_continue(run_id: str, store: ApiStore = Depends(get_store)) -> RunOut:
    return _human_action(store, run_id, "continue")


@router.post("/{run_id}/human-skip", status_code=202, response_model=RunOut)
def human_skip(run_id: str, store: ApiStore = Depends(get_store)) -> RunOut:
    return _human_action(store, run_id, "skip")


@router.get("/{run_id}/screenshot")
def screenshot(run_id: str, store: ApiStore = Depends(get_store)) -> FileResponse:
    path = run_or_404(store, run_id).get("screenshot")
    if not path or not Path(path).is_file():
        raise HTTPException(status_code=404, detail="No screenshot for this run")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "no-store"})


def _sse(e: dict) -> str:
    data = json.dumps({"seq": e["seq"], "ts": e["ts"], **e.get("data", {})}, default=str)
    return f"id: {e['seq']}\nevent: {e['type']}\ndata: {data}\n\n"


def event_stream(store: ApiStore, key: str, request: Request, after: Optional[int], *, finished_without_log: Optional[dict] = None):
    """SSE of run_events for a run or an execution. Replays from Last-Event-ID (or ?after=), ends after 'done'."""
    try:
        last = int(request.headers.get("last-event-id") or after or 0)
    except ValueError:
        last = 0
    coll = store.db["run_events"]

    async def stream():
        nonlocal last
        yield "retry: 2000\n\n"
        if finished_without_log is not None:   # e.g. runs started from the CLI have no event log
            yield _sse({"seq": 0, "ts": _now(), "type": TERMINAL_EVENT, "data": finished_without_log})
            return
        quiet = 0.0
        while not await request.is_disconnected():
            batch = await anyio.to_thread.run_sync(events_after, coll, key, last)
            for e in batch:
                last = e["seq"]
                yield _sse(e)
                if e["type"] == TERMINAL_EVENT:
                    return
            if batch:
                quiet = 0.0
                continue
            quiet += SSE_POLL_S
            if quiet >= SSE_PING_S:
                quiet = 0.0
                yield ": ping\n\n"
            await asyncio.sleep(SSE_POLL_S)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/{run_id}/events")
async def run_events(run_id: str, request: Request, after: Optional[int] = None,
                     store: ApiStore = Depends(get_store)) -> StreamingResponse:
    """Server-sent events. Replays from Last-Event-ID (or ?after=) and ends after the 'done' event."""
    run = await anyio.to_thread.run_sync(run_or_404, store, run_id)
    cli_finished = run.get("origin") != "api" and run.get("status") not in ACTIVE + ["queued"]
    return event_stream(store, run_id, request, after,
                        finished_without_log={"status": run.get("status"), "stopped_reason": run.get("stopped_reason")}
                        if cli_finished else None)
