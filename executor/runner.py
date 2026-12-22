"""executor/runner.py - run test cases and decide pass/fail without letting the AI make anything up.

For each test case, in its own fresh browser:

  recording with proven checks exists  ->  REPLAY: the recorded steps, then the recorded checks. No AI.
      an element is gone (UI changed)  ->  HEAL: the AI redoes the steps; the OLD checks still decide.
  no recording yet (or --rerecord)     ->  RECORD: the AI performs the steps (agent.py), proposes a verdict and
                                          checks (judge.py); the checks are run and guarded (assertions.guard).
                                          PASSED only if the checks prove it; otherwise FAILED / NEEDS REVIEW.

Statuses: passed | failed (the app did something else) | needs_review (could not be proven either way)
          | error (the test could not be run) | blocked (OTP/captcha needs a person)
"""
from __future__ import annotations

import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from core.blockers import detect_blocker
from core.browser import launch_chromium
from core.human_gate import BLOCKS_AUTOMATION, PollingHumanGate, site_blocks_automation
from core.locators import LocatorNotFound
from core.login import Credentials, find_login_form, login, session_file_for
from executor.agent import AgentOutcome, perform, run_agent, step_safety_problem
from executor.assertions import expects_no_change, guard, run_all
from executor.case_input import Values, missing_account
from executor.judge import judge
from executor.models import CaseResult, ExecCase, Recording, StepLog
from executor.session import ExecSession
from executor.state import capture_state, diff
from executor.store import ExecStore
from explorer.page_snapshot import capture_snapshot


class CannotRun(RuntimeError):
    def __init__(self, reason: str, blocked: bool = False) -> None:
        super().__init__(reason)
        self.blocked = blocked


@dataclass
class ExecContext:
    values: Values
    llm: Any = None
    store: Optional[ExecStore] = None
    evidence_root: Path = Path("data/executions")
    headless: bool = False
    credentials: Optional[Credentials] = None
    login_url: Optional[str] = None
    gate: Optional[PollingHumanGate] = None
    agent_model: Optional[str] = None
    judge_model: Optional[str] = None
    rerecord: bool = False
    video: bool = True
    on_event: Callable[[dict], None] = lambda e: None
    should_stop: Callable[[], bool] = lambda: False
    session_file: Optional[Path] = field(default=None)
    live_prefix: Optional[str] = None        # stream each worker's browser to the web app as "<prefix>-<slot>"
    never_click: list[str] = field(default_factory=list)   # the user's never-click words of this site (run.never_touch)
    # Set when logging in failed once in this run. The tests that need a login are then reported as "could not
    # run" WITHOUT trying again: a wrong password tried once per test locks the test account on the customer's site.
    login_failed: Optional[str] = None


_slot = threading.local()     # which parallel worker (0, 1, 2 ...) runs the current test
_LOGIN_LOCK = threading.Lock()   # one login attempt at a time (per process; logins are rare)


def current_slot() -> int:
    return int(getattr(_slot, "value", 0) or 0)


def ask_human(ctx: "ExecContext", page: Any, blocker: Any) -> bool:
    """A captcha / OTP / bot check in the middle of a test: the person helps in the live browser (the same gate
    as at login) and the test goes on. Without a gate, or when nobody helps in time, the test cannot run."""
    if ctx.gate is None:
        return False
    if ctx.on_event:
        ctx.on_event({"type": "log", "message": f"Waiting for a person: {blocker.kind} on {page.url}"})
    try:
        ok = bool(ctx.gate.wait(page, blocker, lambda: detect_blocker(page)))
    except Exception:
        return False
    if not ok and site_blocks_automation(ctx.gate):
        raise CannotRun(BLOCKS_AUTOMATION, blocked=True)      # nobody can help: say why, do not ask again
    return ok


def _llm_calls(llm: Any) -> int:
    return int(getattr(getattr(llm, "usage", None), "calls", 0) or 0)


