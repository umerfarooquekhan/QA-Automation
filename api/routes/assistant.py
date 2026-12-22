"""api/routes/assistant.py - the in-app assistant chat.

GET  /api/assistant/thread                 latest chat (or an empty one)
POST /api/assistant/thread                 start a new chat
POST /api/assistant/messages               send a message, get the assistant's answer (with proposal cards)
POST /api/assistant/proposals/{id}/apply   do what a card proposes
POST /api/assistant/proposals/{id}/dismiss
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from api.assistant.agent import ThreadStore, run_turn
from api.assistant.model import AssistantUnavailable, ChatModel, OpenAIChatModel
from api.assistant.tools import ToolError, apply_proposal
from api.deps import get_store
from api.services import ratelimit
from api.services.run_store import ApiStore
from api.services.serialize import utc

router = APIRouter(prefix="/api/assistant", tags=["assistant"])


class Proposal(BaseModel):
    id: str
    kind: Literal["edit_expected", "plan_change", "new_test", "run"]
    title: str
    summary: str = ""
    run_id: str
    payload: dict[str, Any]
    status: Literal["pending", "applied", "dismissed", "failed"] = "pending"
    result: Optional[str] = None


class Message(BaseModel):
    id: str
    role: Literal["user", "assistant"]
    text: str
    proposals: list[Proposal] = Field(default_factory=list)
    at: Optional[datetime]


class Thread(BaseModel):
    id: Optional[str]
    messages: list[Message]
    available: bool


class Context(BaseModel):
    model_config = ConfigDict(extra="ignore")
    page: Optional[str] = Field(None, max_length=200)
    run_id: Optional[str] = Field(None, max_length=40)
    execution_id: Optional[str] = Field(None, max_length=40)
    case_uid: Optional[str] = Field(None, max_length=40)


class SendBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    thread_id: Optional[str] = Field(None, max_length=40)
    text: str = Field(min_length=1, max_length=4000)
    context: Context = Field(default_factory=Context)


class ApplyResult(BaseModel):
    proposal: Proposal
    message: str
    case_uid: Optional[str] = None
    open_run_dialog: Optional[dict[str, Any]] = None


def _threads(store: ApiStore) -> ThreadStore:
    t = ThreadStore(store)
    t.ensure_indexes()
    return t


def _model(request: Request) -> ChatModel:
    factory = getattr(request.app.state, "assistant_model", None)
    try:
        return factory() if factory else OpenAIChatModel()
    except AssistantUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _available(request: Request) -> bool:
    if getattr(request.app.state, "assistant_model", None):
        return True
    from config import load_llm_settings
    return bool(load_llm_settings().api_key)


def _msg(m: dict) -> Message:
    return Message(id=m["id"], role=m["role"], text=m.get("text", ""), at=utc(m.get("at")),
                   proposals=[Proposal(**p) for p in m.get("proposals") or []])


def _thread_out(doc: Optional[dict], request: Request) -> Thread:
    return Thread(id=str(doc["_id"]) if doc else None, messages=[_msg(m) for m in (doc or {}).get("messages", [])],
                  available=_available(request))


@router.get("/thread", response_model=Thread)
def latest_thread(request: Request, store: ApiStore = Depends(get_store)) -> Thread:
    return _thread_out(_threads(store).latest(), request)


@router.post("/thread", response_model=Thread, status_code=201)
def new_thread(request: Request, store: ApiStore = Depends(get_store)) -> Thread:
    return _thread_out(_threads(store).create(), request)


@router.post("/messages", response_model=Message)
def send(body: SendBody, request: Request, store: ApiStore = Depends(get_store)) -> Message:
    model = _model(request)
    # every message costs AI calls and no credits: a limit per workspace keeps one account from running up the bill
    limit = request.app.state.settings.assistant_hourly_limit
    if not ratelimit.take(store.db, f"assistant:{store.workspace_id}", limit, 3600):
        raise HTTPException(status_code=429, detail="You have sent a lot of messages in the last hour. Try again a little later.")
    threads = _threads(store)
    thread = threads.get(body.thread_id) if body.thread_id else threads.latest()
    if body.thread_id and not thread:
        raise HTTPException(status_code=404, detail="Chat not found")
    thread = thread or threads.create()
    try:
        msg = run_turn(store, threads, model, thread, body.text, body.context.model_dump())
    except AssistantUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return _msg(msg)


def _proposal_or_404(threads: ThreadStore, pid: str) -> tuple[dict, dict]:
    thread, p = threads.find_proposal(pid)
    if not p:
        raise HTTPException(status_code=404, detail="Card not found")
    if p.get("status") not in ("pending", "failed"):
        raise HTTPException(status_code=409, detail=f"This card was already {p.get('status')}.")
    return thread, p


@router.post("/proposals/{pid}/apply", response_model=ApplyResult)
def apply(pid: str, store: ApiStore = Depends(get_store)) -> ApplyResult:
    threads = _threads(store)
    thread, p = _proposal_or_404(threads, pid)
    try:
        out = apply_proposal(store, p)
    except ToolError as exc:
        threads.set_proposal(thread, pid, status="failed", result=str(exc))
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    threads.set_proposal(thread, pid, status="applied", result=out["message"])
    p.update(status="applied", result=out["message"])
    return ApplyResult(proposal=Proposal(**p), **out)


@router.post("/proposals/{pid}/dismiss", response_model=Proposal)
def dismiss(pid: str, store: ApiStore = Depends(get_store)) -> Proposal:
    threads = _threads(store)
    thread, p = _proposal_or_404(threads, pid)
    threads.set_proposal(thread, pid, status="dismissed")
    p["status"] = "dismissed"
    return Proposal(**p)
