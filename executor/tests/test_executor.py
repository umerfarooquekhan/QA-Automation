"""Executor end-to-end on a local site with a fake AI. What must hold:
- a real pass is recorded once (AI) and then replayed with ZERO AI calls
- a behaviour change makes replay FAIL (it is never "healed" into a pass)
- a UI change (renamed button) is healed, and the ORIGINAL checks still decide
- the AI cannot create a pass: checks that were already true, invented text, or a lone "1" -> needs_review
- the password never reaches the AI and is never stored
"""
from __future__ import annotations

import json

import mongomock
import pytest

import core.login
from executor.case_input import Values
from executor.models import ExecCase
from executor.runner import ExecContext, run_case
from executor.store import ExecStore
from executor.tests.fake_llm import FakeLLM, evidence, page_elements
from executor.tests.site import start_site
from core.login import Credentials


@pytest.fixture(scope="module")
def chromium():
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:
        pytest.skip(f"Playwright Chromium not available: {type(exc).__name__}")


@pytest.fixture
def sites():
    started = {}

    def get(variant="v1"):
        if variant not in started:
            started[variant] = start_site(variant)
        return started[variant][1]

    yield get
    for srv, _ in started.values():
        srv.shutdown()


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(core.login, "DATA_DIR", tmp_path)   # saved login sessions
    s = ExecStore(mongomock.MongoClient()["exec_test"])
    s.ensure_indexes()
    return s


def ctx_for(base, store, llm, tmp_path, **kw):
    return ExecContext(values=Values(base, "demo", "demo123"), llm=llm, store=store, evidence_root=tmp_path / "ev",
                       headless=True, credentials=Credentials("demo", "demo123"), login_url=base + "/login.html",
                       video=False, **kw)


def wrong_password_case(base, expected="An error message is shown and the user stays on the login page."):
    return ExecCase(uid="case-wrongpw", id="TC_LOGIN_005", title="Login with wrong password",
                    start_url=base + "/login.html", requires_login=False,
                    how=["Navigate to {{BASE_URL}}/login.html", "Enter '{{USERNAME}}' in the 'Username' field",
                         "Enter 'wrong-password-123' in the 'Password' field", "Click the 'Login' button"],
                    expected=expected)


def honest_error_judge(prompt: str) -> dict:
    ev = evidence(prompt)
    if ev["new_text"] and ev["url_before"] == ev["url_after"]:
        return {"verdict": "pass", "actual": f"Error shown: {ev['new_text'][0]}",
                "checks": [{"type": "text_visible", "value": ev["new_text"][0], "why": "error message"},
                           {"type": "url_unchanged", "why": "stays on login"}]}
    return {"verdict": "fail", "actual": f"URL is {ev['url_after']}", "reason": "no error appeared", "checks": []}


def test_record_then_replay_without_ai(chromium, sites, store, tmp_path):
    base = sites()
    llm = FakeLLM(judge=honest_error_judge)
    case = wrong_password_case(base)

    first = run_case(case, ctx_for(base, store, llm, tmp_path))
    assert (first.status, first.mode) == ("passed", "ai"), first.reason
    assert [r.assertion.type for r in first.assertions] == ["text_visible", "url_unchanged"]
    assert all(r.passed for r in first.assertions)
    assert first.assertions[0].assertion.value == "Invalid username or password"
    assert first.llm_calls == 2            # one AI call plans fill+fill+click, one judges
    assert first.evidence["trace"] and first.evidence["final_screenshot"]
    assert {"browser", "ai_steps", "actions", "judge"} <= set(first.timings)
    rec = store.get_recording(case.uid)
    assert [s.action for s in rec.steps] == ["fill", "fill", "click"] and len(rec.assertions) == 2

    calls = llm.usage.calls
    second = run_case(case, ctx_for(base, store, llm, tmp_path))
    assert (second.status, second.mode) == ("passed", "replay"), second.reason
    assert llm.usage.calls == calls and second.llm_calls == 0          # no AI at all on replay


def test_behaviour_change_fails_replay(chromium, sites, store, tmp_path):
    llm = FakeLLM(judge=honest_error_judge)
    v1 = sites("v1")
    case = wrong_password_case(v1)
    assert run_case(case, ctx_for(v1, store, llm, tmp_path)).status == "passed"

    v2 = sites("newerror")                       # same test, the app now shows another message
    case2 = case.model_copy(update={"start_url": v2 + "/login.html"})
    store.save_recording(store.get_recording(case.uid).model_copy(update={"fingerprint": case2.fingerprint()}))
    res = run_case(case2, ctx_for(v2, store, llm, tmp_path))
    assert (res.status, res.mode) == ("failed", "replay")
    assert "Invalid username or password" in res.reason and "not on the page" in res.reason
    assert res.llm_calls == 0