class _CountingLLM:
    """Counts the AI calls of ONE test (tests run in parallel and share the real client)."""

    def __init__(self, llm: Any) -> None:
        self._llm = llm
        self.usage = type("U", (), {"calls": 0})()

    def chat_json(self, *a, **kw):
        self.usage.calls += 1
        return self._llm.chat_json(*a, **kw)


class _Browser:
    """One fresh browser for one test: video + trace on, logged in when the test needs it."""

    def __init__(self, case: ExecCase, ctx: ExecContext, folder: Path, browser: Any = None) -> None:
        self.case, self.ctx, self.folder = case, ctx, folder
        self.browser = browser
        self.opened_s = 0.0
        self.session: Optional[ExecSession] = None
        self.video_path: Optional[str] = None
        # A test whose own steps type the password (a login test, a "confirm your password" page) gets no
        # trace file: the trace would contain the password. Video and screenshots show the field masked.
        self.typed_password = "{{PASSWORD}}" in "\n".join(case.how)

    def note_steps(self, steps: list) -> None:
        """Steps that were really performed (the AI may type {{PASSWORD}} where the case text does not say so)."""
        if any("{{PASSWORD}}" in (getattr(s, "value", None) or "") for s in steps):
            self.typed_password = True

    def __enter__(self) -> ExecSession:
        t0 = time.monotonic()
        try:
            return self._open()
        finally:
            self.opened_s = round(time.monotonic() - t0, 1)

    def _open(self) -> ExecSession:
        self.folder.mkdir(parents=True, exist_ok=True)
        ctx, case = self.ctx, self.case
        state_file = None
        if case.requires_login:
            state_file = ctx.session_file or session_file_for(ctx.login_url or case.start_url)
            state_file = str(state_file) if Path(state_file).is_file() else None
        self.session = ExecSession(headless=ctx.headless, storage_state=state_file, browser=self.browser,
                                   never_click=ctx.never_click,
                                   video_dir=self.folder if ctx.video else None).start()
        self.cast = None
        if ctx.live_prefix:
            from api.services.live import Screencast
            self.cast = Screencast(self.session.page, f"{ctx.live_prefix}-{getattr(_slot, 'value', 0)}").start()
        self.session.goto(case.start_url)
        if case.requires_login:
            self._ensure_logged_in()
        # The trace starts only AFTER the login: a Playwright trace stores every typed value, so a trace that
        # covered the login would keep the test account's password in a file the user can download.
        try:
            # no screenshots in the trace: the video and the step pictures already show the screen, and a trace
            # full of screenshots of a busy page grew to 30+ MB and took long to save after every test
            self.session.context.tracing.start(screenshots=False, snapshots=True)
        except Exception:
            pass
        blocker = detect_blocker(self.session.page)
        if blocker and not ask_human(ctx, self.session.page, blocker):
            raise CannotRun(f"{blocker.kind} on {self.session.page.url}: a person has to complete it", blocked=True)
        return self.session

    def _ensure_logged_in(self) -> None:
        s, ctx = self.session, self.ctx
        form = find_login_form(capture_snapshot(s.page).elements)
        if not (form and form.password):
            return                                     # the saved session is still valid
        if not form.username and s.storage_state:
            # Logged in already and the page only asks for the password again (a "confirm your password"
            # step before a sensitive page). That is part of the app the test may be about, not a login
            # wall: the test's own steps handle it (the agent types {{PASSWORD}}).
            return
        if not ctx.credentials:
            raise CannotRun("this test needs a logged-in user, but no test account was given")
        if ctx.login_failed:
            raise CannotRun(f"login failed: {ctx.login_failed} (not tried again for this test: repeated failed "
                            "logins can lock the test account)")
        with _LOGIN_LOCK:                  # parallel tests: one logs in, the others use what it found out
            if ctx.login_failed:
                raise CannotRun(f"login failed: {ctx.login_failed} (not tried again for this test: repeated failed "
                                "logins can lock the test account)")
            res = login(s, ctx.login_url or s.page.url, ctx.credentials, ctx.gate or PollingHumanGate(timeout_s=300),
                        state_file=ctx.session_file)
            if not res.success:
                ctx.login_failed = res.reason
        if not res.success:
            raise CannotRun(f"login failed: {res.reason}")
        if res.session_file:
            ctx.session_file = Path(res.session_file)
        s.goto(self.case.start_url)

    def finish(self) -> dict[str, Optional[str]]:
        ev: dict[str, Optional[str]] = {"trace": None, "video": None, "final_screenshot": None}
        s = self.session
        if not s:
            return ev
        if getattr(self, "cast", None):
            self.cast.stop()
        try:
            s.wait_loaded(timeout_ms=4000)
        except Exception:
            pass
        try:
            p = self.folder / "final.jpg"
            s.page.screenshot(path=str(p), type="jpeg", quality=75, full_page=True)
            ev["final_screenshot"] = str(p)
        except Exception:
            pass
        try:
            if self.typed_password:
                s.context.tracing.stop()             # the test typed the password: its trace is thrown away
            else:
                p = self.folder / "trace.zip"
                s.context.tracing.stop(path=str(p))
                ev["trace"] = str(p)
        except Exception:
            pass
        try:
            if s.page.video:
                ev["video"] = str(s.page.video.path())
        except Exception:
            pass
        s.close()
        self.session = None
        return ev

    def __exit__(self, *exc) -> None:
        if self.session:
            self.finish()


