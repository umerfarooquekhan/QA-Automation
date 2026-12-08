"""Worker end-to-end: the real Phase 1 crawl() in a headless Chromium on a local site, a fake test-case
generator and a fake LLM (no internet, no DeepSeek). Skipped if Playwright's Chromium is not installed."""
import threading
import time
from types import SimpleNamespace

import pytest
from bson import ObjectId

import core.login
import explorer.crawler
from api.tests.site import start_site
from api.tests.test_control import sse_events
from api.worker import Worker
from explorer.fingerprint import fingerprint_snapshot
from generation.schema import Check, GeneratedTestCase, Step
from generation.test_case_generator import GenerationResult


@pytest.fixture(scope="module")
def chromium():
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:
        pytest.skip(f"Playwright Chromium not available: {type(exc).__name__}")


@pytest.fixture(scope="module")
def site():
    srv, base = start_site()
    yield base
    srv.shutdown()


@pytest.fixture
def tmp_data(tmp_path, monkeypatch):
    import api.services.live as live
    monkeypatch.setattr(explorer.crawler, "DATA_DIR", tmp_path)   # summary.json / CSV of the run
    monkeypatch.setattr(core.login, "DATA_DIR", tmp_path)         # saved login cookies
    monkeypatch.setattr(live, "LIVE_DIR", tmp_path / "live")      # live view frames
    return tmp_path


def fake_generate(llm, snap, *, requires_login=False, **kw):
    fp = fingerprint_snapshot(snap)
    name = (snap.title or "page").upper().replace(" ", "_")
    cases = [GeneratedTestCase(
        id=f"TC_{name}_{i:03d}", title=f"{snap.title} case {i}", type="ui",
        steps=[Step(n=1, action="navigate", value=snap.url)], expected_result="Page is shown",
        checks=[Check(check="url_unchanged")], source=src, confidence="high",
        needs_review=src == "assumed", page_url=snap.url, page_key=fp.key, page_name=snap.title,
        requires_login=requires_login) for i, src in ((1, "dom_fact"), (2, "assumed"))]
    return GenerationResult(cases=cases, page_name=snap.title, page_key=fp.key)


def fake_llm():
    return SimpleNamespace(usage=SimpleNamespace(calls=3, prompt_tokens=100, completion_tokens=20))


def make_worker(store, tmp_data, **kw):
    return Worker(store=store, generate_fn=fake_generate, llm_factory=fake_llm, headless=True,
                  data_dir=tmp_data, worker_id="test-worker", gate_requires_visible_browser=False, **kw)


def run_body(base, username):
    return {"url": base + "/index.html", "username": username, "password": "demo123",
            "limits": {"max_pages": 12, "max_depth": 3, "max_public": 4},
            "options": {"use_vision": False, "explore_public_pages": True, "click_discovery": False}}


def test_full_run_with_otp_done_by_the_human(chromium, site, tmp_data, client, store, new_run):
    run = new_run(**run_body(site, "otp"))

    def human(blocker, page):                     # the person types the code in the agent's browser
        page.fill("#code", "123456")
        page.click("button[type=submit]")

    w = make_worker(store, tmp_data, gate_hook=human)
    claimed = w.claim()
    assert str(claimed["_id"]) == run["id"]
    assert w.execute(claimed) == "finished"

    got = client.get(f"/api/runs/{run['id']}").json()
    assert (got["status"], got["stopped_reason"]) == ("completed", "finished")
    assert got["finished_at"] and got["human"] is None and got["has_screenshot"] is True
    c = got["counters"]
    assert c["human_handoffs"] == 1 and (c["llm_calls"], c["tokens"]) == (3, 120)
    paths = [p["url"].split(site)[1] for p in client.get(f"/api/runs/{run['id']}/pages").json() if p["status"] == "done"]
    assert paths[:2] == ["/index.html", "/login.html"]                 # login page written BEFORE logging in
    assert {"/about.html", "/app/dashboard.html", "/app/users.html", "/app/settings.html"} <= set(paths)
    assert "/logout" not in paths
    assert c["cases"] == 2 * len(paths) and c["needs_review"] == len(paths)

    # every document the crawler wrote carries the workspace
    for coll in (store.pages, store.frontier, store.cases, store.events):
        assert coll.count_documents({"run_id": run["id"], "workspace_id": {"$ne": "default"}}) == 0
        assert coll.count_documents({"run_id": run["id"]}) > 0
    assert store.secrets.count_documents({"run_id": run["id"]}) == 0  # password deleted after the run

    evs = sse_events(client, run["id"])
    types = [e["type"] for e in evs]
    assert types[0] == "status" and types[-2:] == ["status", "done"]
    assert {"log", "page", "progress", "human_needed", "human_resolved"} <= set(types)
    resolved = next(e for e in evs if e["type"] == "human_resolved")
    assert resolved["data"]["result"] == "done" and resolved["data"]["kind"] == "otp"
    last_progress = [e for e in evs if e["type"] == "progress"][-1]["data"]
    assert last_progress["pages_done"] == len(paths) and last_progress["max_pages"] == 12
    assert [e["id"] for e in evs] == list(range(1, len(evs) + 1))
    assert client.get(f"/api/runs/{run['id']}/screenshot").status_code == 200
    assert "demo123" not in str([e["data"] for e in evs])