def test_ui_change_is_healed_with_original_checks(chromium, sites, store, tmp_path):
    llm = FakeLLM(judge=honest_error_judge)
    v1 = sites("v1")
    case = wrong_password_case(v1)
    assert run_case(case, ctx_for(v1, store, llm, tmp_path)).status == "passed"
    old_click = store.get_recording(case.uid).steps[-1].locator

    v2 = sites("renamed")                        # Login button renamed to "Sign in", new id and test id
    case2 = case.model_copy(update={"start_url": v2 + "/login.html"})
    store.save_recording(store.get_recording(case.uid).model_copy(update={"fingerprint": case2.fingerprint()}))
    llm.judge_fn = lambda p: pytest.fail("the judge must not be asked while healing")
    res = run_case(case2, ctx_for(v2, store, llm, tmp_path))
    assert (res.status, res.mode) == ("passed", "healed"), res.reason
    new = store.get_recording(case.uid)
    assert new.source == "healed" and new.steps[-1].locator != old_click
    assert [a.value for a in new.assertions] == ["Invalid username or password", None]


def _moved(store, case, base):
    """The same test against another variant of the site (its recording is kept)."""
    case2 = case.model_copy(update={"start_url": base + "/login.html"})
    store.save_recording(store.get_recording(case.uid).model_copy(update={"fingerprint": case2.fingerprint()}))
    return case2


def test_replay_does_not_pass_when_the_action_did_nothing(chromium, sites, store, tmp_path):
    """The recorded checks are true on the page (the text is there, the URL did not change) - but they were
    true BEFORE the click too, and the button is dead. The first run would not accept that as proof; a replay
    must not either."""
    llm = FakeLLM(judge=honest_error_judge)
    v1 = sites("v1")
    case = wrong_password_case(v1)
    assert run_case(case, ctx_for(v1, store, llm, tmp_path)).status == "passed"

    res = run_case(_moved(store, case, sites("stale")), ctx_for(sites("stale"), store, llm, tmp_path))
    assert res.mode == "replay" and res.llm_calls == 0
    assert all(r.passed for r in res.assertions)                   # every check IS true on the final page ...
    assert res.status == "needs_review", res.reason                # ... and still it is not a pass
    assert "already true before" in res.reason and res.cause == "unclear" and "{{UNIQUE}}" in res.fix


def test_a_removed_control_is_a_regression_not_a_broken_test(chromium, sites, store, tmp_path):
    """The test passed; now the Login button is gone. That is the most valuable thing a regression run can
    find, and it must be reported as FAILED in the app - not as "could not run, edit your test"."""
    llm = FakeLLM(judge=honest_error_judge)
    v1 = sites("v1")
    case = wrong_password_case(v1)
    assert run_case(case, ctx_for(v1, store, llm, tmp_path)).status == "passed"

    res = run_case(_moved(store, case, sites("nobutton")), ctx_for(sites("nobutton"), store, llm, tmp_path))
    assert (res.status, res.mode, res.cause) == ("failed", "healed", "app"), res.reason
    assert "passed before" in res.reason and "no longer on the page" in res.reason
    assert "Check what changed in the app" in res.fix
    assert store.get_recording(case.uid).steps[-1].action == "click"      # the recording is kept as it was


def test_first_run_with_an_impossible_step_is_still_a_test_problem(chromium, sites, store, tmp_path):
    """No earlier pass to compare with: a step that does not fit the page is the test's problem, as before."""
    base = sites("nobutton")
    res = run_case(wrong_password_case(base), ctx_for(base, store, FakeLLM(judge=honest_error_judge), tmp_path))
    assert (res.status, res.mode, res.cause) == ("error", "ai", "test"), res.reason


def shop_case(base, expected="The item is added: the cart badge shows 1."):
    return ExecCase(uid="case-add", id="TC_SHOP_001", title="Add the mug to the cart", start_url=base + "/app/shop.html",
                    requires_login=True, how=["Click the 'Add to cart' button"], expected=expected)


