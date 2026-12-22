"""A person is asked for help in the MIDDLE of a test (not only at login), and code steps are recognised from
the page's words. Pages are local; the "person" is simulated by the gate callback."""
from __future__ import annotations

import pytest
from playwright.sync_api import sync_playwright

from core.blockers import detect_blocker
from executor.agent import run_agent
from executor.case_input import Values
from executor.models import ExecCase
from executor.runner import ExecContext, ask_human
from executor.session import ExecSession
from executor.tests.fake_llm import FakeLLM

CODE_PAGE = """<h1>Check your phone</h1><p>Enter the 6-digit code we sent to +1 555 0100.</p>
<input id="c" inputmode="numeric" maxlength="6"><button onclick="document.body.innerHTML='<h1>Order placed</h1><button>Continue</button>'">Verify</button>"""
LOGIN_PAGE = """<h1>Sign in</h1><p>Enter the code from your card, then your password.</p>
<input name="user"><input type="password" name="pw"><input name="pin" maxlength="4"><button>Sign in</button>"""
PROMO_PAGE = """<h1>Checkout</h1><p>Have a promo? Enter the discount code below.</p><input name="promo" maxlength="10"><button>Apply</button>"""
FORM_PAGE = """<h1>Contact</h1><p>We sent you a code before? Not needed here.</p>
<input name="a"><input name="b"><input name="c"><input name="d"><input name="e" maxlength="6"><button>Send</button>"""


@pytest.fixture(scope="module")
def browser():
    try:
        pw = sync_playwright().start()
        b = pw.chromium.launch()
    except Exception as exc:
        pytest.skip(f"Playwright Chromium not available: {type(exc).__name__}")
    yield b
    b.close()
    pw.stop()


@pytest.mark.parametrize("html,kind", [(CODE_PAGE, "otp"), (LOGIN_PAGE, None), (PROMO_PAGE, None), (FORM_PAGE, None)])
def test_code_step_is_recognised_from_the_page_text(browser, html, kind):
    page = browser.new_page()
    page.set_content(html)
    b = detect_blocker(page)
    assert (b.kind if b else None) == kind
    page.close()


class FakeGate:
    """Plays the person: types the code into the page the test is on, like in the live browser."""

    def __init__(self, solve: bool = True) -> None:
        self.solve, self.calls = solve, []

    def wait(self, page, blocker, check):
        self.calls.append(blocker.kind)
        if self.solve:
            page.fill("#c", "123456")
            page.click("text=Verify")
        return check() is None


def _ctx(gate):
    return ExecContext(values=Values("http://shop.test"), llm=None, store=None, evidence_root=None, gate=gate)


def test_test_goes_on_after_a_person_solves_a_mid_test_code_step(browser):
    s = ExecSession(headless=True, browser=browser).start()
    try:
        s.page.set_content("<h1>Cart</h1><button onclick='toCode()'>Go to payment step</button><script>"
                           f"function toCode(){{ document.body.innerHTML = {CODE_PAGE!r}; }}</script>")
        case = ExecCase(uid="u1", id="TC_1", title="Go to the payment step", start_url="http://shop.test/cart",
                        how=["Click the 'Go to payment step' button", "Click the 'Continue' button"], expected="The payment step opens.")
        gate = FakeGate()
        out = run_agent(s, case, Values("http://shop.test"), FakeLLM(), on_blocker=lambda b: ask_human(_ctx(gate), s.page, b))
        assert gate.calls == ["otp"]
        assert not out.blocked and "Order placed" in s.page.inner_text("body")
    finally:
        s.close()


def test_without_help_the_test_is_reported_as_blocked(browser):
    s = ExecSession(headless=True, browser=browser).start()
    try:
        s.page.set_content(CODE_PAGE)
        case = ExecCase(uid="u2", id="TC_2", title="Verify", start_url="http://shop.test/verify",
                        how=["Click the 'Verify' button"], expected="Verified.")
        gate = FakeGate(solve=False)
        out = run_agent(s, case, Values("http://shop.test"), FakeLLM(), on_blocker=lambda b: ask_human(_ctx(gate), s.page, b))
        assert gate.calls == ["otp"] and out.blocked and "a person has to complete it" in out.reason
        assert ask_human(_ctx(None), s.page, detect_blocker(s.page)) is False      # no gate: nobody can help
    finally:
        s.close()


def test_a_site_that_blocks_automation_stops_the_test_with_the_reason(browser):
    from core.human_gate import BLOCKS_AUTOMATION
    from executor.runner import CannotRun, _not_run_cause

    class BlockingGate:
        last_result = None

        def wait(self, page, blocker, check):
            self.last_result = "blocked_by_site"
            return False

    s = ExecSession(headless=True, browser=browser).start()
    try:
        s.page.set_content(CODE_PAGE)
        with pytest.raises(CannotRun) as e:
            ask_human(_ctx(BlockingGate()), s.page, detect_blocker(s.page))
        assert str(e.value) == BLOCKS_AUTOMATION and e.value.blocked
        cause, fix = _not_run_cause(str(e.value))
        assert cause == "setup" and "allowlist" in fix
    finally:
        s.close()
