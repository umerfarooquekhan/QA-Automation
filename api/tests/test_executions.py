"""Execution through the API + worker: approved cases are run by the executor (fake AI, local site)."""
import pytest
from bson import ObjectId

import core.login
import executor.tests.test_executor as te
from api.worker import Worker
from executor.tests.fake_llm import FakeLLM
from executor.tests.site import start_site
from generation.schema import GeneratedTestCase, Step


@pytest.fixture(scope="module")
def shop():
    srv, base = start_site("v1")
    yield base
    srv.shutdown()


@pytest.fixture
def env(tmp_path, monkeypatch):
    import api.services.live as live
    import api.routes.executions as ex_routes
    monkeypatch.setattr(core.login, "DATA_DIR", tmp_path)
    monkeypatch.setattr(live, "LIVE_DIR", tmp_path / "live")
    monkeypatch.setattr(ex_routes, "EVIDENCE_ROOT", tmp_path / "executions")
    return tmp_path


def judge(p):
    return te.badge_judge(p)


def seed(store, run_id, base, approve=True):
    cases = [
        GeneratedTestCase(id="TC_LOGIN_005", title="Login with wrong password", type="negative",
                          steps=[Step(n=1, action="fill", target_label="the 'Username' field", value="{{USERNAME}}"),
                                 Step(n=2, action="fill", target_label="the 'Password' field", value="wrong-password-123"),
                                 Step(n=3, action="click", target_label="the 'Login' button")],
                          expected_result="An error message is shown and the user stays on the login page.",
                          page_url=base + "/login.html", page_key="login"),
        GeneratedTestCase(id="TC_SHOP_001", title="Add the mug to the cart", type="positive",
                          steps=[Step(n=1, action="click", target_label="the 'Add to cart' button")],
                          expected_result="The cart badge shows 1.", page_url=base + "/app/shop.html",
                          page_key="shop", requires_login=True),
    ]
    store.save_test_cases(run_id, cases)
    if approve:
        store.cases.update_many({"run_id": run_id}, {"$set": {"review_status": "approved"}})
    return [str(d["_id"]) for d in store.cases.find({"run_id": run_id})]


def worker(store, env):
    return Worker(store=store, llm_factory=lambda: FakeLLM(judge=judge), headless=True, data_dir=env,
                  worker_id="exec-test")


def test_execution_end_to_end(te_chromium, shop, env, client, store, new_run):
    run = new_run(url=shop + "/login.html", username="demo", password="demo123")
    seed(store, run["id"], shop)

    assert client.post(f"/api/runs/{run['id']}/executions", json={"scope": "approved"}).status_code == 422   # needs password
    r = client.post(f"/api/runs/{run['id']}/executions", json={"scope": "approved", "password": "demo123", "workers": 2})
    assert r.status_code == 201, r.text
    ex = r.json()
    assert (ex["status"], ex["total"], ex["workers"]) == ("queued", 2, 2) and "demo123" not in r.text

    w = worker(store, env)
    claimed = w.claim_execution()
    assert str(claimed["_id"]) == ex["id"]
    assert w.execute_tests(claimed) == "finished"

    got = client.get(f"/api/executions/{ex['id']}").json()
    assert got["status"] == "completed" and got["counts"] == {"passed": 2} and got["done"] == 2
    assert store.secrets.count_documents({"run_id": ex["id"]}) == 0                 # password gone
    res = client.get(f"/api/executions/{ex['id']}/results").json()
    assert {x["case_id"]: (x["status"], x["mode"]) for x in res} == {"TC_LOGIN_005": ("passed", "ai"),
                                                                    "TC_SHOP_001": ("passed", "ai")}
    shop_res = next(x for x in res if x["case_id"] == "TC_SHOP_001")
    assert shop_res["checks"] == [{"text": "span [data-test=cart-badge] shows exactly '1'", "passed": True, "actual": "'1'"}]
    img = client.get(shop_res["final_screenshot"])
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
    assert client.get(shop_res["trace"]).headers["content-type"] == "application/zip"
    assert client.get(f"/api/executions/{ex['id']}/files/{shop_res['case_uid']}/..%2F..%2Fsecret").status_code == 404
    # the browsers are idle now: their last pictures are removed, so no slot shows a test that already ended
    assert client.get(f"/api/live/exec-{ex['id']}-0/frame.jpg").status_code == 404

    types = [e["type"] for e in _exec_events(client, ex["id"])]
    assert types.count("case_started") == 2 and types.count("case_done") == 2 and types[-1] == "done"

    # second execution: both tests replay without the AI
    ex2 = client.post(f"/api/runs/{run['id']}/executions", json={"password": "demo123"}).json()
    w.execute_tests(w.claim_execution())
    res2 = client.get(f"/api/executions/{ex2['id']}/results").json()
    assert {(x["status"], x["mode"], x["llm_calls"]) for x in res2} == {("passed", "replay", 0)}
    assert [e["id"] for e in client.get("/api/executions").json()][:2] == [ex2["id"], ex["id"]]


def _exec_events(client, eid):
    out, ev = [], {}
    with client.stream("GET", f"/api/executions/{eid}/events") as r:
        for line in r.iter_lines():
            if line.startswith("event: "):
                ev["type"] = line[7:]
            elif line == "" and ev:
                out.append(ev)
                ev = {}
    return out


def test_execution_rules(client, store, new_run, env):
    run = new_run(url="http://127.0.0.1:9/login.html", username="demo", password="demo123")
    uids = seed(store, run["id"], "http://127.0.0.1:9", approve=False)
    r = client.post(f"/api/runs/{run['id']}/executions", json={"scope": "approved"})
    assert r.status_code == 422 and "approve" in r.text
    plan = client.post(f"/api/runs/{run['id']}/executions", json={"password": "demo123"})   # default scope: the whole plan
    assert plan.status_code == 201 and plan.json()["total"] == len(uids)
    client.post(f"/api/executions/{plan.json()['id']}/stop")
    store.cases.update_many({"run_id": run["id"]}, {"$set": {"review_status": "rejected"}})
    empty = client.post(f"/api/runs/{run['id']}/executions", json={"scope": "plan"})
    assert empty.status_code == 422 and "removed from the plan" in empty.text
    assert client.post(f"/api/runs/{run['id']}/executions", json={"scope": "selected"}).status_code == 422
    ok = client.post(f"/api/runs/{run['id']}/executions", json={"scope": "selected", "case_uids": uids[:1]})
    assert ok.status_code == 201 and ok.json()["total"] == 1                    # login page test: no password needed
    stop = client.post(f"/api/executions/{ok.json()['id']}/stop").json()
    assert stop["status"] == "stopped"
    assert client.post(f"/api/executions/{ok.json()['id']}/stop").status_code == 409
    assert client.get("/api/executions/0123456789abcdef01234567").status_code == 404
    assert store.db["executions"].find_one({"_id": ObjectId(ok.json()["id"])})["workspace_id"] == "default"


@pytest.fixture(scope="module")
def te_chromium():
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:
        pytest.skip(f"Playwright Chromium not available: {type(exc).__name__}")
