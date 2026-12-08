"""Run report: counts by outcome, where to fix, results by page, plain "why" lines, and the PDF download."""
from datetime import datetime, timedelta, timezone

import pytest

from generation.schema import GeneratedTestCase, Step

JPEG = bytes.fromhex("ffd8ffe000104a46494600010100000100010000ffdb004300") + b"\x08" * 64 + bytes.fromhex("ffd9")


@pytest.fixture(scope="module")
def te_chromium():
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:
        pytest.skip(f"Playwright Chromium not available: {type(exc).__name__}")


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    import api.routes.executions as ex_routes
    root = tmp_path / "executions"
    monkeypatch.setattr(ex_routes, "EVIDENCE_ROOT", root)
    return root


def _seed(store, run_id, root):
    cases = [GeneratedTestCase(id=f"TC_{n}", title=t, type="positive", steps=[Step(n=1, action="navigate", value="{{PAGE_URL}}")],
                               expected_result="x", page_url=f"https://shop.test/{p}", page_name=p)
             for n, t, p in [("A", "Log in", "login"), ("B", "Search by id", "employee_list"), ("C", "Open admin", "admin"),
                             ("D", "Sort posts", "employee_list")]]
    store.save_test_cases(run_id, cases)
    by_title = {d["title"]: str(d["_id"]) for d in store.cases.find({"run_id": run_id})}
    uid = {"A": by_title["Log in"], "B": by_title["Search by id"], "C": by_title["Open admin"], "D": by_title["Sort posts"]}
    t0 = datetime(2026, 11, 25, 9, 0, tzinfo=timezone.utc)
    eid = str(store.db["executions"].insert_one({
        "run_id": run_id, "case_uids": list(uid.values()), "status": "completed", "counts": {}, "workspace_id": store.workspace_id,
        "created_at": t0, "started_at": t0, "finished_at": t0 + timedelta(seconds=125)}).inserted_id)
    folder = root / eid / "TC_B"
    folder.mkdir(parents=True)
    for name in ("step_01.jpg", "step_02.jpg", "final.jpg"):
        (folder / name).write_bytes(JPEG)

    def res(cid, status, **kw):
        store.db["execution_results"].insert_one({
            "execution_id": eid, "case_uid": uid[cid], "case_id": f"TC_{cid}", "title": cid, "expected": "The result is shown.",
            "status": status, "mode": "ai", "started_at": t0, "duration_s": 12.3, "workspace_id": store.workspace_id, **kw})

    res("A", "passed", assertions=[{"assertion": {"type": "url_contains", "value": "/dashboard"}, "passed": True, "actual": "x"}])
    res("B", "failed", actual="The list showed No Records Found.", reason="no employee shown", cause="test",
        fix="Search for an id shown in the list.",
        steps=[{"step": {"action": "fill", "element": "textbox 'Employee Id'", "value": "123445z"}, "ok": True,
                "screenshot": str(folder / "step_01.jpg")},
               {"step": {"action": "click", "element": "button 'Search'"}, "ok": True, "screenshot": str(folder / "step_02.jpg")}],
        evidence={"final_screenshot": str(folder / "final.jpg"), "video": "/elsewhere/secret.webm"})
    res("C", "blocked", reason="otp on https://shop.test/admin: a person has to complete it")
    res("D", "needs_review", reason="The evidence does not show it.", cause="unclear")
    return eid


def test_report_json(client, store, new_run, evidence):
    run = new_run()
    eid = _seed(store, run["id"], evidence)
    r = client.get(f"/api/executions/{eid}/report")
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["total"] == 4 and rep["counts"] == {"failed": 1, "not_confirmed": 1, "not_run": 1, "passed": 1}
    assert rep["pass_rate"] == 25 and rep["duration_s"] == 125
    assert rep["causes"] == {"app": 0, "test": 1, "setup": 1, "unclear": 1}     # old blocked result -> setup
    assert [p["page"] for p in rep["pages"]][0] == "Employee list" and rep["pages"][0]["total"] == 2
    assert [t["case_id"] for t in rep["tests"]] == ["TC_B", "TC_D", "TC_C", "TC_A"]   # what needs work first
    b = rep["tests"][0]
    assert b["why"] == "The list showed No Records Found." and b["fix"] == "Search for an id shown in the list."
    assert b["before_screenshot"].endswith("/step_01.jpg") and b["final_screenshot"].endswith("/final.jpg")
    assert b["steps"][0]["text"] == "fill textbox 'Employee Id' = '123445z'"
    assert rep["tests"][3]["why"] == "Proven: URL contains '/dashboard'."


def test_report_pdf(te_chromium, client, store, new_run, evidence):
    run = new_run()
    eid = _seed(store, run["id"], evidence)
    r = client.get(f"/api/executions/{eid}/report.pdf")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/pdf" and r.content[:4] == b"%PDF"
    assert 'filename="proofrun-report-' in r.headers["content-disposition"]


def test_pdf_html_inlines_only_evidence_files(store, new_run, evidence, tmp_path):
    from api.routes.executions import _evidence_path
    from api.services.report import build_report
    from api.services.report_pdf import render_html
    run = new_run()
    eid = _seed(store, run["id"], evidence)
    outside = tmp_path / "private.jpg"
    outside.write_bytes(JPEG)
    assert _evidence_path(str(outside)) is None                     # never read a file outside the evidence folder
    ex = store.db["executions"].find_one({})
    html = render_html(build_report(store.db, ex, lambda uid, p: _evidence_path(p)))
    assert html.count("data:image/jpeg;base64,") == 2                  # before + after of the failed test
    assert "Fix the test." in html and "Search for an id shown in the list." in html
    assert "1 of 4 tests passed" in html
