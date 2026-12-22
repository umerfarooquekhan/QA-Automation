"""Guard rules added after a real run where correct app behaviour was marked failed:
- a field error "Required" next to an existing "* Required" note is a real outcome (count went up)
- "every record is still listed" expectations pass only when the page truly did not change
- new tab, download and link address are checkable
- the browser records new tabs and downloads, and waits while a page still shows a spinner
"""
from __future__ import annotations

import pytest

from executor.assertions import NO_CHANGE_RE, evaluate, expects_no_change, guard
from executor.models import Assertion
from executor.state import PageState


def st(text: str, url: str = "https://x.test/list", **kw) -> PageState:
    lines = [ln for ln in text.split("\n") if ln]
    return PageState(url=url, title="t", text=" ".join(lines), lines=lines, messages=kw.pop("messages", []),
                     elements=kw.pop("elements", []), **kw)


def test_second_copy_of_text_is_an_outcome():
    before = st("Add Employee\n* Required\nSave")
    after = st("Add Employee\nRequired\n* Required\nSave")
    ok, problems, _ = guard([Assertion(type="text_visible", value="Required")], final=after, before_trigger=before,
                            start_url=before.url, did_actions=True)
    assert ok, problems


def test_text_that_was_already_there_still_proves_nothing():
    same = st("Add Employee\n* Required\nSave")
    ok, problems, _ = guard([Assertion(type="text_visible", value="Required")], final=same, before_trigger=same,
                            start_url=same.url, did_actions=True)
    assert not ok and "none of the checks changed" in problems[0]


@pytest.mark.parametrize("expected,match", [
    ("All records remain listed and the URL does not change", True),
    ("The list still shows every candidate", True),
    ("A success message is shown and the employee is saved", False),
])
def test_no_change_wording(expected, match):
    assert bool(NO_CHANGE_RE.search(expected)) is match


@pytest.mark.parametrize("expected,no_change", [
    ("All records remain listed and the URL does not change", True),
    ("The list still shows every candidate", True),
    ("The user stays on the login page.", True),
    ("Nothing happens and the user stays on the page.", True),
    ("The field stays empty.", True),
    # "stays on the page" is about the address: these expect something NEW, so a dead button must not pass them
    ("An error message is shown and the user stays on the login page.", False),
    ("The user remains on the page and a validation message appears.", False),
    ("The form is saved and the user stays on the page.", False),
    ("A success message is shown and the employee is saved", False),
])
def test_expects_no_change(expected, no_change):
    assert expects_no_change(expected) is no_change


def test_no_change_passes_only_when_page_really_stayed_the_same():
    before = st("Directory\n(10) Records Found\nChris Collins")
    check = [Assertion(type="text_visible", value="(10) Records Found")]
    ok, _, _ = guard(check, final=st("Directory\n(10) Records Found\nChris Collins"), before_trigger=before,
                     start_url=before.url, did_actions=True, expects_no_change=True)
    assert ok
    changed = st("Directory\n(10) Records Found\nNo Records Found")
    ok, _, _ = guard(check, final=changed, before_trigger=before, start_url=before.url, did_actions=True,
                     expects_no_change=True)
    assert not ok
    ok, _, _ = guard(check, final=before, before_trigger=before, start_url=before.url, did_actions=True)
    assert not ok                       # without the wording in the expected result, no exception


def test_new_tab_download_and_link_checks():
    link = {"id": "e1", "tag": "a", "role": "link", "name": "LinkedIn", "href": "https://www.linkedin.com/company/x",
            "locator": {"role": "link", "name": "LinkedIn"}}
    before = st("Login", elements=[link])
    after = st("Login", elements=[link], new_tabs=["https://www.linkedin.com/company/x"], downloads=["cv.pdf"])
    tab = Assertion(type="new_tab_opened", value="linkedin.com")
    dl = Assertion(type="file_downloaded", value="cv.pdf")
    href = Assertion(type="link_href_contains", value="linkedin.com", locator=link["locator"])
    assert evaluate(tab, after)[0] and not evaluate(tab, before)[0]
    assert evaluate(dl, after)[0] and not evaluate(dl, before)[0]
    assert evaluate(href, before)[0]
    ok, problems, _ = guard([href, tab], final=after, before_trigger=before, start_url=before.url, did_actions=True)
    assert ok, problems


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright
    try:
        pw = sync_playwright().start()
        b = pw.chromium.launch()
    except Exception as exc:
        pytest.skip(f"Playwright Chromium not available: {type(exc).__name__}")
    yield b
    b.close()
    pw.stop()


