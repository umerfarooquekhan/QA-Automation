"""A login that fails is tried ONCE per run, not once per test.

Before, a wrong password on a plan of 100 tests meant about 100 failed logins on the customer's site within a
minute - enough to lock the test account. Now the tests that need the login are reported as "could not run"
straight away, and the tests that do not need it still run.
"""
from __future__ import annotations

import executor.runner as runner
from core.login import Credentials
from executor.case_input import Values
from executor.models import ExecCase
from executor.runner import ExecContext, run_cases
from executor.tests.fake_llm import FakeLLM
from executor.tests.test_executor import chromium, honest_error_judge, sites, store, wrong_password_case  # noqa: F401


def _counting_login(monkeypatch) -> list[str]:
    calls: list[str] = []
    real = runner.login

    def counted(session, url, creds, *a, **k):
        calls.append(creds.password)
        return real(session, url, creds, *a, **k)

    monkeypatch.setattr(runner, "login", counted)
    return calls


def _shop_cases(base, n):
    return [ExecCase(uid=f"shop-{i}", id=f"TC_SHOP_{i:03d}", title=f"Add the mug {i}", start_url=base + "/app/shop.html",
                     requires_login=True, how=["Click the 'Add to cart' button"], expected="The cart badge shows 1.")
            for i in range(1, n + 1)]


def _ctx(base, store, tmp_path, password):  # noqa: F811
    return ExecContext(values=Values(base, "demo", password), llm=FakeLLM(judge=honest_error_judge), store=store,
                       evidence_root=tmp_path / "ev", headless=True, credentials=Credentials("demo", password),
                       login_url=base + "/login.html", video=False)


def test_wrong_password_is_tried_once_for_the_whole_plan(chromium, sites, store, tmp_path, monkeypatch):  # noqa: F811
    base = sites()
    calls = _counting_login(monkeypatch)
    cases = _shop_cases(base, 5) + [wrong_password_case(base)]          # the last one needs no login
    results = run_cases(cases, _ctx(base, store, tmp_path, "WRONG-password"), workers=3)

    assert len(calls) == 1, f"the login was tried {len(calls)} times"
    by_id = {r.case_id: r for r in results}
    for i in range(1, 6):
        r = by_id[f"TC_SHOP_{i:03d}"]
        assert (r.status, r.cause) == ("error", "setup"), r.reason
        assert r.reason.startswith("login failed:") and "not tried again" in r.reason
        assert "test account" in r.fix
    assert by_id["TC_LOGIN_005"].status == "passed", by_id["TC_LOGIN_005"].reason   # the public test still ran


def test_a_good_login_is_done_once_and_shared(chromium, sites, store, tmp_path, monkeypatch):  # noqa: F811
    from executor.tests.test_executor import badge_judge
    base = sites()
    calls = _counting_login(monkeypatch)
    ctx = _ctx(base, store, tmp_path, "demo123")
    ctx.llm = FakeLLM(judge=badge_judge)
    results = run_cases(_shop_cases(base, 3), ctx, workers=3)
    assert [r.status for r in results] == ["passed"] * 3, [r.reason for r in results]
    assert len(calls) == 1 and ctx.login_failed is None                  # warm-up only; the tests reuse its session
