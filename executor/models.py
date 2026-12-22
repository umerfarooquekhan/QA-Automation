"""executor/models.py - what the executor reads, records and reports.

ExecCase    the simple form of a generated test case that the executor works from (no locators, no checks)
Recording   what the first (AI) run learned: concrete steps + proven assertions; replayed without AI
CaseResult  the outcome of one test, with the evidence behind it
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

StepAction = Literal["navigate", "fill", "click", "select_option", "check", "uncheck", "press"]
AssertionType = Literal[
    "url_path_equals", "url_contains", "url_unchanged",
    "text_visible", "text_not_visible",
    "element_visible", "element_not_visible", "element_text_contains",
    "element_enabled", "element_disabled", "element_value_equals", "element_type_equals", "element_text_equals",
    "link_href_contains", "new_tab_opened", "file_downloaded", "dialog_shown",
]
Status = Literal["passed", "failed", "needs_review", "error", "blocked"]
Mode = Literal["ai", "replay", "healed"]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ExecCase(BaseModel):
    """One test case as the executor sees it: intent in plain words."""
    uid: str
    id: str
    title: str
    start_url: str
    requires_login: bool = False
    preconditions: list[str] = Field(default_factory=list)
    how: list[str] = Field(default_factory=list)       # human steps, placeholders kept ({{PASSWORD}})
    expected: str
    run_id: Optional[str] = None

    def fingerprint(self) -> str:
        """Changes when the meaning of the case changes -> an old recording must not be replayed."""
        import hashlib
        raw = "\n".join([self.title, self.start_url, str(self.requires_login), *self.preconditions, *self.how, self.expected])
        return hashlib.sha256(raw.encode()).hexdigest()[:16]


class RecordedStep(BaseModel):
    action: StepAction
    locator: Optional[dict[str, Any]] = None
    element: str = ""                 # human description, e.g. "button 'Login'"
    value: Optional[str] = None       # placeholders kept, never the real password

    def describe(self) -> str:
        v = f" = {self.value!r}" if self.value is not None and self.action != "click" else ""
        if self.action == "navigate":
            return f"navigate to {self.value}"
        return f"{self.action} {self.element}{v}".strip()


class Assertion(BaseModel):
    type: AssertionType
    value: Optional[str] = None
    locator: Optional[dict[str, Any]] = None
    element: Optional[str] = None     # human description of the element
    why: str = ""                     # which part of the expected result it proves

    def describe(self) -> str:
        el = self.element or "the element"
        return {
            "url_path_equals": f"URL path is {self.value!r}",
            "url_contains": f"URL contains {self.value!r}",
            "url_unchanged": "URL did not change",
            "text_visible": f"text {self.value!r} is visible",
            "text_not_visible": f"text {self.value!r} is not visible",
            "element_visible": f"{el} is visible",
            "element_not_visible": f"{el} is not visible",
            "element_text_contains": f"{el} shows {self.value!r}",
            "element_enabled": f"{el} is enabled",
            "element_disabled": f"{el} is disabled",
            "element_value_equals": f"{el} has value {self.value!r}",
            "element_type_equals": f"{el} is of type {self.value!r}",
            "element_text_equals": f"{el} shows exactly {self.value!r}",
            "link_href_contains": f"{el} links to an address containing {self.value!r}",
            "new_tab_opened": f"a new tab opened" + (f" with {self.value!r} in its address" if self.value else ""),
            "file_downloaded": f"a file was downloaded" + (f" ({self.value!r})" if self.value else ""),
            "dialog_shown": "a browser dialog was shown" + (f" with the text {self.value!r}" if self.value else ""),
        }[self.type]


class AssertionResult(BaseModel):
    assertion: Assertion
    passed: bool
    actual: str = ""


class Recording(BaseModel):
    case_uid: str
    fingerprint: str
    steps: list[RecordedStep]
    assertions: list[Assertion]       # empty = not proven yet (the next run records again)
    source: Literal["ai", "healed"] = "ai"
    created_at: datetime = Field(default_factory=utcnow)


class StepLog(BaseModel):
    step: RecordedStep
    ok: bool
    error: Optional[str] = None
    screenshot: Optional[str] = None


class CaseResult(BaseModel):
    case_uid: str
    case_id: str
    title: str
    expected: str
    status: Status
    mode: Mode
    reason: str = ""                  # why this status, in plain words
    actual: str = ""                  # what the app actually did (from evidence)
    cause: Optional[Literal["app", "test", "setup", "unclear"]] = None   # where to fix a result that did not pass
    fix: str = ""                     # one plain sentence: what to change so the test passes
    steps: list[StepLog] = Field(default_factory=list)
    assertions: list[AssertionResult] = Field(default_factory=list)
    evidence: dict[str, Optional[str]] = Field(default_factory=dict)   # trace, video, final_screenshot
    duration_s: float = 0.0
    timings: dict[str, float] = Field(default_factory=dict)   # seconds per phase: browser, ai_steps, actions, judge
    llm_calls: int = 0
    started_at: datetime = Field(default_factory=utcnow)
