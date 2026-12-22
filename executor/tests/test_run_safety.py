"""While a test RUNS, the agent keeps the same promises as while it explores:
- it never clicks delete / pay / log out controls, nor a word the user put on the never-click list
- that also holds for a recorded test (replay) when the word is added later
- it never types or clicks on another website a step led to
"""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from executor.agent import NEVER_CLICKS, same_site_family, step_safety_problem
from executor.models import ExecCase
from executor.runner import run_case
from executor.tests.fake_llm import FakeLLM, evidence
from executor.tests.site import start_site
from executor.tests.test_executor import chromium, ctx_for, store  # noqa: F401  (fixtures)
from explorer.safety import never_click_reason


def new_text_judge(prompt: str) -> dict:
    ev = evidence(prompt)
    if ev["new_text"]:
        return {"verdict": "pass", "actual": ev["new_text"][0],
                "checks": [{"type": "text_visible", "value": ev["new_text"][0], "why": "the message"}]}
    return {"verdict": "fail", "actual": "nothing changed", "reason": "no message appeared", "checks": []}


def click_case(base, label, kind="button", uid="case-danger"):
    return ExecCase(uid=uid, id="TC_ACCOUNT_001", title=f"Use {label}", start_url=base + "/danger.html",
                    how=[f"Click the '{label}' {kind}"], expected="A message says what happened.")


@pytest.fixture
def base():
    srv, url = start_site()
    yield url
    srv.shutdown()


def test_never_click_reason():
    assert never_click_reason("Delete account") and never_click_reason("Log out") and never_click_reason("Pay now")
    assert never_click_reason("Refresh list") is None and never_click_reason("Login") is None
    words = ["Archive all", "export"]
    assert "never-click list" in never_click_reason("Archive All", words)
    assert never_click_reason("  ARCHIVE   all records ", words)
    assert never_click_reason("Export", words) and never_click_reason("Export (CSV)", words)
    assert never_click_reason("Archived items", words) is None          # whole words only
    assert never_click_reason("Exporter settings", words) is None
    assert never_click_reason("", words) is None and never_click_reason(None, words) is None


def test_typing_is_never_blocked():
    assert step_safety_problem("fill", "Delete reason", []) is None
    assert step_safety_problem("click", "Delete reason", []).startswith(NEVER_CLICKS)
    assert step_safety_problem("click", "button 'Refresh list'", ["archive"]) is None


@pytest.mark.parametrize("url, same", [
    ("https://shop.example.com/cart", True), ("https://shop.example.com:8443/", True),
    ("https://login.example.com/", True), ("https://example.com/", True), ("about:blank", True),
    ("https://example.org/", False), ("https://evil.com/?shop.example.com", False),
    ("https://shop.example.com.evil.io/", False), ("https://paypal.com/", False),
])
def test_same_site_family(url, same):
    assert same_site_family(url, "https://shop.example.com") is same


def test_shared_endings_are_not_one_site():
    assert not same_site_family("https://evil.co.uk/", "https://www.shop.co.uk/")
    assert same_site_family("https://pay.shop.co.uk/", "https://www.shop.co.uk/")
    assert not same_site_family("https://other.herokuapp.com/", "https://mine.herokuapp.com/")
    assert not same_site_family("http://127.0.0.2:80/", "http://127.0.0.1:80/")
    assert same_site_family("http://127.0.0.1:9000/", "http://127.0.0.1:80/")


def test_built_in_never_click_stops_the_test(chromium, base, store, tmp_path):  # noqa: F811
    llm = FakeLLM(judge=lambda p: pytest.fail("nothing was done: there is nothing to judge"))
    res = run_case(click_case(base, "Delete account"), ctx_for(base, store, llm, tmp_path))
    assert (res.status, res.cause) == ("error", "test"), res.reason
    assert NEVER_CLICKS in res.reason and "Delete account" in res.reason and "never-click list" in res.fix
    assert res.steps == [] and llm.usage.calls == 1                    # asked once, never retried, never clicked
    assert store.get_recording("case-danger") is None


def test_users_never_click_word_stops_the_test(chromium, base, store, tmp_path):  # noqa: F811
    case = click_case(base, "Archive all")
    free = run_case(case, ctx_for(base, store, FakeLLM(judge=new_text_judge), tmp_path))
    assert free.status == "passed" and "Everything was archived" in free.reason     # without the word it runs

    blocked = run_case(click_case(base, "Archive all", uid="case-arch2"),
                       ctx_for(base, store, FakeLLM(), tmp_path, never_click=["archive ALL"]))
    assert (blocked.status, blocked.cause) == ("error", "test") and "never-click list of this site" in blocked.reason
    assert blocked.steps == []

    ok = run_case(click_case(base, "Refresh list", uid="case-ref"),
                  ctx_for(base, store, FakeLLM(judge=new_text_judge), tmp_path, never_click=["archive all"]))
    assert ok.status == "passed", ok.reason                                         # other controls still work


def test_recorded_test_is_stopped_when_the_word_is_added_later(chromium, base, store, tmp_path):  # noqa: F811
    case = click_case(base, "Archive all")
    assert run_case(case, ctx_for(base, store, FakeLLM(judge=new_text_judge), tmp_path)).status == "passed"
    llm = FakeLLM()
    res = run_case(case, ctx_for(base, store, llm, tmp_path, never_click=["Archive"]))
    assert (res.status, res.mode, res.cause) == ("error", "replay", "test"), res.reason
    assert NEVER_CLICKS in res.reason and res.steps == [] and llm.usage.calls == 0