def test_session_records_new_tab_and_download_and_waits_for_spinner(browser, tmp_path):
    from executor.session import ExecSession
    from executor.state import capture_state

    s = ExecSession(headless=True, browser=browser).start()
    try:
        s.page.set_content("""
          <a id="t" href="about:blank" target="_blank">Open docs</a>
          <a id="d" href="data:text/plain,hello" download="report.txt">Download report</a>
          <div id="sp" class="page-loading-spinner" style="width:20px;height:20px"></div>
          <script>setTimeout(() => { document.getElementById('sp').remove();
            document.body.insertAdjacentHTML('beforeend', '<p>Everything is loaded now, all rows shown.</p>'); }, 1200);</script>""")
        s.wait_loaded(timeout_ms=5000)
        assert "Everything is loaded" in s.page.inner_text("body")
        s.page.click("#t")
        with s.page.expect_download():
            s.page.click("#d")
        s.page.wait_for_timeout(300)
        state = capture_state(s.page)
        assert len(state.new_tabs) == 1
        assert state.downloads == ["report.txt"]
    finally:
        s.close()


def test_agent_waits_for_suggestions_and_options_are_visible(browser):
    from executor.agent import _is_suggest, _wait_options
    from executor.session import ExecSession
    from executor.state import capture_state

    s = ExecSession(headless=True, browser=browser).start()
    try:
        s.page.set_content("""
          <div class="oxd-autocomplete-wrapper"><label>Employee Name</label><input id="n" placeholder="Type for hints..."></div>
          <div id="list"></div>
          <script>document.getElementById('n').addEventListener('input', () => setTimeout(() => {
            document.getElementById('list').innerHTML = '<div role="listbox"><div role="option">Peter Mac Anderson</div></div>';
          }, 500));</script>""")
        state = capture_state(s.page)
        field = next(e for e in state.elements if e.get("tag") == "input")
        assert _is_suggest({"element": field["id"]}, state)
        s.page.fill("#n", "Pe")
        _wait_options(s)
        after = capture_state(s.page)
        assert any(e.get("role") == "option" and e.get("name") == "Peter Mac Anderson" for e in after.elements)
    finally:
        s.close()


# --- added after a run on a shop where correct behaviour came out "not confirmed" -----------------------------

ADDED = "The product is added to the cart and the cart icon updates to show 1 item."


def _shop(before_cart: bool):
    return st("Products\nAdd to cart\nAdd to cart\n" + ("cart 1\nRemove" if before_cart else "cart 0"))


def test_a_wrong_extra_not_visible_check_does_not_hide_a_proven_outcome():
    checks = [Assertion(type="text_visible", value="cart 1"),
              Assertion(type="text_not_visible", value="Add to cart")]   # untrue: five other products keep theirs
    before, after = _shop(False), _shop(True)
    ok, problems, results = guard(checks, final=after, before_trigger=before, start_url=before.url, did_actions=True,
                                  expected=ADDED)
    assert ok, problems
    assert [r.assertion.value for r in results] == ["cart 1"]       # the untrue check is not kept (nor replayed)


def test_not_visible_check_stays_when_disappearing_is_the_outcome():
    checks = [Assertion(type="text_visible", value="cart 1"),
              Assertion(type="text_not_visible", value="Add to cart")]
    before, after = _shop(False), _shop(True)
    ok, _, _ = guard(checks, final=after, before_trigger=before, start_url=before.url, did_actions=True,
                     expected="The 'Add to cart' button disappears and the cart shows 1 item.")
    assert not ok


def test_untrue_not_visible_check_alone_never_passes():
    checks = [Assertion(type="text_not_visible", value="Add to cart")]
    before, after = _shop(False), _shop(True)
    ok, _, _ = guard(checks, final=after, before_trigger=before, start_url=before.url, did_actions=True,
                     expected=ADDED)
    assert not ok


PW = {"role": "textbox", "name": "Password"}


def _login(value: str):
    field = {"tag": "input", "type": "password", "name": "Password", "locator": PW, "value": value}
    return st("Login\nUsername\nPassword", url="https://x.test/", elements=[field])


def test_property_of_the_typed_field_proves_a_typing_only_test():
    check = [Assertion(type="element_type_equals", value="password", locator=PW, element="password 'Password'")]
    before, after = _login(""), _login("secret")
    ok, problems, _ = guard(check, final=after, before_trigger=before, start_url=before.url, did_actions=True,
                            expected="The Password field shows dots", typed_into=[PW], only_typed=True)
    assert ok, problems
    # the same check after a click (a real action) still has to show a change
    ok, _, _ = guard(check, final=after, before_trigger=before, start_url=before.url, did_actions=True,
                     expected="The Password field shows dots", typed_into=[PW], only_typed=False)
    assert not ok
    # and a property of ANOTHER field proves nothing
    ok, _, _ = guard(check, final=after, before_trigger=before, start_url=before.url, did_actions=True,
                     expected="The Password field shows dots", typed_into=[{"role": "textbox", "name": "Username"}],
                     only_typed=True)
    assert not ok
