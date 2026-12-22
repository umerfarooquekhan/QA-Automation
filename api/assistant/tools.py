"""api/assistant/tools.py - what the assistant can read, and the changes it can propose.

Read tools return live data from Mongo (never credentials). propose_* tools change nothing: they return a
proposal that the UI shows as a card; `apply_proposal` runs it only when the user clicks Apply.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from pydantic import ValidationError

from api.routes import executions as exec_routes
from api.services.run_store import TABS, ApiStore, now, oid
from api.services.serialize import _host, case_detail
from core import netguard
from generation.schema import GeneratedTestCase

MAX_TEXT = 400
SHOW_TABS = ("all", "plan", "guessed", "removed")
RESULT_GROUPS = {"passed": {"passed"}, "failed": {"failed", "needs_review"}, "could_not_run": {"error", "blocked"}}
STATUS_WORD = {"passed": "passed", "failed": "failed", "needs_review": "failed (not confirmed)",
               "error": "could not run", "blocked": "could not run"}


WHERE_TO_FIX = {"app": "the app (likely a real bug)", "test": "the test (its steps or expected result are wrong)",
                "setup": "the setup (test account, login, captcha, the run itself)", "unclear": "not clear from the evidence"}


class ToolError(ValueError):
    """Bad tool arguments; the message goes back to the model so it can correct itself."""


def _cut(text: Any, n: int = MAX_TEXT) -> str:
    s = str(text or "").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def _iso(dt: Any) -> Optional[str]:
    if isinstance(dt, datetime):
        return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).isoformat(timespec="seconds")
    return None


def _fn(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict:
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required, "additionalProperties": False}}}


_STR = {"type": "string"}
_UIDS = {"type": "array", "items": _STR, "maxItems": 200}

TOOL_SPECS: list[dict] = [
    _fn("list_runs", "Latest explore runs (newest first) with their test counts.",
        {"limit": {"type": "integer", "minimum": 1, "maximum": 10}}, []),
    _fn("list_tests", "Tests of a run's plan. show: all | plan (ticked) | guessed (guessed expected result) | removed.",
        {"run_id": _STR, "show": {"type": "string", "enum": list(SHOW_TABS)}, "query": _STR,
         "limit": {"type": "integer", "minimum": 1, "maximum": 60}}, ["run_id"]),
    _fn("get_test", "Full test case: steps, preconditions, expected result (edited and original), checks, page.",
        {"uid": _STR}, ["uid"]),
    _fn("list_executions", "Latest test executions, optionally for one run, with pass / fail counts.",
        {"run_id": _STR, "limit": {"type": "integer", "minimum": 1, "maximum": 10}}, []),
    _fn("get_results", "Results of an execution: status, reason, what the app did, checks and steps per test.",
        {"execution_id": _STR, "status": {"type": "string", "enum": ["any", "passed", "failed", "could_not_run"]}},
        ["execution_id"]),
    _fn("propose_edit_expected", "Propose a new expected result for a test (user applies it).",
        {"uid": _STR, "expected_result": _STR, "reason": _STR}, ["uid", "expected_result", "reason"]),
    _fn("propose_plan_change", "Propose to remove tests from the plan (include=false) or add them back (include=true).",
        {"run_id": _STR, "uids": _UIDS, "include": {"type": "boolean"}, "reason": _STR},
        ["run_id", "uids", "include", "reason"]),
    _fn("propose_new_test", "Propose a new test case for a run's plan (user applies it).", {
        "run_id": _STR, "title": _STR,
        "type": {"type": "string", "enum": ["positive", "negative", "validation", "ui", "navigation"]},
        "priority": {"type": "string", "enum": ["high", "medium", "low"]},
        "page_url": _STR, "requires_login": {"type": "boolean"},
        "preconditions": {"type": "array", "items": _STR, "maxItems": 5},
        "steps": {"type": "array", "minItems": 1, "maxItems": 15, "items": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["navigate", "fill", "click", "select_option", "check", "uncheck", "press"]},
            "target_label": _STR, "value": _STR}, "required": ["action"], "additionalProperties": False}},
        "expected_result": _STR,
    }, ["run_id", "title", "type", "steps", "expected_result"]),
    _fn("propose_run", "Propose to run tests: the whole plan of a run (no uids) or the given tests.",
        {"run_id": _STR, "uids": _UIDS}, ["run_id"]),
]


class ToolBox:
    def __init__(self, store: ApiStore) -> None:
        self.store = store
        self.proposals: list[dict] = []        # proposals made during the current turn
        self._read: dict[str, Callable[..., Any]] = {
            "list_runs": self.list_runs, "list_tests": self.list_tests, "get_test": self.get_test,
            "list_executions": self.list_executions, "get_results": self.get_results,
        }
        self._propose: dict[str, Callable[..., dict]] = {
            "propose_edit_expected": self.propose_edit_expected, "propose_plan_change": self.propose_plan_change,
            "propose_new_test": self.propose_new_test, "propose_run": self.propose_run,
        }

    # ------------------------------------------------------------------ dispatch
    def call(self, name: str, args: dict[str, Any]) -> Any:
        try:
            if name in self._read:
                return self._read[name](**args)
            if name in self._propose:
                p = self._propose[name](**args)
                p.update(id=uuid.uuid4().hex[:12], status="pending")
                self.proposals.append(p)
                return {"proposal_id": p["id"], "shown_to_user": p["title"], "note": "Nothing changed yet; the user decides."}
            return {"error": f"unknown tool {name}"}
        except ToolError as exc:
            return {"error": str(exc)}
        except TypeError as exc:                    # wrong / missing arguments from the model
            return {"error": f"bad arguments: {exc}"}

    # ------------------------------------------------------------------ helpers
    def _run(self, run_id: Any) -> dict:
        run = self.store.get_run_ws(str(run_id or ""))
        if not run:
            raise ToolError(f"no run with id {run_id!r}; use list_runs")
        return run

    def _case(self, uid: Any) -> dict:
        doc = self.store.get_case_ws(str(uid or ""))
        if not doc:
            raise ToolError(f"no test with uid {uid!r}; use list_tests (uid is the long id, not TC_...)")
        return doc

    def _run_cases(self, run_id: str, uids: list[str]) -> list[dict]:
        ids = [i for i in (oid(u) for u in uids) if i]
        docs = list(self.store.cases.find({"run_id": run_id, "_id": {"$in": ids}}))
        if not docs or len(docs) != len(set(uids)):
            raise ToolError("some uids are not tests of this run; use list_tests")
        return docs

    @staticmethod
    def _row(d: dict) -> dict:
        return {"uid": str(d["_id"]), "id": d.get("id"), "title": _cut(d.get("title"), 160), "type": d.get("type"),
                "priority": d.get("priority"), "page": d.get("page_name") or d.get("page_url"),
                "in_plan": d.get("review_status") != "rejected", "guessed_result": bool(d.get("needs_review")),
                "expected_result": _cut(d.get("approved_expected_result") or d.get("expected_result"), 200)}

    # ------------------------------------------------------------------ read tools
    def list_runs(self, limit: int = 5) -> list[dict]:
        out = []
        for r in self.store.list_runs(limit=max(1, min(int(limit), 10))):
            c = self.store.counters(r)
            out.append({"run_id": str(r["_id"]), "host": _host(r.get("start_url") or ""), "status": r.get("status"),
                        "created_at": _iso(r.get("created_at")), "tests": c["cases"], "in_plan": c["in_plan"],
                        "guessed": c["guessed"], "removed": c["rejected"]})
        return out

    def list_tests(self, run_id: str, show: str = "all", query: str = "", limit: int = 40) -> dict:
        run = self._run(run_id)
        if show not in SHOW_TABS:
            raise ToolError(f"show must be one of {SHOW_TABS}")
        base = self.store.case_filter(str(run["_id"]), q=query or None)
        items, total, counts = self.store.list_cases(base, show, offset=0, limit=max(1, min(int(limit), 60)))
        return {"total": total, "counts": {k: counts[k] for k in SHOW_TABS}, "tests": [self._row(d) for d in items],
                "note": f"showing {len(items)} of {total}" if total > len(items) else ""}

    def get_test(self, uid: str) -> dict:
        d = self._case(uid)
        det = case_detail(d, [])
        return {**self._row(d), "run_id": d["run_id"], "page_url": d.get("page_url"),
                "requires_login": det.requires_login, "preconditions": det.preconditions,
                "steps": [f"{s.n}. {s.text}" for s in det.steps], "checks": [k.text for k in det.checks],
                "expected_result": det.expected_result, "original_expected_result": det.original_expected_result,
                "edited": det.edited}

    def list_executions(self, run_id: Optional[str] = None, limit: int = 5) -> list[dict]:
        q: dict[str, Any] = self.store._ws()
        if run_id:
            q["run_id"] = str(self._run(run_id)["_id"])
        out = []
        for d in self.store.db["executions"].find(q).sort("created_at", -1).limit(max(1, min(int(limit), 10))):
            counts = d.get("counts") or {}
            out.append({"execution_id": str(d["_id"]), "run_id": d.get("run_id"), "status": d.get("status"),
                        "created_at": _iso(d.get("created_at")),
                        # the document has no "total" / "done": they follow from its tests and their results
                        "total": len(d.get("case_uids") or []), "done": sum(counts.values()),
                        **{g: sum(counts.get(k, 0) for k in ks) for g, ks in RESULT_GROUPS.items()}})
        return out

    def get_results(self, execution_id: str, status: str = "any") -> dict:
        try:
            ex = exec_routes._exec_or_404(self.store, str(execution_id))
        except Exception:
            raise ToolError(f"no execution with id {execution_id!r}; use list_executions") from None
        want = RESULT_GROUPS.get(status)
        rows = []
        for r in exec_routes.results(str(ex["_id"]), self.store):
            if want and r["status"] not in want:
                continue
            rows.append({
                "uid": r["case_uid"], "id": r["case_id"], "title": _cut(r["title"], 160),
                "result": STATUS_WORD.get(r["status"], r["status"]), "how": r["mode"],
                "reason": _cut(r["reason"]), "what_the_app_did": _cut(r["actual"]), "expected": _cut(r["expected"]),
                # the same "where to fix it" the Report page shows, so the assistant and the report agree
                **({"report_says_fix_in": WHERE_TO_FIX.get(r.get("cause") or "unclear", WHERE_TO_FIX["unclear"]),
                    "report_suggested_fix": _cut(r.get("fix"), 300)} if r["status"] != "passed" else {}),
                "checks": [f"{'PASS' if c['passed'] else 'FAIL'}: {_cut(c['text'], 160)}"
                           + (f" (actual: {_cut(c['actual'], 120)})" if c.get("actual") and not c["passed"] else "")
                           for c in r["checks"][:8]],
                "steps": [f"{'ok' if s['ok'] else 'ERROR'}: {_cut(s['text'], 140)}"
                          + (f" ({_cut(s['error'], 160)})" if s.get("error") else "") for s in r["steps"][:15]],
            })
        return {"execution_id": str(ex["_id"]), "run_id": ex.get("run_id"), "status": ex.get("status"),
                "results": rows[:40], "note": f"{len(rows)} results" + (" (first 40 shown)" if len(rows) > 40 else "")}

    # ------------------------------------------------------------------ proposals
    def propose_edit_expected(self, uid: str, expected_result: str, reason: str = "") -> dict:
        d = self._case(uid)
        text = (expected_result or "").strip()
        if not text or len(text) > 4000:
            raise ToolError("expected_result must be 1-4000 characters")
        return {"kind": "edit_expected", "title": f"Change the expected result of {d.get('id')}",
                "summary": _cut(reason, 300), "run_id": d["run_id"],
                "payload": {"uid": str(d["_id"]), "case_id": d.get("id"), "case_title": d.get("title"),
                            "before": d.get("approved_expected_result") or d.get("expected_result"), "after": text}}

    def propose_plan_change(self, run_id: str, uids: list[str], include: bool, reason: str = "") -> dict:
        run = self._run(run_id)
        docs = self._run_cases(str(run["_id"]), list(uids or []))
        verb = "Add back to the plan" if include else "Remove from the plan"
        return {"kind": "plan_change", "title": f"{verb}: {len(docs)} {'test' if len(docs) == 1 else 'tests'}",
                "summary": _cut(reason, 300), "run_id": str(run["_id"]),
                "payload": {"uids": [str(d["_id"]) for d in docs], "include": bool(include),
                            "tests": [f"{d.get('id')} - {_cut(d.get('title'), 100)}" for d in docs[:20]]}}

    def propose_new_test(self, run_id: str, title: str, type: str, steps: list[dict], expected_result: str,
                         priority: str = "medium", page_url: str = "", requires_login: bool = False,
                         preconditions: Optional[list[str]] = None) -> dict:
        run = self._run(run_id)
        page_url = (page_url or run.get("start_url") or "").strip()
        if page_url and not page_url.startswith(("http://", "https://")):
            raise ToolError("page_url must be a full URL of the tested site")
        # a test opens its page_url in the agent's browser: only pages of the site this run explored
        if page_url and not netguard.same_site(page_url, run.get("start_url") or ""):
            raise ToolError(f"page_url must be a page of the tested site ({_host(run.get('start_url') or '')})")
        try:
            case = GeneratedTestCase.model_validate({
                "title": title, "type": type, "priority": priority, "preconditions": preconditions or [],
                "steps": [{**s, "n": i + 1} for i, s in enumerate(steps or [])], "expected_result": expected_result,
                "source": "assumed", "confidence": "low", "needs_review": True,
                "requires_login": bool(requires_login), "page_url": page_url})
        except ValidationError as exc:
            raise ToolError(f"invalid test: {exc.errors()[0].get('msg')}") from None
        if not case.title.strip() or not case.expected_result.strip():
            raise ToolError("title and expected_result are required")
        doc = case.model_dump()
        return {"kind": "new_test", "title": f"Add test: {_cut(case.title, 90)}", "summary": "", "run_id": str(run["_id"]),
                "payload": {"case": doc, "steps_text": [f"{s.n}. {s.to_text()}" for s in case.steps]}}

    def propose_run(self, run_id: str, uids: Optional[list[str]] = None) -> dict:
        run = self._run(run_id)
        rid = str(run["_id"])
        if uids:
            docs = self._run_cases(rid, list(uids))
            return {"kind": "run", "title": f"Run {len(docs)} {'test' if len(docs) == 1 else 'tests'}", "summary": "",
                    "run_id": rid, "payload": {"scope": "selected", "uids": [str(d["_id"]) for d in docs], "count": len(docs),
                                               "tests": [f"{d.get('id')} - {_cut(d.get('title'), 100)}" for d in docs[:20]]}}
        n = self.store.cases.count_documents({"run_id": rid, **TABS["plan"]})
        if not n:
            raise ToolError("the plan of this run is empty")
        return {"kind": "run", "title": f"Run the whole plan ({n} tests)", "summary": "", "run_id": rid,
                "payload": {"scope": "plan", "uids": [], "count": n, "tests": []}}


# ---------------------------------------------------------------------- apply (user clicked Apply)
def _next_chat_id(store: ApiStore, run_id: str) -> str:
    nums = [int(m.group(1)) for d in store.cases.find({"run_id": run_id, "id": {"$regex": "^TC_CHAT_"}}, {"id": 1})
            if (m := re.match(r"^TC_CHAT_(\d+)$", d.get("id", "")))]
    return f"TC_CHAT_{(max(nums) + 1 if nums else 1):03d}"


def apply_proposal(store: ApiStore, p: dict) -> dict:
    """Do what the card says. Returns {"message": str, ...}; a run returns what the UI needs for the dialog."""
    kind, pay = p["kind"], p["payload"]
    if not store.get_run_ws(p["run_id"]):
        raise ToolError("the run no longer exists")
    if kind == "edit_expected":
        doc = store.get_case_ws(pay["uid"])
        if not doc:
            raise ToolError("the test no longer exists")
        store.review_case(doc, review_status=None, expected_result=pay["after"])
        return {"message": f"Expected result of {pay['case_id']} updated.", "case_uid": pay["uid"]}
    if kind == "plan_change":
        n = store.set_in_plan(p["run_id"], uids=pay["uids"], all_cases=False, included=pay["include"])
        return {"message": f"{n} {'test' if n == 1 else 'tests'} {'added back to' if pay['include'] else 'removed from'} the plan."}
    if kind == "new_test":
        case = GeneratedTestCase.model_validate(pay["case"])
        doc = case.model_dump()
        page = store.pages.find_one({"run_id": p["run_id"], "url": doc.get("page_url")}, {"page_key": 1, "page_name": 1}) if doc.get("page_url") else None
        if page:
            doc.update(page_key=page.get("page_key"), page_name=page.get("page_name"))
        for _ in range(5):                       # unique (run_id, id); retry on a race
            doc["id"] = _next_chat_id(store, p["run_id"])
            try:
                res = store.cases.insert_one({**doc, "run_id": p["run_id"], "workspace_id": store.workspace_id,
                                              "review_status": "pending", "created_by": "assistant",
                                              "created_at": now(), "updated_at": now()})
                return {"message": f"Test {doc['id']} added to the plan.", "case_uid": str(res.inserted_id)}
            except Exception as exc:              # DuplicateKeyError
                if "duplicate" not in str(exc).lower():
                    raise
        raise ToolError("could not add the test, try again")
    if kind == "run":
        count = pay["count"]
        if pay["scope"] == "plan":               # the plan may have changed since the card was made
            count = store.cases.count_documents({"run_id": p["run_id"], **TABS["plan"]})
            if not count:
                raise ToolError("the plan of this run is empty")
        return {"message": "Opening the run dialog.",
                "open_run_dialog": {"run_id": p["run_id"], "scope": pay["scope"], "case_uids": pay["uids"], "count": count}}
    raise ToolError(f"unknown proposal {kind}")