def _el(prompt, name):
    return next(e[0] for e in page_elements(prompt, "FINAL PAGE:\n") if e[2] == name)


@pytest.mark.parametrize("bad_checks, problem", [
    # the Cart link was there before the click as well: it proves nothing
    (lambda p: [{"type": "element_visible", "element": _el(p, "Cart")}], "already true before"),
    # text the AI made up
    (lambda p: [{"type": "text_visible", "value": "Item added successfully"}], "not true on the page"),
    # a lone number
    (lambda p: [{"type": "text_visible", "value": "1"}], "too short"),
])
def test_ai_cannot_fake_a_pass(chromium, sites, store, tmp_path, bad_checks, problem):
    base = sites()
    llm = FakeLLM(judge=lambda p: {"verdict": "pass", "actual": "added", "checks": bad_checks(p)})
    res = run_case(shop_case(base), ctx_for(base, store, llm, tmp_path))
    assert res.status == "needs_review", res.reason
    assert problem in res.reason
    assert store.get_recording("case-add").assertions == []        # nothing unproven is ever replayed


def badge_judge(p):
    ev = evidence(p)
    badge = next((x for x in ev["new_short_texts"] if "cart-badge" in x), None)
    if badge is None:
        return honest_error_judge(p)
    tid = badge.split("]")[0].lstrip("[")
    return {"verdict": "pass", "actual": "the cart badge shows 1",
            "checks": [{"type": "element_text_equals", "element": tid, "value": "1"}]}


def test_logged_in_case_passes_with_a_real_outcome(chromium, sites, store, tmp_path):
    base = sites()
    judge = badge_judge

    llm = FakeLLM(judge=judge)
    res = run_case(shop_case(base), ctx_for(base, store, llm, tmp_path))
    assert res.status == "passed", res.reason
    assert (tmp_path / "sessions").exists()                         # login was done and saved for the next test
    again = run_case(shop_case(base), ctx_for(base, store, llm, tmp_path))
    assert (again.status, again.mode, again.llm_calls) == ("passed", "replay", 0)
    assert again.assertions[0].assertion.describe() == "span [data-test=cart-badge] shows exactly '1'"


def test_wrong_expectation_is_a_failure_and_is_relearned(chromium, sites, store, tmp_path):
    base = sites()
    case = wrong_password_case(base, expected="The user is taken to the shop.")
    llm = FakeLLM(judge=lambda p: {"verdict": "fail", "actual": "Error 'Invalid username or password' shown",
                                   "reason": "the user stayed on the login page", "checks": []})
    res = run_case(case, ctx_for(base, store, llm, tmp_path))
    assert res.status == "failed" and "Invalid username" in res.actual
    assert store.get_recording(case.uid).assertions == []
    assert run_case(case, ctx_for(base, store, llm, tmp_path)).mode == "ai"   # not replayed: it was never proven


def test_needs_login_without_account(chromium, sites, store, tmp_path):
    base = sites()
    ctx = ctx_for(base, store, FakeLLM(), tmp_path)
    ctx.credentials = None
    res = run_case(shop_case(base), ctx)
    assert res.status == "error" and "logged-in user" in res.reason


def test_password_never_reaches_ai_or_storage(chromium, sites, store, tmp_path):
    base = sites()
    llm = FakeLLM()
    case = ExecCase(uid="case-login", id="TC_LOGIN_001", title="Valid login", start_url=base + "/login.html",
                    how=["Enter '{{USERNAME}}' in the 'Username' field", "Enter '{{PASSWORD}}' in the 'Password' field",
                         "Click the 'Login' button"], expected="The shop opens.")
    llm.judge_fn = lambda p: {"verdict": "pass", "checks": [{"type": "url_path_equals", "value": "/app/shop.html"},
                                                           {"type": "text_visible", "value": "Blue Mug"}]}
    res = run_case(case, ctx_for(base, store, llm, tmp_path))
    assert res.status == "passed", res.reason
    assert not any("demo123" in p for p in llm.prompts)
    rec = store.get_recording(case.uid)
    assert "demo123" not in json.dumps(rec.model_dump(mode="json"))
    assert "demo123" not in json.dumps(res.model_dump(mode="json"))
    assert rec.steps[1].value == "{{PASSWORD}}"
    again = run_case(case, ctx_for(base, store, llm, tmp_path))             # the replay types the real password
    assert (again.status, again.mode) == ("passed", "replay")


