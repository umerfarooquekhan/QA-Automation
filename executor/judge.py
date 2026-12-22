"""executor/judge.py - the AI reads the evidence and PROPOSES a verdict and checks.

The proposal is only a proposal: runner.py runs every check with assertions.guard() and a "pass" is
accepted only when the checks prove it. Checks that reference elements are bound to the element's real
locator from the final page; checks that break the rules are dropped here already.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from executor.agent import judge_payload
from executor.case_input import Values
from executor.models import Assertion, ExecCase, RecordedStep
from executor.prompts import JUDGE_SYSTEM, JUDGE_USER
from executor.state import PageState, describe_text_el, diff

TYPES = {
    "url_path_equals", "url_contains", "url_unchanged", "text_visible", "text_not_visible", "element_visible",
    "element_not_visible", "element_text_contains", "element_enabled", "element_disabled", "element_value_equals",
    "element_type_equals", "element_text_equals", "link_href_contains", "new_tab_opened", "file_downloaded", "dialog_shown",
}


@dataclass
class Verdict:
    verdict: str                      # pass | fail | unclear
    actual: str = ""
    reason: str = ""
    assertions: list[Assertion] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    cause: str = "unclear"            # app | test | unclear: where the problem is when the verdict is not "pass"
    fix: str = ""


def _bind(raw: dict, final: PageState) -> tuple[Optional[Assertion], Optional[str]]:
    t = str(raw.get("type", "")).strip().lower()
    if t not in TYPES:
        return None, f"unknown check type {t!r}"
    value = raw.get("value")
    a = Assertion(type=t, value=None if value is None else str(value)[:300], why=str(raw.get("why", ""))[:200])
    if t == "element_text_equals":
        el_id = str(raw.get("element") or "").strip()
        tx = next((x for x in final.texts if x.get("id") == el_id), None)
        if tx is None:
            return None, f"{t}: {el_id!r} is not one of the short texts on the final page"
        a.locator = tx.get("locator")
        a.element = describe_text_el(tx)
        return a, None
    if t.startswith("element_") or t == "link_href_contains":
        el_id = str(raw.get("element") or "").strip()
        el = next((e for e in final.elements if e.get("id") == el_id), None)
        if el is None:
            return None, f"{t}: element {el_id!r} is not on the final page"
        a.locator = el.get("locator")
        a.element = f"{el.get('role') or el.get('tag')} {el.get('name')!r}"
    return a, None


def _action_line(step: RecordedStep, values: Values) -> str:
    """The step as the judge reads it. A value that ended up empty is said in words: the recorded step keeps
    the placeholder ("= '{{USERNAME}}'"), which reads as if the field had been filled."""
    line = step.describe()
    if step.action == "fill" and not (values.resolve(step.value) or ""):
        line += "   <- NOTHING was typed: this field was left EMPTY"
    return line


def judge(llm: Any, case: ExecCase, steps: list[RecordedStep], before: PageState, final: PageState,
          values: Values, *, model: Optional[str] = None) -> Verdict:
    evidence = judge_payload(diff(before, final))
    page = final.snapshot.to_prompt_text(max_chars=7000) if final.snapshot else ""
    for s in values.secrets():
        evidence, page = evidence.replace(s, "{{PASSWORD}}"), page.replace(s, "{{PASSWORD}}")
    prompt = JUDGE_USER.format(
        title=case.title, expected=case.expected,
        actions="\n".join(f"{i + 1}. {_action_line(s, values)}" for i, s in enumerate(steps)) or "(none - the test only looks at the page)",
        evidence=evidence, page=page,
    )
    reply = llm.chat_json([{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": prompt}],
                          model=model, max_tokens=900) or {}
    v = str(reply.get("verdict", "unclear")).strip().lower()
    out = Verdict(verdict=v if v in ("pass", "fail", "unclear") else "unclear",
                  actual=str(reply.get("actual", ""))[:400], reason=str(reply.get("reason", ""))[:400])
    cause = str(reply.get("cause", "")).strip().lower()
    out.cause = cause if cause in ("app", "test") else "unclear"
    out.fix = str(reply.get("fix", "") or "")[:300]
    for raw in (reply.get("checks") or [])[:6]:
        if not isinstance(raw, dict):
            continue
        a, problem = _bind(raw, final)
        if a:
            out.assertions.append(a)
        elif problem:
            out.dropped.append(problem)
    return out