def run_case(case: ExecCase, ctx: ExecContext, *, execution_id: str = "local", browser: Any = None) -> CaseResult:
    """browser: an already running Chromium to open the test's fresh context in (much faster than a new browser)."""
    problem = missing_account(case.how, ctx.values.username, ctx.values.password)
    if problem:
        # never run it with empty fields: the result would be about another test than the one in the plan
        res = _base(case, "ai")
        res.reason = problem
        res.cause = "setup"
        res.fix = ("Run it again and enter the password of the test account." if ctx.values.username else
                   "Start a new exploration with a test account, then run this test from that plan.")
        return res
    rec = None if ctx.rerecord or not ctx.store else ctx.store.get_recording(case.uid)
    if rec and rec.fingerprint == case.fingerprint() and rec.assertions:
        return _replay(case, rec, ctx, execution_id, browser)
    return _record(case, ctx, execution_id, browser=browser)


def _folder(ctx: ExecContext, execution_id: str, case: ExecCase, suffix: str = "") -> Path:
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in case.id or case.uid)
    return ctx.evidence_root / execution_id / (safe + suffix)


def _base(case: ExecCase, mode: str) -> CaseResult:
    return CaseResult(case_uid=case.uid, case_id=case.id, title=case.title, expected=case.expected,
                      status="error", mode=mode)


def _crashed(case: ExecCase, exc: BaseException) -> CaseResult:
    """A test that hit an unexpected error still gets a result: the plan never loses a test silently.
    Building this result must never fail itself, so the optional details are added one by one."""
    r = _base(case, "ai")
    r.reason = f"The test stopped on an unexpected error: {type(exc).__name__}: {str(exc)[:200]}"
    for field, value in (("cause", "unclear"), ("fix", "Run it again; if it repeats, the activity log has the details.")):
        try:
            setattr(r, field, value)
        except Exception:   # noqa: BLE001 - an older result model without this field
            pass
    return r


def _where(exc: BaseException) -> str:
    frames = [f for f in traceback.extract_tb(exc.__traceback__) if "site-packages" not in f.filename]
    return f" ({Path(frames[-1].filename).name}:{frames[-1].lineno})" if frames else ""