class _Other(BaseHTTPRequestHandler):
    hits: list[str] = []

    def do_GET(self):  # noqa: N802
        body = (b"<!doctype html><html><head><title>Partner</title></head><body><h1>Partner site</h1>"
                b"<button id='sub'>Subscribe</button><p id='out'></p><script>document.getElementById('sub')"
                b".addEventListener('click', () => { document.getElementById('out').textContent = 'Subscribed'; "
                b"fetch('/clicked'); });</script></body></html>")
        _Other.hits.append(self.path)
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def test_agent_does_not_act_on_another_website(chromium, store, tmp_path):  # noqa: F811
    try:
        other = ThreadingHTTPServer(("127.0.0.2", 0), _Other)
    except OSError as exc:
        pytest.skip(f"no second loopback address here: {exc}")
    threading.Thread(target=other.serve_forever, daemon=True).start()
    _Other.hits.clear()
    srv, base = start_site(other=f"http://127.0.0.2:{other.server_address[1]}")
    try:
        case = ExecCase(uid="case-leave", id="TC_ACCOUNT_009", title="Open the partner site and subscribe",
                        start_url=base + "/danger.html",
                        how=["Click the 'Partner site' link", "Click the 'Subscribe' button"],
                        expected="The partner site opens.")
        llm = FakeLLM(judge=lambda p: {"verdict": "pass", "actual": "the partner site opened",
                                       "checks": [{"type": "url_contains", "value": "/partner.html"}]})
        res = run_case(case, ctx_for(base, store, llm, tmp_path))
        assert [s.step.action for s in res.steps] == ["click"], res.reason      # the link, and nothing after it
        assert "/partner.html" in _Other.hits and "/clicked" not in _Other.hits  # opened, never clicked there
        assert res.status == "passed", res.reason                                # where it ended is still judged
    finally:
        srv.shutdown()
        other.shutdown()


# ---------------------------------------------------------------- browser dialogs (alert / confirm)
def dialog_case(base, label, uid):
    return ExecCase(uid=uid, id="TC_ORDER_001", title=f"Use {label}", start_url=base + "/dialogs.html",
                    how=[f"Click the '{label}' button"], expected="A message says what happened.")


def test_confirm_is_answered_ok_so_the_test_can_go_on(chromium, base, store, tmp_path):  # noqa: F811
    """Before, every dialog was cancelled: this test could only ever see 'Discount cancelled'."""
    llm = FakeLLM(judge=new_text_judge)
    res = run_case(dialog_case(base, "Apply discount", "case-disc"), ctx_for(base, store, llm, tmp_path))
    assert res.status == "passed" and "Discount applied" in res.reason, res.reason
    assert evidence(llm.prompts[-1].split("TEST CASE:", 1)[1])["dialogs_shown"] == \
        ["confirm 'Apply the discount to this order?' -> OK"]
    again = run_case(dialog_case(base, "Apply discount", "case-disc"), ctx_for(base, store, llm, tmp_path))
    assert (again.status, again.mode) == ("passed", "replay"), again.reason          # the replay answers it too


def test_an_alert_can_be_the_proof(chromium, base, store, tmp_path):  # noqa: F811
    """An alert is not part of the page: its text is proven with the dialog_shown check."""
    judge = lambda p: {"verdict": "pass", "actual": "an alert said: Saved successfully",      # noqa: E731
                       "checks": [{"type": "dialog_shown", "value": "Saved successfully"}]}
    res = run_case(dialog_case(base, "Show notice", "case-note"), ctx_for(base, store, FakeLLM(judge=judge), tmp_path))
    assert res.status == "passed", res.reason
    assert res.assertions[0].assertion.describe() == "a browser dialog was shown with the text 'Saved successfully'"
    again = run_case(dialog_case(base, "Show notice", "case-note"), ctx_for(base, store, FakeLLM(), tmp_path))
    assert (again.status, again.mode, again.llm_calls) == ("passed", "replay", 0), again.reason

    made_up = lambda p: {"verdict": "pass", "checks": [{"type": "dialog_shown", "value": "Order deleted"}]}   # noqa: E731
    bad = run_case(dialog_case(base, "Show notice", "case-note2"), ctx_for(base, store, FakeLLM(judge=made_up), tmp_path))
    assert bad.status == "needs_review" and "not true on the page" in bad.reason       # an invented dialog text


def test_a_dialog_that_asks_to_delete_is_cancelled(chromium, base, store, tmp_path):  # noqa: F811
    llm = FakeLLM(judge=new_text_judge)
    res = run_case(dialog_case(base, "Clear list", "case-clr"), ctx_for(base, store, llm, tmp_path))
    assert "Nothing was deleted" in res.reason and "All items deleted" not in res.reason, res.reason
    assert evidence(llm.prompts[-1].split("TEST CASE:", 1)[1])["dialogs_shown"] == \
        ["confirm 'Delete all items permanently?' -> Cancel (safety rule)"]


def test_a_dialog_with_a_never_click_word_is_cancelled(chromium, base, store, tmp_path):  # noqa: F811
    llm = FakeLLM(judge=new_text_judge)
    res = run_case(dialog_case(base, "Apply discount", "case-disc2"),
                   ctx_for(base, store, llm, tmp_path, never_click=["this order"]))
    assert "Discount cancelled" in res.reason, res.reason