def _run_in_thread(w):
    out = {}
    claimed = w.claim()
    t = threading.Thread(target=lambda: out.setdefault("reason", w.execute(claimed)))
    t.start()
    return t, out


def _wait_for(client, run_id, status, timeout=60):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] == status:
            return run
        time.sleep(0.2)
    raise AssertionError(f"run never reached {status}")


def test_skip_from_the_ui(chromium, site, tmp_data, client, store, new_run):
    run = new_run(**run_body(site, "otp"))
    t, out = _run_in_thread(make_worker(store, tmp_data))
    waiting = _wait_for(client, run["id"], "waiting_human")
    assert waiting["human"]["kind"] == "otp" and waiting["human"]["url"].endswith("/otp.html")
    assert client.post(f"/api/runs/{run['id']}/human-skip").status_code == 202
    t.join(60)
    assert out["reason"] == "login_failed"                   # the OTP was the login's last step
    done = client.get(f"/api/runs/{run['id']}").json()
    assert done["status"] == "stopped" and done["counters"]["pages_done"] >= 2   # public pages were still done
    assert any(e["type"] == "human_resolved" and e["data"]["result"] == "skipped" for e in sse_events(client, run["id"]))


def test_stop_from_the_ui_while_waiting(chromium, site, tmp_data, client, store, new_run):
    run = new_run(**run_body(site, "otp"))
    t, out = _run_in_thread(make_worker(store, tmp_data))
    _wait_for(client, run["id"], "waiting_human")
    assert client.post(f"/api/runs/{run['id']}/stop").json()["status"] == "stopping"
    t.join(60)
    done = client.get(f"/api/runs/{run['id']}").json()
    assert (out["reason"], done["status"], done["stopped_reason"]) == ("stopped_by_user", "stopped", "stopped_by_user")


def test_stop_between_pages(chromium, site, tmp_data, client, store, new_run):
    run = new_run(**run_body(site, "demo"))
    w = make_worker(store, tmp_data)
    claimed = w.claim()
    store.runs.update_one({"_id": ObjectId(run["id"])}, {"$set": {"control.stop": True}})
    assert w.execute(claimed) == "stopped_by_user"
    done = client.get(f"/api/runs/{run['id']}").json()
    assert done["status"] == "stopped"
    paths = {p["url"].split(site)[1] for p in client.get(f"/api/runs/{run['id']}/pages").json() if p["status"] == "done"}
    assert "/app/users.html" not in paths                    # the crawl loop never started


def test_wrong_password_and_bad_secret(chromium, site, tmp_data, client, store, new_run):
    run = new_run(**{**run_body(site, "demo"), "password": "wrong"})
    w = make_worker(store, tmp_data)
    assert w.execute(w.claim()) == "login_failed"
    run2 = new_run(**run_body(site, "demo"))
    store.secrets.update_one({"run_id": run2["id"]}, {"$set": {"password": "not-a-token"}})
    assert w.execute(w.claim()) == "secret_unavailable"
    assert client.get(f"/api/runs/{run2['id']}").json()["status"] == "stopped"


def test_otp_done_through_the_live_view(chromium, site, tmp_data, client, store, new_run):
    """The person never touches a browser window: they click and type into the live picture in the web app."""
    from datetime import datetime, timezone
    run = new_run(**run_body(site, "otp"))
    key = f"run-{run['id']}"

    def person_in_web_app(blocker, page):
        # what the web app sends: a click in the picture (0..1 coordinates), the code, then Enter
        assert client.get(f"/api/live/{key}/frame.jpg").status_code == 200      # the picture is there
        box = page.locator("#code").bounding_box()
        vp = page.viewport_size
        x, y = (box["x"] + box["width"] / 2) / vp["width"], (box["y"] + box["height"] / 2) / vp["height"]
        assert client.post(f"/api/live/{key}/input", json={"type": "click", "x": x, "y": y}).status_code == 202
        assert client.post(f"/api/live/{key}/input", json={"type": "type", "text": "123456"}).status_code == 202
        assert client.post(f"/api/live/{key}/input", json={"type": "key", "key": "Enter"}).status_code == 202

    w = make_worker(store, tmp_data, gate_hook=person_in_web_app)
    assert w.execute(w.claim()) == "finished"
    evs = sse_events(client, run["id"])
    assert next(e for e in evs if e["type"] == "human_resolved")["data"]["result"] == "done"
    assert store.db["live_inputs"].count_documents({"live_key": key, "done": True}) == 3
    # once the agent is not waiting, the web app can not send input
    assert client.post(f"/api/live/{key}/input", json={"type": "type", "text": "x"}).status_code == 409
    assert client.get("/api/live/run-0123456789abcdef01234567/frame.jpg").status_code == 404
    assert client.get("/api/live/../../etc/frame.jpg").status_code == 404