def _not_run_cause(reason: str) -> tuple[str, str]:
    r = reason.lower()
    if "blocks automated browsers" in r:
        return "setup", "Ask the site owner to allowlist the testing tool (bot protection), or test a staging copy without it."
    # only a failed LOGIN, not every reason that mentions a 'Login' button
    if r.startswith("login failed") or "logged-in user" in r or "test account" in r:
        return "setup", "Check the test account and password in the run settings."
    if "captcha" in r or "bot-protection" in r or "code" in r and "2fa" in r or "a person has to complete" in r:
        return "setup", "A person has to complete this step: run it again and finish it in the live browser."
    if "the agent never clicks" in r:
        return "test", ("This test needs a control the agent never clicks (delete, pay, log out, or a word on your "
                        "never-click list). Remove that step from the test, or take the word off the list.")
    if "could not be completed" in r or "step could not be done" in r or "did not finish" in r \
            or "could not perform the steps" in r:
        return "test", "A step does not match the page: edit the test's steps."
    return "setup", "Run it again; if it repeats, the activity log has the details."


def _summary(before, final) -> str:
    d = diff(before, final)
    parts = []
    if d["url_before"] != d["url_after"]:
        parts.append(f"URL changed to {d['url_after']}")
    if d["new_text"]:
        parts.append("new text: " + " | ".join(d["new_text"][:3]))
    if d["gone_text"]:
        parts.append("text gone: " + " | ".join(d["gone_text"][:2]))
    return "; ".join(parts) or "nothing visible changed on the page"


def _record(case: ExecCase, ctx: ExecContext, execution_id: str, *, mode: str = "ai", browser: Any = None) -> CaseResult:
    res = _base(case, mode)
    t0 = time.monotonic()
    llm = _CountingLLM(ctx.llm) if ctx.llm is not None else None
    browser = _Browser(case, ctx, _folder(ctx, execution_id, case), browser)
    try:
        if llm is None:
            raise CannotRun("no AI client: the first run of a test needs the AI to learn the steps")
        session = browser.__enter__()
        res.timings["browser"] = browser.opened_s
        start_url = session.page.url
        outcome: AgentOutcome = run_agent(session, case, ctx.values, llm, model=ctx.agent_model,
                                          evidence_dir=browser.folder, should_stop=ctx.should_stop,
                                          timings=res.timings, on_blocker=lambda b: ask_human(ctx, session.page, b),
                            never_click=ctx.never_click)
        res.steps = outcome.logs
        browser.note_steps([log.step for log in outcome.logs])
        if outcome.blocked:
            raise CannotRun(outcome.reason, blocked=True)
        if not outcome.ok or outcome.final is None or outcome.before_last is None:
            raise CannotRun(outcome.reason or "the steps could not be completed")

        tj = time.monotonic()
        verdict = judge(llm, case, outcome.steps, outcome.before_last, outcome.final, ctx.values,
                        model=ctx.judge_model)
        res.timings["judge"] = round(time.monotonic() - tj, 1)
        did_actions = any(s.action != "navigate" for s in outcome.steps)
        proven, problems, results = guard(verdict.assertions, final=outcome.final, before_trigger=outcome.before_last,
                                          start_url=start_url, did_actions=did_actions,
                                          expects_no_change=expects_no_change(case.expected or ""),
                                          expected=case.expected or "",
                                          typed_into=[st.locator for st in outcome.steps if st.action == "fill" and st.locator],
                                          only_typed=all(st.action in ("navigate", "fill") for st in outcome.steps))
        res.assertions = results
        observed = _summary(outcome.before_last, outcome.final)
        res.actual = verdict.actual or observed
        problems = verdict.dropped + problems

        if verdict.verdict == "pass" and proven:
            res.status = "passed"
            res.reason = "Proven by: " + "; ".join(r.assertion.describe() for r in results)
            assertions = [r.assertion for r in results]
        elif verdict.verdict == "pass":
            res.status = "needs_review"
            res.reason = "The AI said it passed, but the checks could not prove it: " + "; ".join(problems[:4])
            res.cause, res.fix = "unclear", "Watch the video: if the app did the right thing, make the expected result more specific."
            assertions = []
        elif verdict.verdict == "fail":
            res.status = "failed"
            res.reason = verdict.reason or "The app did not do what the expected result says."
            res.cause, res.fix = verdict.cause, verdict.fix
            assertions = []
        else:
            res.status = "needs_review"
            res.reason = verdict.reason or "The evidence does not show clearly whether the expected result happened."
            res.cause, res.fix = verdict.cause, verdict.fix
            assertions = []
        if ctx.store:
            ctx.store.save_recording(Recording(case_uid=case.uid, fingerprint=case.fingerprint(),
                                               steps=outcome.steps, assertions=assertions,
                                               source="healed" if mode == "healed" else "ai"))
    except CannotRun as exc:
        res.status = "blocked" if exc.blocked else "error"
        res.reason = str(exc)
        res.cause, res.fix = _not_run_cause(res.reason)
    except Exception as exc:   # noqa: BLE001 - one broken test must not stop the others
        res.status, res.reason = "error", f"{type(exc).__name__}: {str(exc).splitlines()[0][:300]}"
        res.cause, res.fix = "setup", "Run it again; if it repeats, the activity log has the details."
    finally:
        res.evidence = browser.finish()
        res.duration_s = round(time.monotonic() - t0, 1)
        res.llm_calls = llm.usage.calls if llm else 0
        res.timings = {k: round(v, 1) for k, v in res.timings.items()}
    return res