def _trace_text(folder) -> str:
    """Everything stored in the trace files under a folder (a trace.zip keeps every typed value)."""
    import zipfile
    out = []
    for z in folder.rglob("trace.zip"):
        with zipfile.ZipFile(z) as zf:
            out += [zf.read(n).decode("utf-8", "replace") for n in zf.namelist()]
    return "\n".join(out)


def test_password_is_never_in_a_trace_file(chromium, sites, store, tmp_path):
    """The trace is a file the user downloads: it must not contain the test account's password - neither
    from the login before a test nor from a test that types the password itself."""
    base = sites()
    # 1. a test behind the login: the login happens before the trace starts, the trace is kept
    res = run_case(shop_case(base), ctx_for(base, store, FakeLLM(judge=badge_judge), tmp_path))
    assert res.status == "passed", res.reason
    assert res.evidence["trace"], "a test that does not type the password keeps its trace"
    text = _trace_text(tmp_path / "ev")
    assert "Add to cart" in text or "shop.html" in text          # the trace really recorded the test
    assert "demo123" not in text

    # 2. a login test types {{PASSWORD}} itself: it gets no trace file at all (first run and replay)
    llm = FakeLLM()
    llm.judge_fn = lambda p: {"verdict": "pass", "checks": [{"type": "url_path_equals", "value": "/app/shop.html"},
                                                           {"type": "text_visible", "value": "Blue Mug"}]}
    case = ExecCase(uid="case-login-tr", id="TC_LOGIN_TR", title="Valid login", start_url=base + "/login.html",
                    how=["Enter '{{USERNAME}}' in the 'Username' field", "Enter '{{PASSWORD}}' in the 'Password' field",
                         "Click the 'Login' button"], expected="The shop opens.")
    for mode in ("ai", "replay"):
        r = run_case(case, ctx_for(base, store, llm, tmp_path))
        assert (r.status, r.mode) == ("passed", mode), r.reason
        assert r.evidence["trace"] is None
        assert r.evidence["final_screenshot"]                     # the other evidence is still there
    assert "demo123" not in _trace_text(tmp_path / "ev")


def test_edited_case_is_learned_again(chromium, sites, store, tmp_path):
    base = sites()
    llm = FakeLLM(judge=honest_error_judge)
    case = wrong_password_case(base)
    assert run_case(case, ctx_for(base, store, llm, tmp_path)).mode == "ai"
    edited = case.model_copy(update={"expected": "An error message is shown."})
    assert run_case(edited, ctx_for(base, store, llm, tmp_path)).mode == "ai"     # fingerprint changed


def test_look_only_case_sees_all_page_text_and_input_type(chromium, sites, store, tmp_path):
    base = sites()

    def judge(p):
        ev = evidence(p)
        assert "Sign in" in ev["final_visible_text"]          # the judge gets ALL visible text, not only changes
        pw = next(e[0] for e in page_elements(p, "FINAL PAGE:\n") if e[2] == "Password")
        return {"verdict": "pass", "checks": [{"type": "element_type_equals", "element": pw, "value": "password"},
                                              {"type": "text_visible", "value": "Sign in"}]}

    case = ExecCase(uid="case-mask", id="TC_LOGIN_006", title="Password field masks input",
                    start_url=base + "/login.html", how=["Navigate to {{BASE_URL}}/login.html"],
                    expected="The password field is of type password.")
    res = run_case(case, ctx_for(base, store, FakeLLM(judge=judge), tmp_path))
    assert res.status == "passed", res.reason
    assert res.assertions[0].assertion.describe() == "password 'Password' is of type 'password'"


def test_parallel_run_same_results(chromium, sites, store, tmp_path):
    from executor.runner import run_cases
    base = sites()
    cases = [wrong_password_case(base).model_copy(update={"uid": f"wp-{i}", "id": f"TC_WP_{i}"}) for i in range(3)]
    cases.append(shop_case(base))

    ctx = ctx_for(base, store, FakeLLM(judge=badge_judge), tmp_path)
    events = []
    ctx.on_event = events.append
    results = run_cases(cases, ctx, execution_id="par", workers=3)
    assert [r.status for r in results] == ["passed"] * 4, [r.reason for r in results]
    assert [r.case_id for r in results] == [c.id for c in cases]
    assert sum(e["type"] == "case_done" for e in events) == 4
    assert len(store.list_results("par")) == 4
