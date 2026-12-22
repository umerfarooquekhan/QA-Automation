"""api/services/serialize.py - Mongo documents -> API models. Passwords never pass through here."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from api.schemas import CaseDetail, CaseOut, CheckOut, Counters, HumanStep, RunListItem, RunOut, StepOut
from generation.schema import GeneratedTestCase
from storage.exporter import check_text

SOURCE_WHY = {
    "assumed": "The expected result is a guess: it could not be read from the page and no business rule covers it.",
    "observed": "The expected result was seen once while exploring; confirm it is the intended behaviour.",
    "convention": "Common web behaviour, not read from this page.",
    "business_doc": "Taken from the business context you gave.",
    "dom_fact": "Read directly from the page.",
}


def utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def mask_username(u: Optional[str]) -> Optional[str]:
    if not u:
        return None
    if "@" in u:
        name, domain = u.split("@", 1)
        return f"{name[:1]}***@{domain}"
    return f"{u[:2]}***" if len(u) > 3 else f"{u[:1]}***"


def run_out(run: dict, counters: dict, has_password: bool) -> RunOut:
    finished = run.get("finished_at") or (run.get("updated_at") if run.get("status") in ("completed", "stopped") else None)
    human = run.get("human")
    return RunOut(
        id=str(run["_id"]),
        url=run.get("start_url", ""),
        host=run.get("host") or _host(run.get("start_url", "")),
        environment=run.get("environment"),
        username_masked=mask_username(run.get("username")),
        has_password=has_password,
        status=run.get("status", "unknown"),
        stopped_reason=run.get("stopped_reason"),
        created_at=utc(run.get("created_at")),
        started_at=utc(run.get("started_at") or (run.get("created_at") if run.get("origin") != "api" else None)),
        finished_at=utc(finished),
        limits=run.get("limits") or {k: v for k, v in (run.get("config") or {}).items() if k in ("max_pages", "max_depth")},
        options=run.get("options") or {},
        never_touch=run.get("never_touch") or [],
        has_business_context=bool(run.get("business_context") or (run.get("config") or {}).get("has_context")),
        origin=run.get("origin") or "cli",
        counters=Counters(**counters),
        human=HumanStep(**{**human, "since": utc(human.get("since"))}) if human else None,
        stop_requested=bool((run.get("control") or {}).get("stop")),
        has_screenshot=bool(run.get("screenshot")),
        login_wall=bool(run.get("login_wall")) and not run.get("username"),
    )


def run_list_item(run: dict, counters: dict) -> RunListItem:
    return RunListItem(
        id=str(run["_id"]), host=run.get("host") or _host(run.get("start_url", "")),
        environment=run.get("environment"), status=run.get("status", "unknown"),
        stopped_reason=run.get("stopped_reason"), created_at=utc(run.get("created_at")),
        pages_done=counters["pages_done"], cases=counters["cases"], needs_review=counters["needs_review"],
        in_plan=counters["in_plan"],
    )


def _host(url: str) -> str:
    from urllib.parse import urlsplit
    return urlsplit(url).netloc


def _case_fields(d: dict) -> dict:
    original = d.get("expected_result") or ""
    edited = d.get("approved_expected_result")
    return dict(
        uid=str(d["_id"]), id=d.get("id", ""), run_id=d["run_id"], title=d.get("title", ""),
        type=d.get("type", ""), priority=d.get("priority", "medium"), source=d.get("source", "assumed"),
        confidence=d.get("confidence", "low"), needs_review=bool(d.get("needs_review")),
        review_status=d.get("review_status") or "pending",
        expected_result=edited or original, original_expected_result=original, edited=bool(edited),
        page_url=d.get("page_url"), page_key=d.get("page_key"), page_name=d.get("page_name"),
        reviewed_at=utc(d.get("reviewed_at")),
    )


def case_out(d: dict) -> CaseOut:
    return CaseOut(**_case_fields(d))


def case_detail(d: dict, page_warnings: list[str]) -> CaseDetail:
    c = GeneratedTestCase.model_validate(d)
    why: list[str] = []
    if c.needs_review or c.source in ("assumed", "observed"):
        why.append(SOURCE_WHY.get(c.source, ""))
        why += page_warnings
    return CaseDetail(
        **_case_fields(d),
        preconditions=c.preconditions,
        steps=[StepOut(n=s.n, action=s.action, text=s.to_text()) for s in c.steps],
        checks=[CheckOut(check=k.check, text=check_text(k)) for k in c.checks],
        requires_login=c.requires_login,
        why_review=[w for w in why if w],
    )