def _not_caused_by_action(case: ExecCase, steps: list, assertions: list, before: Any, final: Any,
                          start_url: str) -> list[str]:
    """Replay and heal run the SAME proof as the first run: the checks must not only be true on the final
    page, at least one must have become true because of the last action. Without this, "the text 'John' is
    visible" passes forever once a John exists - also on the day the Save button stops working.
    Returns the problems (empty = proven)."""
    did_actions = any(s.action != "navigate" for s in steps)
    proven, problems, _ = guard(list(assertions), final=final, before_trigger=before, start_url=start_url,
                                did_actions=did_actions,
                                expects_no_change=expects_no_change(case.expected or ""),
                                expected=case.expected or "",
                                typed_into=[st.locator for st in steps if st.action == "fill" and st.locator],
                                only_typed=all(st.action in ("navigate", "fill") for st in steps))
    return [] if proven else problems


def _unproven(res: CaseResult, problems: list[str]) -> None:
    res.status = "needs_review"
    res.reason = ("The checks are true on the page, but this run does not prove that the test's action caused "
                  "them: " + "; ".join(problems[:3]))
    res.cause = "unclear"
    res.fix = ("The result was already on the page before the last step (for example a record left by an earlier "
               "run). Watch the video: if the action did nothing, it is an app problem; otherwise make the test "
               "use a new value on every run ({{UNIQUE}}) or clean up its data.")


def _step_impossible(reason: str) -> bool:
    """The agent's own words for "this step can not be done on this page" (not: AI error, stopped, ran out of rounds)."""
    r = (reason or "").lower()
    return "step could not be done" in r or "could not perform the steps" in r


