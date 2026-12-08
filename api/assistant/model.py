"""api/assistant/model.py - one chat-completion call with tools (OpenAI-compatible, DeepSeek by default).

The agent only needs `complete(messages, tools) -> Reply`, so tests plug in a scripted fake.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional, Protocol


class AssistantUnavailable(RuntimeError):
    """No LLM key configured, or the provider failed."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class Reply:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


class ChatModel(Protocol):
    def complete(self, messages: list[dict], tools: list[dict]) -> Reply: ...


def _parse_args(raw: Optional[str]) -> dict[str, Any]:
    try:
        val = json.loads(raw or "{}")
        return val if isinstance(val, dict) else {}
    except json.JSONDecodeError:
        return {}


# Some models (DeepSeek) now and then write their tool calls into the reply TEXT in their own markup instead of
# the tool_calls field:  <｜DSML｜invoke name="list_tests"> <｜DSML｜parameter name="run_id" string="true">..</..>
# Those are read back as real tool calls, and the markup never reaches the person.
_BAR = r"[|\uff5c]+"
_INVOKE_RE = re.compile(rf"<{_BAR}\s*DSML\s*{_BAR}\s*invoke\s+name=\"([^\"]+)\"\s*>(.*?)</{_BAR}\s*DSML\s*{_BAR}\s*invoke\s*>", re.S)
_PARAM_RE = re.compile(rf"<{_BAR}\s*DSML\s*{_BAR}\s*parameter\s+name=\"([^\"]+)\"(?:\s+string=\"(true|false)\")?\s*>(.*?)"
                       rf"</{_BAR}\s*DSML\s*{_BAR}\s*parameter\s*>", re.S)
_MARKUP_RE = re.compile(rf"<{_BAR}\s*DSML\s*{_BAR}.*", re.S)
UNREADABLE = "I could not finish that. Please ask again, a bit more specifically."


def _param_value(raw: str, is_string: Optional[str]) -> Any:
    raw = raw.strip()
    if is_string == "true":
        return raw
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def text_tool_calls(content: str) -> tuple[str, list[ToolCall]]:
    """Tool calls written as text (DSML markup) -> (the text without them, the calls)."""
    if not content or "DSML" not in content:
        return content, []
    calls = [ToolCall(id=f"call_{uuid.uuid4().hex[:12]}", name=name,
                      arguments={k: _param_value(v, st) for k, st, v in _PARAM_RE.findall(body)})
             for i, (name, body) in enumerate(_INVOKE_RE.findall(content))]
    rest = _MARKUP_RE.sub("", _INVOKE_RE.sub("", content)).strip()
    return rest, calls


class OpenAIChatModel:
    """Uses the same provider settings as Phase 1 (DEEPSEEK_* in .env); thinking off for fast tool calls."""

    def __init__(self, model: Optional[str] = None) -> None:
        from openai import OpenAI          # imported here so tests do not need the provider settings
        from config import load_llm_settings

        s = load_llm_settings()
        if not s.api_key:
            raise AssistantUnavailable("The assistant needs DEEPSEEK_API_KEY in .env.")
        self.model = model or os.getenv("ASSISTANT_MODEL") or s.light_model or s.main_model
        self._client = OpenAI(api_key=s.api_key, base_url=s.base_url, timeout=min(s.timeout_s, 90), max_retries=1)

    def complete(self, messages: list[dict], tools: list[dict]) -> Reply:
        try:
            resp = self._client.chat.completions.create(
                model=self.model, messages=messages, tools=tools, temperature=0.2,
                extra_body={"thinking": {"type": "disabled"}},
            )
        except Exception as exc:
            raise AssistantUnavailable(f"The AI provider did not answer ({type(exc).__name__}). Try again.") from exc
        msg = resp.choices[0].message
        calls = [ToolCall(id=c.id, name=c.function.name, arguments=_parse_args(c.function.arguments))
                 for c in (msg.tool_calls or [])]
        content, text_calls = text_tool_calls((msg.content or "").strip())
        if not calls and text_calls and tools:
            calls = text_calls
        elif text_calls or "DSML" in (msg.content or ""):
            content = content or UNREADABLE       # markup with no tools to call: never shown as an answer
        return Reply(content=content, tool_calls=calls)
