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


class WorkerKilled(BaseException):
    pass


class FlakyStore:
    """A database that sometimes fails: every 5th save raises once (then works when tried again)."""
    def __init__(self):
        self.saved, self.n = [], 0

    def save_result(self, execution_id, r):
        self.n += 1
        if self.n % 5 == 0:
            raise ConnectionError("database busy (too many operations)")
        self.saved.append(r.case_id)

    def get_recording(self, uid):
        return None


@pytest.mark.parametrize("workers", [1, 3])
def test_database_hiccups_and_a_dying_worker_do_not_lose_tests(monkeypatch, workers):
    died = set()

    def fake_run_case(case, ctx, *, execution_id, browser):
        if case.id == "TC_007" and case.id not in died:
            died.add(case.id)
            raise WorkerKilled("worker thread killed")     # not an Exception: ends the whole worker
        return CaseResult(case_uid=case.uid, case_id=case.id, title=case.title, expected=case.expected,
                          status="passed", mode="replay")

    events = {"n": 0}

    def flaky_events(e):
        events["n"] += 1
        if events["n"] % 7 == 0:
            raise ConnectionError("database busy")

    stop_calls = {"n": 0}

    def flaky_stop():
        stop_calls["n"] += 1
        if stop_calls["n"] % 3 == 0:
            raise ConnectionError("database busy")
        return False

    monkeypatch.setattr(runner, "run_case", fake_run_case)
    monkeypatch.setattr(runner, "warm_up_login", lambda cases, ctx: None)
    monkeypatch.setattr(runner.time, "sleep", lambda s: None)
    store = FlakyStore()
    cases = [_case(i) for i in range(1, 21)]
    ctx = ExecContext(values=Values("http://x.test", None, None), llm=None, store=store, headless=True,
                      on_event=flaky_events, should_stop=flaky_stop)
    results = run_cases(cases, ctx, execution_id="t", workers=workers)
    assert sorted(r.case_id for r in results) == sorted(c.id for c in cases)
    assert all(r.status == "passed" for r in results)            # TC_007 ran again after its worker died
    assert sorted(store.saved) == sorted(c.id for c in cases)    # every result reached the database


@pytest.mark.parametrize("workers", [1, 3])
def test_a_test_that_always_stops_its_worker_does_not_block_the_plan(monkeypatch, workers):
    def fake_run_case(case, ctx, *, execution_id, browser):
        if case.id == "TC_001":
            raise WorkerKilled("this test always takes its worker down")
        return CaseResult(case_uid=case.uid, case_id=case.id, title=case.title, expected=case.expected,
                          status="passed", mode="replay")

    monkeypatch.setattr(runner, "run_case", fake_run_case)
    monkeypatch.setattr(runner, "warm_up_login", lambda cases, ctx: None)
    store = FlakyStore()
    monkeypatch.setattr(store, "save_result", lambda eid, r: store.saved.append(r.case_id))
    cases = [_case(i) for i in range(1, 21)]
    ctx = ExecContext(values=Values("http://x.test", None, None), llm=None, store=store, headless=True)
    results = run_cases(cases, ctx, execution_id="t", workers=workers)
    by_id = {r.case_id: r for r in results}
    assert sorted(by_id) == sorted(c.id for c in cases)
    assert by_id["TC_001"].status == "error"
    assert all(r.status == "passed" for cid, r in by_id.items() if cid != "TC_001")
    assert sorted(store.saved) == sorted(c.id for c in cases)


def test_error_result_never_fails_to_build(monkeypatch):
    """Even with a result model that lacks the optional fields, a crashed test still gets its result."""
    class Strict:
        def __init__(self):
            object.__setattr__(self, "reason", "")

        def __setattr__(self, k, v):
            if k in ("cause", "fix"):
                raise ValueError(f'"CaseResult" object has no field "{k}"')
            object.__setattr__(self, k, v)

    monkeypatch.setattr(runner, "_base", lambda case, mode: Strict())
    r = runner._crashed(_case(1), RuntimeError("boom"))
    assert "boom" in r.reason
