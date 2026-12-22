"""executor/agent.py - drive the browser through a test case with the AI choosing each action.

The AI only picks WHICH element and WHAT to type. Everything it asks for is validated (the element id must
exist on the current page) and performed by Playwright. Every action is recorded with the element's
locator, so later runs can replay it without the AI. Real secrets never reach the AI.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from core import netguard
from core.netguard import same_site_family  # noqa: F401  (also imported from here by tests)
from core.blockers import detect_blocker
from executor.case_input import Values
from executor.locate import live_locator
from executor.models import ExecCase, RecordedStep, StepLog
from executor.prompts import AGENT_SYSTEM, AGENT_USER
from executor.session import ExecSession
from executor.state import PageState, capture_state
from explorer.safety import never_click_reason

MAX_ROUNDS = 8
MAX_ERRORS = 3
TARGET_ACTIONS = {"fill", "click", "select_option", "check", "uncheck"}


@dataclass
class AgentOutcome:
    ok: bool
    reason: str = ""
    blocked: bool = False
    steps: list[RecordedStep] = field(default_factory=list)
    logs: list[StepLog] = field(default_factory=list)
    before_last: Optional[PageState] = None    # state right before the last action (the trigger)
    final: Optional[PageState] = None


def _describe(el: dict) -> str:
    return f"{el.get('role') or el.get('tag')} {el.get('name')!r}"


def perform(session: ExecSession, step: RecordedStep, values: Values, *, timeout_ms: int = 5000) -> None:
    """Do one recorded step on the live page (used by the agent and by replay)."""
    page = session.page
    value = values.resolve(step.value)
    if step.action == "navigate":
        session.goto(value or "")
        return
    if step.action == "press" and not step.locator:
        page.keyboard.press(value or "Enter")
        session.settle()
        return
    target = live_locator(page, step.locator or {}, timeout_ms=timeout_ms)
    if step.action == "fill":
        target.fill(value or "")
    elif step.action == "click":
        target.click()
    elif step.action == "select_option":
        target.select_option(label=value or "")
    elif step.action == "check":
        target.check()
    elif step.action == "uncheck":
        target.uncheck()
    elif step.action == "press":
        target.press(value or "Enter")
    session.settle()


def _shot(session: ExecSession, folder: Optional[Path], n: int) -> Optional[str]:
    if not folder:
        return None
    try:
        p = folder / f"step_{n:02d}.jpg"
        session.page.screenshot(path=str(p), type="jpeg", quality=70)
        return str(p)
    except Exception:
        return None


def run_agent(session: ExecSession, case: ExecCase, values: Values, llm: Any, *, model: Optional[str] = None,
              evidence_dir: Optional[Path] = None, should_stop: Callable[[], bool] = lambda: False,
              timings: Optional[dict[str, float]] = None,
              on_blocker: Optional[Callable[[Any], bool]] = None,
              never_click: Optional[list[str]] = None) -> AgentOutcome:
    """The AI plans the actions for the current page (several at once), Playwright performs them.
    One AI call per page instead of one per click."""
    out = AgentOutcome(ok=False)
    tm = timings if timings is not None else {}
    history: list[str] = []
    errors = 0
    for _ in range(MAX_ROUNDS):
        if should_stop():
            out.reason = "stopped"
            return out
        blocker = detect_blocker(session.page)
        if blocker and on_blocker is not None and on_blocker(blocker):
            session.settle()                  # a person solved it: read the page again
            continue
        if blocker:
            out.blocked, out.reason = True, f"{blocker.kind} on {session.page.url}: a person has to complete it"
            return out
        if out.steps and not same_site_family(session.page.url, values.base_url):
            # A step led to ANOTHER website (an external link, a payment or social page). The agent looks at
            # where the test ended, but it never types or clicks on a site that is not the tested one.
            return _finish(out, session)
        state = capture_state(session.page)
        page_text = state.snapshot.to_prompt_text(max_chars=9000) if state.snapshot else ""
        for sec in values.secrets():
            page_text = page_text.replace(sec, "{{PASSWORD}}")
        prompt = AGENT_USER.format(
            title=case.title,
            preconditions="; ".join(case.preconditions) or "none",
            steps="\n".join(f"{i + 1}. {s}" for i, s in enumerate(case.how)) or "(none)",
            expected=case.expected,
            history="\n".join(history) or "(none yet)",
            page=page_text,
        )
        t = time.monotonic()
        try:
            reply = llm.chat_json([{"role": "system", "content": AGENT_SYSTEM}, {"role": "user", "content": prompt}],
                                  model=model, max_tokens=700) or {}
        except Exception as exc:
            out.reason = f"AI error: {exc}"
            return out
        finally:
            tm["ai_steps"] = tm.get("ai_steps", 0.0) + time.monotonic() - t

        planned = _planned(reply)
        if reply.get("fail") and not planned:
            out.reason = f"the step could not be done: {str(reply.get('fail'))[:200]}"
            out.final = state
            return out
        if not planned:
            if reply.get("finished") or out.steps:
                return _finish(out, session)
            errors += 1
            history.append("- (no action returned)")
            if errors >= MAX_ERRORS:
                out.reason = "the AI did not return any action"
                return out
            continue

        t = time.monotonic()
        broke = False
        for item in planned:
            step, problem = _to_step(item, state, values, never_click or [])
            if problem and problem.startswith(NEVER_CLICKS):
                out.reason, out.final = problem, state        # a safety rule is not retried: the test stops here
                return out
            if problem:
                errors += 1
                history.append(f"- REJECTED: {problem}")
                broke = True
                break
            url_before = session.page.url
            pre = state if item is planned[0] else capture_state(session.page)
            try:
                perform(session, step, values)
                errors = 0
                out.before_last = pre
                out.steps.append(step)
                out.logs.append(StepLog(step=step, ok=True, screenshot=_shot(session, evidence_dir, len(out.steps))))
                note = str(item.get("note") or "")[:120]
                history.append(f"{len(out.steps)}. {step.describe()} -> done" + (f" ({note})" if note else ""))
            except Exception as exc:   # noqa: BLE001 - any browser error is reported back to the AI
                errors += 1
                msg = str(exc).splitlines()[0][:200]
                out.logs.append(StepLog(step=step, ok=False, error=msg))
                history.append(f"- FAILED {step.describe()}: {msg}")
                broke = True
                break
            if session.page.url != url_before:
                broke = True              # another page opened: the remaining planned ids are stale
                break
            if step.action == "fill" and _is_suggest(item, state):
                _wait_options(session)
                broke = True              # the suggestion list is open now: plan the next actions on it
                break
        tm["actions"] = tm.get("actions", 0.0) + time.monotonic() - t
        if errors >= MAX_ERRORS:
            out.reason = f"could not perform the steps: {history[-1]}"
            return out
        if reply.get("finished") and not broke:
            return _finish(out, session)
    out.reason = f"the test did not finish within {MAX_ROUNDS} AI rounds"
    return out


def _is_suggest(item: dict, state: PageState) -> bool:
    el_id = str(item.get("element") or "").strip()
    el = next((e for e in state.elements if e.get("id") == el_id), None)
    return bool(el and ((el.get("attrs") or {}).get("suggest") or el.get("role") == "combobox"
                        and el.get("tag") == "input"))


def _wait_options(session: ExecSession, timeout_ms: int = 3000) -> None:
    """After typing into an autocomplete field, give its suggestion list time to appear. Never raises."""
    try:
        session.page.locator("[role=option], [role=listbox] li, [class*=autocomplete] [class*=option]").first \
            .wait_for(state="visible", timeout=timeout_ms)
        session.page.wait_for_timeout(300)        # let the list finish filling
    except Exception:
        pass


def _planned(reply: dict) -> list[dict]:
    if isinstance(reply.get("actions"), list):
        return [a for a in reply["actions"] if isinstance(a, dict)][:10]
    if reply.get("action") and str(reply["action"]).lower() not in ("done", "fail"):   # single-action form
        return [reply]
    return []


NEVER_CLICKS = "the agent never clicks"
def _own_page(url: str, base_url: str) -> bool:
    """A page the test may open itself: http(s) and on the tested site (a sub-domain of it counts)."""
    return urlsplit(url or "").scheme in ("http", "https") and same_site_family(url, base_url)


def step_safety_problem(action: str, label: str, never_click: list[str]) -> Optional[str]:
    """Why this step must not be performed (it starts with NEVER_CLICKS), or None. Typing is always allowed."""
    if action not in ("click", "check", "uncheck", "select_option", "press"):
        return None
    why = never_click_reason(label, never_click)
    return f"{NEVER_CLICKS} {label.strip() or 'this control'}: {why}" if why else None


def _to_step(item: dict, state: PageState, values: Values,
             never_click: Optional[list[str]] = None) -> tuple[Optional[RecordedStep], Optional[str]]:
    action = str(item.get("action", "")).strip().lower()
    if action not in TARGET_ACTIONS | {"press", "navigate"}:
        return None, f"unknown action {action!r}"
    el_id = str(item.get("element") or "").strip()
    el = next((e for e in state.elements if e.get("id") == el_id), None)
    if action in TARGET_ACTIONS and el is None:
        return None, f"{action} {el_id or '?'}: no element with that id on this page"
    if el is not None:
        unsafe = step_safety_problem(action, " ".join(filter(None, [el.get("name"), el.get("vlabel")])), never_click or [])
        if unsafe:
            return None, unsafe
    raw = item.get("value")
    value = values.mask(None if raw is None else str(raw))
    if action == "navigate" and not _own_page(values.resolve(value) or "", values.base_url):
        return None, f"navigate to another site: {value}"
    return RecordedStep(action=action, locator=(el or {}).get("locator"), element=_describe(el) if el else "",
                        value=value), None


def _finish(out: AgentOutcome, session: ExecSession) -> AgentOutcome:
    out.ok, out.final = True, capture_state(session.page)
    if out.before_last is None:          # nothing was done: the test only looks at the page
        out.before_last = out.final
    return out


def judge_payload(diff: dict) -> str:
    return json.dumps(diff, ensure_ascii=False, indent=1)