def _replay(case: ExecCase, rec: Recording, ctx: ExecContext, execution_id: str, shared: Any = None) -> CaseResult:
    res = _base(case, "replay")
    t0 = time.monotonic()
    browser = _Browser(case, ctx, _folder(ctx, execution_id, case), shared)
    browser.note_steps(rec.steps)
    heal_needed: Optional[str] = None
    try:
        session = browser.__enter__()
        res.timings["browser"] = browser.opened_s
        start_url = session.page.url
        ta = time.monotonic()
        before_last = None
        for i, step in enumerate(rec.steps, 1):
            unsafe = step_safety_problem(step.action, step.element, ctx.never_click)
            if unsafe:       # e.g. the word was put on the never-click list after this test was recorded
                raise CannotRun(unsafe)
            try:
                before_last = capture_state(session.page) if i == len(rec.steps) else before_last
                perform(session, step, ctx.values)
                res.steps.append(StepLog(step=step, ok=True))
            except LocatorNotFound:
                res.steps.append(StepLog(step=step, ok=False, error="element not found"))
                heal_needed = f"'{step.describe()}' - the element is no longer on the page"
                break
            except Exception as exc:   # noqa: BLE001
                res.steps.append(StepLog(step=step, ok=False, error=str(exc).splitlines()[0][:200]))
                heal_needed = f"'{step.describe()}' failed: {str(exc).splitlines()[0][:150]}"
                break
        res.timings["actions"] = round(time.monotonic() - ta, 1)
        if heal_needed is None:
            final = capture_state(session.page)
            res.assertions = run_all(rec.assertions, final, start_url=start_url)
            failed = [r for r in res.assertions if not r.passed]
            if failed:
                res.status = "failed"
                res.reason = "; ".join(f"Expected {r.assertion.describe()}, but {r.actual}" for r in failed)
                res.actual = _summary(before_last or final, final)
                res.cause = "app"
                res.fix = ("This test passed before with the same steps: check what changed in the app. If the change "
                           "is intended, run the test again with 'learn again'.")
            elif (unproven := _not_caused_by_action(case, rec.steps, rec.assertions, before_last, final, start_url)):
                _unproven(res, unproven)
            else:
                res.status = "passed"
                res.reason = "Proven by: " + "; ".join(r.assertion.describe() for r in res.assertions)
    except CannotRun as exc:
        res.status = "blocked" if exc.blocked else "error"
        res.reason = str(exc)
        res.cause, res.fix = _not_run_cause(res.reason)
    except Exception as exc:   # noqa: BLE001
        res.status, res.reason = "error", f"{type(exc).__name__}: {str(exc).splitlines()[0][:300]}"
        res.cause, res.fix = "setup", "Run it again; if it repeats, the activity log has the details."
    finally:
        res.evidence = browser.finish()
        res.duration_s = round(time.monotonic() - t0, 1)
    if heal_needed is None:
        return res
    return _heal(case, rec, ctx, execution_id, heal_needed, t0, shared)


def _heal(case: ExecCase, rec: Recording, ctx: ExecContext, execution_id: str, why: str, t0: float,
          shared: Any = None) -> CaseResult:
    """The UI changed: let the AI find the new way through the steps, but keep the OLD checks as the judge."""
    res = _base(case, "healed")
    llm = _CountingLLM(ctx.llm) if ctx.llm is not None else None
    browser = _Browser(case, ctx, _folder(ctx, execution_id, case, "_heal"), shared)
    try:
        if llm is None:
            raise CannotRun(f"replay stopped at {why}, and no AI client is available to heal it")
        session = browser.__enter__()
        res.timings["browser"] = browser.opened_s
        start_url = session.page.url
        outcome = run_agent(session, case, ctx.values, llm, model=ctx.agent_model,
                            evidence_dir=browser.folder, should_stop=ctx.should_stop, timings=res.timings,
                            on_blocker=lambda b: ask_human(ctx, session.page, b),
                            never_click=ctx.never_click)
        res.steps = outcome.logs
        browser.note_steps([log.step for log in outcome.logs])
        if outcome.blocked:
            raise CannotRun(outcome.reason, blocked=True)
        if not outcome.ok or outcome.final is None:
            if _step_impossible(outcome.reason):
                # This test PASSED before with these steps. Now a control it needs is gone and there is no
                # other way to do the step: that is a change in the app (a regression), not a broken test.
                res.status = "failed"
                res.reason = (f"This test passed before. Now {why}, and the step can not be done another way "
                              f"({outcome.reason}).")
                res.actual = "A control this test uses is no longer on the page."
                res.cause = "app"
                res.fix = ("Check what changed in the app: something this test used is gone. If the change is "
                           "intended, edit the test's steps and run it again.")
                return res
            raise CannotRun(f"replay stopped at {why}; the AI could not redo the steps either: {outcome.reason}")
        res.assertions = run_all(rec.assertions, outcome.final, start_url=start_url)
        failed = [r for r in res.assertions if not r.passed]
        if failed:
            res.status = "failed"
            res.reason = (f"The UI changed ({why}). The steps were redone, but: "
                          + "; ".join(f"expected {r.assertion.describe()}, but {r.actual}" for r in failed))
            res.actual = _summary(outcome.before_last or outcome.final, outcome.final)
            res.cause = "app"
            res.fix = "The page changed and the result is now different: check whether the app change is intended."
        elif (unproven := _not_caused_by_action(case, outcome.steps, rec.assertions, outcome.before_last,
                                                outcome.final, start_url)):
            _unproven(res, unproven)
        else:
            res.status = "passed"
            res.reason = f"Healed: {why}. Steps updated; proven by the original checks."
            if ctx.store:
                ctx.store.save_recording(Recording(case_uid=case.uid, fingerprint=case.fingerprint(),
                                                   steps=outcome.steps, assertions=rec.assertions, source="healed"))
    except CannotRun as exc:
        res.status = "blocked" if exc.blocked else "error"
        res.reason = str(exc)
        res.cause, res.fix = _not_run_cause(res.reason)
    except Exception as exc:   # noqa: BLE001
        res.status, res.reason = "error", f"{type(exc).__name__}: {str(exc).splitlines()[0][:300]}"
        res.cause, res.fix = "setup", "Run it again; if it repeats, the activity log has the details."
    finally:
        res.evidence = browser.finish()
        res.duration_s = round(time.monotonic() - t0, 1)
        res.llm_calls = llm.usage.calls if llm else 0
        res.timings = {k: round(v, 1) for k, v in res.timings.items()}
    return res


