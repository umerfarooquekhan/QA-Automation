"""A test that crashes, or a browser that dies, must never stop the other tests of the plan from running."""
from __future__ import annotations

import pytest

import executor.runner as runner
from executor.case_input import Values
from executor.models import CaseResult, ExecCase
from executor.runner import ExecContext, run_cases


def _case(i: int) -> ExecCase:
    return ExecCase(uid=f"u{i}", id=f"TC_{i:03d}", title=f"test {i}", start_url="http://x.test/", how=["Open the page"], expected="It opens.")


@pytest.mark.parametrize("workers", [1, 3])
def test_every_test_gets_a_result_even_when_some_crash(monkeypatch, workers):
    calls, logs = [], []

    def fake_run_case(case, ctx, *, execution_id, browser):
        calls.append(case.id)
        n = int(case.id[3:])
        if n % 4 == 0:
            raise RuntimeError("Target page, context or browser has been closed")
        if n == 6:
            browser.close()                    # the browser dies: the next test must get a new one
        return CaseResult(case_uid=case.uid, case_id=case.id, title=case.title, expected=case.expected,
                          status="passed", mode="replay")

    monkeypatch.setattr(runner, "run_case", fake_run_case)
    monkeypatch.setattr(runner, "warm_up_login", lambda cases, ctx: None)
    cases = [_case(i) for i in range(1, 21)]
    ctx = ExecContext(values=Values("http://x.test", None, None), llm=None, store=None, headless=True,
                      on_event=lambda e: logs.append(e))
    results = run_cases(cases, ctx, execution_id="t", workers=workers)

    assert len(results) == 20 and sorted(calls) == sorted(c.id for c in cases)
    crashed = [r for r in results if r.status == "error"]
    assert [r.case_id for r in crashed] == ["TC_004", "TC_008", "TC_012", "TC_016", "TC_020"]
    assert all("unexpected error" in r.reason and r.cause == "unclear" for r in crashed)
    assert any("unexpected error RuntimeError" in str(e.get("message")) for e in logs)
