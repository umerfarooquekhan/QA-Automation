"""api/services/report.py - the run report: one execution turned into plain words.

build_report() gathers everything the report page and the PDF show:
  summary   counts by outcome (passed / failed / not confirmed / could not run) and the pass rate
  causes    where the tests that did not pass have to be fixed: in the app, in the test, in the setup
  pages     results per page of the site
  tests     every test with a one-line "why", the fix, the checks, the steps and the evidence files
Nothing here asks the AI: it only reads what the executor stored.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from bson import ObjectId

from executor.models import Assertion, RecordedStep

OUTCOME = {"passed": "passed", "failed": "failed", "needs_review": "not_confirmed", "error": "not_run", "blocked": "not_run"}
OUTCOME_ORDER = ["failed", "not_confirmed", "not_run", "passed"]
CAUSES = ["app", "test", "setup", "unclear"]
VIEWPORT = "1366 × 768"          # core/browser.BrowserSession default


def _describe_check(a: dict) -> str:
    try:
        return Assertion.model_validate(a).describe()
    except Exception:
        return str(a.get("type"))


def _describe_step(s: dict) -> str:
    try:
        return RecordedStep.model_validate(s).describe()
    except Exception:
        return str(s.get("action"))


def page_label(case: Optional[dict], fallback_url: str = "") -> str:
    """'employee_list' -> 'Employee list'; without a name the page's path."""
    name = (case or {}).get("page_name")
    if name:
        t = str(name).replace("_", " ").strip()
        return t[:1].upper() + t[1:]
    url = (case or {}).get("page_url") or fallback_url
    return urlsplit(url).path or "Other" if url else "Other"


def _why(d: dict, outcome: str, checks: list[dict]) -> str:
    if outcome == "passed":
        proven = [c["text"] for c in checks if c["passed"]]
        return ("Proven: " + "; ".join(proven[:3]) + ".") if proven else (d.get("reason") or "Passed.")
    if outcome == "not_run":
        return d.get("reason") or "The test stopped before its steps."
    actual = (d.get("actual") or "").strip()
    reason = (d.get("reason") or "").strip()
    return actual if actual and actual.lower() not in reason.lower() else (reason or actual)


def _cause(d: dict, outcome: str) -> Optional[str]:
    if outcome == "passed":
        return None
    c = d.get("cause")
    if c in CAUSES:
        return c
    return "setup" if outcome == "not_run" else "unclear"      # results stored before causes existed


def build_report(db: Any, execution: dict, file_url: Callable[[str, Optional[str]], Optional[str]]) -> dict:
    """file_url(case_uid, stored_path) -> the URL (or path) the reader uses to open an evidence file."""
    eid = str(execution["_id"])
    run = db["explore_runs"].find_one({"_id": _oid(execution.get("run_id"))}, {"host": 1, "start_url": 1}) or {}
    docs = list(db["execution_results"].find({"execution_id": eid}).sort("started_at", 1))
    uids = [_oid(d["case_uid"]) for d in docs]
    cases = {str(c["_id"]): c for c in db["generated_test_cases"].find(
        {"_id": {"$in": [u for u in uids if u is not None]}}, {"page_name": 1, "page_url": 1, "priority": 1, "type": 1})}

    tests, pages = [], {}
    for n, d in enumerate(docs, start=1):
        outcome = OUTCOME.get(d.get("status"), "not_run")
        case = cases.get(d["case_uid"])
        checks = [{"text": _describe_check(a["assertion"]), "passed": bool(a.get("passed")), "actual": a.get("actual", "")}
                  for a in d.get("assertions") or []]
        steps = [{"text": _describe_step(s["step"]), "ok": bool(s.get("ok")), "error": s.get("error"),
                  "screenshot": file_url(d["case_uid"], s.get("screenshot"))} for s in d.get("steps") or []]
        ev = d.get("evidence") or {}
        shots = [s.get("screenshot") for s in d.get("steps") or [] if s.get("screenshot")]
        before = shots[-2] if len(shots) >= 2 else None              # the page right before the last action
        page = page_label(case, d.get("start_url") or "")
        tests.append({
            "n": n, "case_uid": d["case_uid"], "case_id": d.get("case_id", ""), "title": d.get("title", ""),
            "page": page, "priority": (case or {}).get("priority"),
            "status": d.get("status"), "outcome": outcome, "mode": d.get("mode"),
            "expected": d.get("expected", ""), "actual": d.get("actual", ""), "reason": d.get("reason", ""),
            "why": _why(d, outcome, checks), "cause": _cause(d, outcome), "fix": d.get("fix") or "",
            "duration_s": round(float(d.get("duration_s") or 0), 1),
            "checks": checks, "steps": steps,
            "before_screenshot": file_url(d["case_uid"], before),
            "final_screenshot": file_url(d["case_uid"], ev.get("final_screenshot")),
            "video": file_url(d["case_uid"], ev.get("video")),
            "trace": file_url(d["case_uid"], ev.get("trace")),
            "evidence_deleted": bool(d.get("evidence_deleted")),
        })
        row = pages.setdefault(page, {"page": page, "total": 0, **{k: 0 for k in OUTCOME_ORDER}})
        row["total"] += 1
        row[outcome] += 1

    counts = {k: sum(1 for t in tests if t["outcome"] == k) for k in OUTCOME_ORDER}
    causes = {k: sum(1 for t in tests if t["cause"] == k) for k in CAUSES}
    total = len(tests)
    started, finished = execution.get("started_at"), execution.get("finished_at")
    return {
        "execution_id": eid,
        "run_id": execution.get("run_id"),
        "host": run.get("host") or urlsplit(run.get("start_url") or "").netloc,
        "start_url": run.get("start_url") or "",
        "status": execution.get("status"),
        "created_at": execution.get("created_at"),
        "started_at": started,
        "finished_at": finished,
        "duration_s": round((finished - started).total_seconds()) if isinstance(started, datetime) and isinstance(finished, datetime) else None,
        "browser": f"Chromium, {VIEWPORT}",
        "evidence_deleted": bool(execution.get("files_deleted_at")),     # files removed after the retention time
        "planned": len(execution.get("case_uids") or []),
        "total": total,
        "counts": counts,
        "pass_rate": round(100 * counts["passed"] / total) if total else 0,
        "causes": causes,
        "pages": sorted(pages.values(), key=lambda r: (-(r["failed"] + r["not_confirmed"] + r["not_run"]), r["page"])),
        "tests": sorted(tests, key=lambda t: (OUTCOME_ORDER.index(t["outcome"]), t["n"])),
    }


def _oid(v: Any) -> Optional[ObjectId]:
    try:
        return v if isinstance(v, ObjectId) else ObjectId(str(v))
    except Exception:
        return None
