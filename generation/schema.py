"""generation/schema.py - the test case format (see the format agreed in chat).

Human part  : title, type, priority, preconditions, steps, expected_result
Machine part: steps[].locator / checks[] -> lets Phase 2 run without an LLM
Trust part  : source + confidence + needs_review

Element references ("e3") come from the page snapshot; the generator copies the
element's locator candidates into each step/check so the test case stays runnable
after the snapshot is gone.
"""
from __future__ import annotations

import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

Action = Literal["navigate", "fill", "clear", "click", "select_option", "check", "uncheck", "press"]   # clear: empty a pre-filled field
CheckName = Literal[
    "url_unchanged", "url_changed", "url_contains", "element_visible", "element_not_visible",
    "element_disabled", "element_enabled", "text_visible", "message_visible", "attribute_equals",
    "page_changed",   # something new is shown (another page, a form, a dialog or a message): where it goes is unknown
    "suggestions_visible",   # the suggestion list of an autocomplete field is open (target: the field)
]
CaseType = Literal["positive", "negative", "validation", "ui", "navigation"]
Priority = Literal["high", "medium", "low"]
Source = Literal["dom_fact", "observed", "convention", "business_doc", "assumed"]
Confidence = Literal["high", "medium", "low"]

ACTIONS_NEED_TARGET = {"fill", "clear", "click", "select_option", "check", "uncheck"}
ACTIONS_NEED_VALUE = {"navigate", "fill", "select_option", "press"}
CHECKS_NEED_TARGET = {
    "element_visible", "element_not_visible", "element_disabled", "element_enabled", "attribute_equals",
}
CHECKS_NEED_VALUE = {"url_contains", "text_visible", "attribute_equals"}


_REPEAT_RE = re.compile(r"^\{\{REPEAT:(.{1,10}?):(\d{1,5})\}\}$")


def repeat_parts(value: Optional[str]) -> Optional[tuple[str, int]]:
    """'{{REPEAT:a:31}}' -> ('a', 31): a long input value written compactly (the runner expands it)."""
    m = _REPEAT_RE.match(value or "")
    return (m.group(1), int(m.group(2))) if m else None


def _norm_enum(v: Any) -> Any:
    return v.strip().lower().replace(" ", "_").replace("-", "_") if isinstance(v, str) else v


def _to_str(v: Any) -> Any:
    return v if v is None or isinstance(v, str) else str(v)


class Step(BaseModel):
    model_config = ConfigDict(extra="ignore")
    n: int = 0
    action: Action
    target: Optional[str] = None
    value: Optional[str] = None
    target_label: Optional[str] = None      # filled by generator, e.g. "the 'Username' field"
    locator: Optional[dict[str, Any]] = None  # filled by generator from the snapshot
    pick_suggestion: bool = False           # set by the generator for autocomplete fields
    skip_suggestion: bool = False           # negative test on an autocomplete field: type, but choose nothing

    _v_action = field_validator("action", mode="before")(_norm_enum)
    _v_value = field_validator("value", mode="before")(_to_str)

    def to_text(self) -> str:
        t = self.target_label or self.target or "the element"
        if self.action == "navigate":
            return f"Navigate to {self.value}"
        if self.action == "fill":
            rp = repeat_parts(self.value)
            if rp:
                return f"Enter {rp[1]} characters ('{rp[0]}' repeated {rp[1]} times) in {t}"
            if self.skip_suggestion:
                return f"Type '{self.value}' in {t} without choosing a suggestion"
            if self.pick_suggestion:
                return f"Type '{self.value}' in {t} and choose the first suggestion from the list"
            return f"Enter '{self.value}' in {t}"
        if self.action == "clear":
            return f"Clear {t}"
        if self.action == "click":
            return f"Click {t}"
        if self.action == "select_option":
            return f"Select '{self.value}' in {t}"
        if self.action == "check":
            return f"Check {t}"
        if self.action == "uncheck":
            return f"Uncheck {t}"
        return f"Press '{self.value}'" + (f" on {t}" if self.target else "")


class Check(BaseModel):
    model_config = ConfigDict(extra="ignore")
    check: CheckName
    target: Optional[str] = None
    value: Optional[str] = None
    attribute: Optional[str] = None
    target_label: Optional[str] = None
    locator: Optional[dict[str, Any]] = None

    _v_check = field_validator("check", mode="before")(_norm_enum)
    _v_value = field_validator("value", mode="before")(_to_str)


class GeneratedTestCase(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = ""
    title: str
    type: CaseType
    priority: Priority = "medium"
    preconditions: list[str] = Field(default_factory=list)
    steps: list[Step]
    expected_result: str
    checks: list[Check] = Field(default_factory=list)
    source: Source = "assumed"
    confidence: Confidence = "low"
    needs_review: bool = False
    # filled by the generator, never by the LLM
    requires_login: bool = False
    page_url: Optional[str] = None
    page_key: Optional[str] = None
    page_name: Optional[str] = None

    _v_enums = field_validator("type", "priority", "source", "confidence", mode="before")(_norm_enum)

    def steps_text(self) -> str:
        return "\n".join(f"{s.n}. {s.to_text()}" for s in self.steps)