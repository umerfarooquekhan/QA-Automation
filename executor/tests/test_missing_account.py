"""A test that types the test account must never run with empty fields (QA feedback, Dec 2026: a login test
ran without an account, the username stayed empty and the report blamed the app).
- without the account it is "could not run" with cause "setup", and no browser or AI is used
- the judge is told in words when a typed value ended up empty
"""
from __future__ import annotations

from executor.case_input import Values, account_placeholders, missing_account
from executor.judge import _action_line
from executor.models import ExecCase, RecordedStep
from executor.runner import ExecContext, run_case

STEPS = ["Enter '{{USERNAME}}' in the 'Username' field", "Click the 'Login' button"]


class NoLLM:
    def chat_json(self, *a, **kw):
        raise AssertionError("the AI must not be called for a test that can not run")


def _case(how):
    return ExecCase(uid="u1", id="TC_LOGIN_004", title="Login with empty password",
                    start_url="http://127.0.0.1:9/login.html", how=how, expected="A password error is shown.")


def test_placeholders_found():
    assert account_placeholders(STEPS) == {"{{USERNAME}}"}
    assert account_placeholders(["Enter 'abc' in the field", None]) == set()


def test_missing_account_reasons():
    assert missing_account(STEPS, "demo", None) is None                      # the username is all it types
    assert "no test account" in missing_account(STEPS, None, None)
    pw = ["Enter '{{PASSWORD}}' in the 'Password' field"]
    assert "password" in missing_account(pw, "demo", "")
    assert missing_account(pw, "demo", "demo123") is None
    assert missing_account(["Click the 'Login' button"], None, None) is None  # types no account: runs without one


def test_case_without_account_is_not_run(tmp_path):
    ctx = ExecContext(values=Values("http://127.0.0.1:9", None, None), llm=NoLLM(), evidence_root=tmp_path)
    res = run_case(_case(STEPS), ctx)
    assert res.status == "error" and res.cause == "setup"
    assert "no test account" in res.reason and "exploration" in res.fix
    assert res.steps == [] and res.llm_calls == 0
    assert not any(tmp_path.iterdir())                                        # no browser was opened


def test_judge_is_told_when_nothing_was_typed():
    step = RecordedStep(action="fill", element="textbox 'Username'", value="{{USERNAME}}")
    assert "NOTHING was typed" in _action_line(step, Values("http://x", None, None))
    assert "NOTHING was typed" not in _action_line(step, Values("http://x", "demo", None))
    click = RecordedStep(action="click", element="button 'Login'")
    assert "NOTHING" not in _action_line(click, Values("http://x", None, None))