def warm_up_login(cases: list[ExecCase], ctx: ExecContext) -> Optional[str]:
    """Log in ONCE before the tests run in parallel, so they all start from the saved session
    (instead of every test logging in at the same moment). Returns a problem text, or None."""
    need = next((c for c in cases if c.requires_login), None)
    if not need or not ctx.credentials:
        return None
    url = ctx.login_url or need.start_url
    try:
        with ExecSession(headless=ctx.headless) as s:
            cast = None
            if ctx.live_prefix:
                from api.services.live import Screencast
                cast = Screencast(s.page, f"{ctx.live_prefix}-0").start()
            res = login(s, url, ctx.credentials, ctx.gate or PollingHumanGate(timeout_s=300),
                        state_file=ctx.session_file)
            if cast:
                cast.stop()
            if not res.success:
                return f"login failed: {res.reason}"
            ctx.session_file = Path(res.session_file) if res.session_file else ctx.session_file
    except Exception as exc:   # noqa: BLE001 - the browser, not the login: the tests may still try themselves
        return f"the login could not be tried: {exc}"
    return None


def run_cases(cases: list[ExecCase], ctx: ExecContext, *, execution_id: str = "local",
              workers: int = 1) -> list[CaseResult]:
    """Tests run side by side (workers). Each worker starts Chromium ONCE and gives every test its own fresh
    context (separate cookies/storage, like a new incognito window) - so tests stay isolated but start fast."""
    from playwright.sync_api import sync_playwright

    lock = threading.Lock()
    queue = list(enumerate(cases, 1))
    results: dict[int, CaseResult] = {}
    inflight: dict[int, tuple[int, ExecCase]] = {}       # slot -> the test it is running now
    requeued: set[int] = set()                            # tests already given a second chance after a worker stopped
    last_error: list[str] = []

    def note(msg: str) -> None:
        """Tell the activity log; if even that fails (database down), the worker console still gets it."""
        try:
            ctx.on_event({"type": "log", "message": msg})
        except Exception:
            print(f"[executor] {msg}", flush=True)

    def tries(fn: Callable[[], Any], what: str) -> Any:
        """Database work around a test (events, saving the result): a short outage must not cost the plan."""
        for attempt in range(3):
            try:
                return fn()
            except Exception as exc:
                if attempt == 2:
                    note(f"Could not {what}: {type(exc).__name__}: {str(exc)[:160]}")
                    return None
                time.sleep(1 + attempt * 2)

    problem = warm_up_login(cases, ctx)
    if problem and problem.startswith("login failed: "):
        ctx.login_failed = problem.removeprefix("login failed: ")
        needing = sum(1 for c in cases if c.requires_login)
        note(f"Login before the tests: {problem}. The {needing} tests that need the login are not run and the "
             f"login is not tried again; the other tests run. Check the test account and its password.")
    elif problem:
        note(f"Login before the tests: {problem}")

    def stopping() -> bool:
        try:
            return bool(ctx.should_stop())
        except Exception:
            return False                                 # cannot read the stop flag: keep going

    def worker(slot: int) -> None:
        # Nothing may end a worker quietly: a crashing test, a browser that dies (e.g. out of memory) or a database
        # hiccup while saving. Before, the thread died and every test left in the queue was never run.
        _slot.value = slot
        pw = browser = None
        try:
            pw = sync_playwright().start()
            while True:
                with lock:
                    if not queue or stopping():
                        return
                    i, case = queue.pop(0)
                    inflight[slot] = (i, case)
                tries(lambda: ctx.on_event({"type": "case_started", "index": i, "total": len(cases), "case_id": case.id,
                                            "title": case.title, "slot": slot}), "report the start of a test")
                try:
                    if browser is None or not browser.is_connected():
                        if browser is not None:
                            note(f"Browser {slot + 1} stopped working: starting a new one")
                        browser = launch_chromium(pw, headless=ctx.headless)
                    r = run_case(case, ctx, execution_id=execution_id, browser=browser)
                except Exception as exc:
                    note(f"{case.id}: unexpected error {type(exc).__name__}: {str(exc)[:200]}{_where(exc)}")
                    r = _crashed(case, exc)
                with lock:
                    results[i] = r
                    inflight.pop(slot, None)
                if ctx.store:
                    tries(lambda: ctx.store.save_result(execution_id, r), f"save the result of {case.id}")
                tries(lambda: ctx.on_event({"type": "case_done", "index": i, "total": len(cases), "case_id": case.id,
                                            "status": r.status, "mode": r.mode, "reason": r.reason,
                                            "duration_s": r.duration_s, "timings": r.timings, "llm_calls": r.llm_calls,
                                            "slot": slot}), "report the end of a test")
        except BaseException as exc:                      # the worker itself failed: its test goes back to the queue
            last_error.append(f"{type(exc).__name__}: {str(exc)[:200]}{_where(exc)}")
            note(f"Browser worker {slot + 1} stopped: {last_error[-1]}")
            with lock:
                if slot in inflight:
                    i, case = inflight.pop(slot)
                    if i in requeued:
                        # the same test stopped a worker twice: record it as an error, never let it block the plan
                        r = _crashed(case, exc)
                        results[i] = r
                    else:
                        requeued.add(i)
                        queue.append((i, case))             # try it again after the others, not before them
                        r = None
                else:
                    r = None
            if r is not None and ctx.store:
                tries(lambda: ctx.store.save_result(execution_id, r), f"save the result of {case.id}")
            if isinstance(exc, (KeyboardInterrupt, SystemExit)) and threading.current_thread() is threading.main_thread():
                raise                                     # Ctrl+C / shutdown of the worker process: really stop
        finally:
            for close in ((browser.close if browser is not None else None), (pw.stop if pw is not None else None)):
                try:
                    if close:
                        close()
                except Exception:
                    pass

    def run_workers(k: int) -> None:
        if k == 1:
            worker(0)
            return
        threads = [threading.Thread(target=worker, args=(j,), daemon=True) for j in range(k)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    run_workers(max(1, min(workers, len(cases))))
    # tests left behind by a worker that stopped: run them again, one browser at a time
    for _ in range(2):
        if not queue or stopping():
            break
        note(f"{len(queue)} tests were left behind: running them again")
        run_workers(1)
    # still no result (the same failure every time): say so for each test, never leave a test out silently
    if not stopping():
        why = last_error[-1] if last_error else "the browser worker stopped"
        for i, case in list(queue) + list(inflight.values()):
            if i in results:
                continue
            r = _crashed(case, RuntimeError(why))
            results[i] = r
            if ctx.store:
                tries(lambda: ctx.store.save_result(execution_id, r), f"save the result of {case.id}")
    return [results[i] for i in sorted(results)]
