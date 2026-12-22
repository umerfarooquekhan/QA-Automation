"""api/schemas.py - request/response models of API v1."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

Environment = Literal["test", "staging", "development"]
RunStatus = Literal["queued", "running", "waiting_human", "stopping", "completed", "stopped"]
ReviewStatus = Literal["pending", "approved", "rejected"]
Tab = Literal["all", "plan", "guessed", "removed", "needs_review", "ready", "approved", "rejected"]


# ------------------------------------------------------------------ runs (in)
class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_pages: int = Field(30, ge=1, le=500)
    max_depth: int = Field(3, ge=1, le=10)
    max_public: int = Field(8, ge=0, le=50)


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid")
    use_vision: bool = True
    explore_public_pages: bool = True
    click_discovery: bool = True


class RunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=8, max_length=2000)
    environment: str
    staging_confirmed: bool
    username: Optional[str] = Field(None, max_length=200)
    password: Optional[SecretStr] = None
    business_context: str = Field("", max_length=20000)
    never_touch: list[str] = Field(default_factory=list, max_length=30)
    limits: Limits = Field(default_factory=Limits)
    options: Options = Field(default_factory=Options)

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip()
        parts = urlsplit(v)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("must be an http(s) URL")
        return v

    @field_validator("environment")
    @classmethod
    def _env(cls, v: str) -> str:
        v = v.strip().lower()
        if v == "production":
            raise ValueError("production is blocked: the agent fills forms and clicks buttons, so it only runs on test data")
        if v not in ("test", "staging", "development"):
            raise ValueError("must be one of: test, staging, development")
        return v

    @field_validator("staging_confirmed")
    @classmethod
    def _confirmed(cls, v: bool) -> bool:
        if not v:
            raise ValueError("confirm that this is a test/staging environment")
        return v

    @field_validator("never_touch")
    @classmethod
    def _words(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for w in v:
            w = " ".join(w.split())[:60]
            if w and w.lower() not in {o.lower() for o in out}:
                out.append(w)
        return out

    @model_validator(mode="after")
    def _creds(self) -> "RunCreate":
        user = (self.username or "").strip()
        pw = self.password.get_secret_value() if self.password else ""
        if len(pw) > 500:
            raise ValueError("password is too long")
        if bool(user) != bool(pw):
            raise ValueError("give both username and password, or neither (public pages only)")
        self.username = user or None
        return self


# ------------------------------------------------------------------ runs (out)
class Counters(BaseModel):
    pages_done: int
    pages_by_status: dict[str, int]
    queued: int
    cases: int
    needs_review: int
    in_plan: int = 0        # cases that "Run all" runs (not removed from the plan)
    guessed: int = 0        # in the plan, expected result guessed by the agent (the first run checks it)
    approved: int
    rejected: int
    by_source: dict[str, int]
    llm_calls: int
    tokens: int
    human_handoffs: Optional[int]


class HumanStep(BaseModel):
    kind: str
    url: str
    message: str
    since: Optional[datetime] = None
    timeout_s: Optional[int] = None
    live_key: Optional[str] = None       # the live browser of the test that waits (parallel tests: one per slot)


class RunOut(BaseModel):
    id: str
    url: str
    host: str
    environment: Optional[str]
    username_masked: Optional[str]
    has_password: bool
    status: str
    stopped_reason: Optional[str]
    created_at: Optional[datetime]
    started_at: Optional[datetime]
    finished_at: Optional[datetime]
    limits: dict[str, Any]
    options: dict[str, Any]
    never_touch: list[str]
    has_business_context: bool
    origin: str
    counters: Counters
    human: Optional[HumanStep]
    stop_requested: bool
    has_screenshot: bool
    login_wall: bool = False      # the start page was a login page and no test account was given


class PageOut(BaseModel):
    page_key: Optional[str]
    url: str
    route: Optional[str]
    status: str        # done | now | waiting | queued | skipped | failed | blocked
    page_name: Optional[str]
    n_cases: int
    depth: Optional[int]
    requires_login: Optional[bool]
    reason: Optional[str]


class Estimate(BaseModel):
    max_pages: int
    seconds_per_page: Optional[float]
    estimate_seconds: Optional[int]
    based_on_runs: int


# ------------------------------------------------------------------ cases
class StepOut(BaseModel):
    n: int
    action: str
    text: str


class CheckOut(BaseModel):
    check: str
    text: str


class CaseOut(BaseModel):
    uid: str
    id: str
    run_id: str
    title: str
    type: str
    priority: str
    source: str
    confidence: str
    needs_review: bool
    review_status: ReviewStatus
    expected_result: str                     # the one that counts (edited if the reviewer corrected it)
    original_expected_result: str            # what the agent generated
    edited: bool
    page_url: Optional[str]
    page_key: Optional[str]
    page_name: Optional[str]
    reviewed_at: Optional[datetime]


class CaseDetail(CaseOut):
    preconditions: list[str]
    steps: list[StepOut]
    checks: list[CheckOut]
    requires_login: bool
    why_review: list[str]


class CaseList(BaseModel):
    items: list[CaseOut]
    total: int
    offset: int
    limit: int
    tab_counts: dict[str, int]


class CasePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    review_status: Optional[ReviewStatus] = None
    expected_result: Optional[str] = Field(None, min_length=1, max_length=4000)

    @model_validator(mode="after")
    def _something(self) -> "CasePatch":
        if self.review_status is None and self.expected_result is None:
            raise ValueError("nothing to change")
        return self


class BulkApprove(BaseModel):
    model_config = ConfigDict(extra="forbid")
    uids: Optional[list[str]] = Field(None, max_length=5000)
    all_ready: bool = False

    @model_validator(mode="after")
    def _one(self) -> "BulkApprove":
        if not self.all_ready and not self.uids:
            raise ValueError("give uids or all_ready=true")
        return self


class PlanUpdate(BaseModel):
    """Tick / untick cases in the test plan."""
    model_config = ConfigDict(extra="forbid")
    uids: Optional[list[str]] = Field(None, max_length=5000)
    all: bool = False
    included: bool

    @model_validator(mode="after")
    def _one(self) -> "PlanUpdate":
        if not self.all and not self.uids:
            raise ValueError("give uids or all=true")
        return self


class BulkResult(BaseModel):
    updated: int


# ------------------------------------------------------------------ overview / health
class RunListItem(BaseModel):
    id: str
    host: str
    environment: Optional[str]
    status: str
    stopped_reason: Optional[str]
    created_at: Optional[datetime]
    pages_done: int
    cases: int
    needs_review: int
    in_plan: int = 0


class Overview(BaseModel):
    latest_run: Optional[RunOut]
    recent_runs: list[RunListItem]


class Health(BaseModel):
    """worker_online is for everyone (the app says when runs are queued). The rest describes the server
    itself and is only sent to the operator (see api/deps.is_operator)."""
    worker_online: bool
    mongo: Optional[bool] = None
    llm_key_configured: Optional[bool] = None
    secret_key_configured: Optional[bool] = None
