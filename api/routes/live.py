"""api/routes/live.py - live view of the agent's browser inside the web app.

GET  /api/live/{key}/stream   MJPEG stream (an <img> shows it as live video)
GET  /api/live/{key}/frame.jpg the newest picture
POST /api/live/{key}/input    click / type / key / scroll - only while the agent waits for a person
                              (OTP, captcha); at any other time the agent alone drives the browser
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Literal, Optional

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from api.deps import get_store
from api.services import live
from api.services.run_store import ApiStore, oid

router = APIRouter(prefix="/api/live", tags=["live view"])
ACTIVE = {"queued", "running", "waiting_human", "stopping"}


def _owner(store: ApiStore, key: str) -> dict:
    """The run or execution this live key belongs to (and is visible in this workspace)."""
    if not live.KEY_RE.match(key):
        raise HTTPException(status_code=404, detail="Unknown live view")
    kind, ident = key.split("-")[0], key.split("-")[1]
    if kind == "run":
        doc = store.get_run_ws(ident)
    else:
        _id = oid(ident)
        doc = store.db["executions"].find_one({"_id": _id, **store._ws()}) if _id else None
    if not doc:
        raise HTTPException(status_code=404, detail="Unknown live view")
    return doc


@router.get("/{key}/frame.jpg")
def frame(key: str, request: Request, store: ApiStore = Depends(get_store)) -> Response:
    """The newest picture. The web app asks a few times a second with If-None-Match: an unchanged picture is a
    tiny 304. Short requests never hold a connection open (a browser allows only 6 per site)."""
    _owner(store, key)
    path = live.frame_path(key)
    try:
        st = path.stat()
        etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
    except OSError:
        etag = None
    headers = {"Cache-Control": "no-store"}
    if etag and request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={**headers, "ETag": etag})
    data = live.read_frame(path)
    if not data:
        raise HTTPException(status_code=404, detail="No picture yet")
    if etag:
        headers["ETag"] = etag
    return Response(content=data, media_type="image/jpeg", headers=headers)


@router.get("/{key}/stream")
async def stream(key: str, request: Request, store: ApiStore = Depends(get_store)) -> StreamingResponse:
    await anyio.to_thread.run_sync(_owner, store, key)
    path = live.frame_path(key)

    async def gen():
        last, idle = 0.0, 0.0
        while not await request.is_disconnected():
            try:
                m = path.stat().st_mtime
            except OSError:                # missing, or being replaced right now (Windows)
                m = 0.0
            data = None
            if m and m != last:
                data = await anyio.to_thread.run_sync(live.read_frame, path)
            if data:                       # a failed read is retried on the next tick; the stream never dies
                last, idle = m, 0.0
                yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(data)).encode()
                       + b"\r\n\r\n" + data + b"\r\n")
            else:
                idle += 0.15
                if idle > 1800:            # nothing new for 30 minutes
                    return
            await asyncio.sleep(0.15)

    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


class LiveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["click", "type", "key", "scroll"]
    x: Optional[float] = Field(None, ge=0, le=1)
    y: Optional[float] = Field(None, ge=0, le=1)
    text: Optional[str] = Field(None, max_length=500)
    key: Optional[str] = Field(None, max_length=20)
    dy: Optional[float] = Field(None, ge=-3000, le=3000)


@router.post("/{key}/input", status_code=202)
def send_input(key: str, body: LiveInput, store: ApiStore = Depends(get_store)) -> dict:
    doc = _owner(store, key)
    if doc.get("status") != "waiting_human" or not doc.get("human"):
        raise HTTPException(status_code=409, detail="The agent is not waiting for you right now")
    if body.type == "click" and (body.x is None or body.y is None):
        raise HTTPException(status_code=422, detail="click needs x and y")
    if body.type == "key" and body.key not in live.SPECIAL_KEYS:
        raise HTTPException(status_code=422, detail="unsupported key")
    store.db["live_inputs"].insert_one({**body.model_dump(), "live_key": key, "done": False,
                                        "workspace_id": store.workspace_id, "created_at": datetime.now(timezone.utc)})
    return {"queued": True}
