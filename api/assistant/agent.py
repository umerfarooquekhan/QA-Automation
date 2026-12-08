"""api/assistant/agent.py - one user turn: model <-> tools loop, and chat threads in Mongo.

A thread stores what the user sees: messages (user / assistant text) and the proposal cards. The model's
tool transcript is not stored; earlier turns go back to the model as text plus a note per proposal card.
"""
from __future__ import annotations

import json
from typing import Any, Optional

from bson import ObjectId
from pymongo import DESCENDING

from api.assistant.model import ChatModel
from api.assistant.prompt import SYSTEM, context_note
from api.assistant.tools import TOOL_SPECS, ToolBox
from api.services.run_store import ApiStore, now, oid

MAX_ROUNDS = 6              # tool rounds per user turn
HISTORY_MESSAGES = 16       # earlier messages sent back to the model
MAX_TOOL_JSON = 12_000      # characters of one tool result sent to the model
MAX_USER_TEXT = 4000


class ThreadStore:
    def __init__(self, store: ApiStore) -> None:
        self.coll = store.db["assistant_threads"]
        self.ws = store.workspace_id

    def ensure_indexes(self) -> None:
        self.coll.create_index([("workspace_id", 1), ("updated_at", DESCENDING)])

    def latest(self) -> Optional[dict]:
        return self.coll.find_one({"workspace_id": self.ws}, sort=[("updated_at", DESCENDING)])

    def get(self, thread_id: str) -> Optional[dict]:
        _id = oid(thread_id)
        return self.coll.find_one({"_id": _id, "workspace_id": self.ws}) if _id else None

    def create(self) -> dict:
        doc = {"workspace_id": self.ws, "messages": [], "created_at": now(), "updated_at": now()}
        doc["_id"] = self.coll.insert_one(doc).inserted_id
        return doc

    def append(self, thread: dict, *messages: dict) -> None:
        self.coll.update_one({"_id": thread["_id"]}, {"$push": {"messages": {"$each": list(messages)}},
                                                     "$set": {"updated_at": now()}})
        thread["messages"].extend(messages)

    def find_proposal(self, pid: str) -> tuple[Optional[dict], Optional[dict]]:
        thread = self.coll.find_one({"workspace_id": self.ws, "messages.proposals.id": pid})
        if not thread:
            return None, None
        for m in thread["messages"]:
            for p in m.get("proposals") or []:
                if p["id"] == pid:
                    return thread, p
        return None, None

    def set_proposal(self, thread: dict, pid: str, **fields: Any) -> None:
        for m in thread["messages"]:
            for p in m.get("proposals") or []:
                if p["id"] == pid:
                    p.update(fields)
        self.coll.update_one({"_id": thread["_id"]}, {"$set": {"messages": thread["messages"], "updated_at": now()}})


def _history(thread: dict) -> list[dict]:
    out: list[dict] = []
    for m in thread["messages"][-HISTORY_MESSAGES:]:
        text = m.get("text") or ""
        for p in m.get("proposals") or []:
            text += f"\n[card {p['id']}: {p['title']} - {p.get('status', 'pending')}]"
        if text.strip():
            out.append({"role": m["role"], "content": text.strip()})
    return out


def _dump(result: Any) -> str:
    s = json.dumps(result, ensure_ascii=False, default=str)
    return s if len(s) <= MAX_TOOL_JSON else s[:MAX_TOOL_JSON] + ' ..."(cut)"'


def run_turn(store: ApiStore, threads: ThreadStore, model: ChatModel, thread: dict, text: str,
             context: Optional[dict[str, Any]] = None) -> dict:
    """Add the user's message, let the model use tools, store and return the assistant's message."""
    text = text.strip()[:MAX_USER_TEXT]
    history = _history(thread)
    user_msg = {"id": str(ObjectId()), "role": "user", "text": text, "at": now()}
    threads.append(thread, user_msg)

    system = SYSTEM
    note = context_note(context or {})
    if note:
        system += "\n" + note
    messages: list[dict] = [{"role": "system", "content": system}, *history, {"role": "user", "content": text}]
    box = ToolBox(store)
    answer = ""
    tools_used: list[str] = []
    for round_no in range(MAX_ROUNDS + 1):
        reply = model.complete(messages, TOOL_SPECS if round_no < MAX_ROUNDS else [])
        if not reply.tool_calls:
            answer = reply.content
            break
        messages.append({"role": "assistant", "content": reply.content or "", "tool_calls": [
            {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
            for c in reply.tool_calls]})
        for c in reply.tool_calls:
            tools_used.append(c.name)
            messages.append({"role": "tool", "tool_call_id": c.id, "content": _dump(box.call(c.name, c.arguments))})
    if not answer:
        answer = "I could not finish that. Please ask again, a bit more specifically." if not box.proposals else ""
    bot_msg = {"id": str(ObjectId()), "role": "assistant", "text": answer, "proposals": box.proposals,
               "tools": tools_used, "at": now()}
    threads.append(thread, bot_msg)
    return bot_msg
