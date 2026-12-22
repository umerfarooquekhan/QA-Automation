from api.services.secrets import SecretBox
from api.tests.conftest import TEST_KEY, VALID_RUN
from api.tests.fake_crawler import fake_crawl

SECRET = VALID_RUN["password"]


def test_create_run_queues_and_hides_password(client, store, new_run):
    run = new_run()
    assert run["status"] == "queued"
    assert run["environment"] == "staging"
    assert run["host"] == "127.0.0.1:8800"
    assert run["has_password"] is True
    assert run["username_masked"] == "de***"
    assert run["never_touch"] == ["Archive", "Export all"]          # trimmed + de-duplicated
    assert run["counters"]["pages_done"] == 0 and run["counters"]["human_handoffs"] == 0
    assert SECRET not in str(run)

    doc = store.runs.find_one({})
    assert doc["workspace_id"] == "default" and "password" not in doc
    sec = store.secrets.find_one({"run_id": run["id"]})
    assert sec["workspace_id"] == "default"
    assert SECRET not in sec["password"]
    assert SecretBox(TEST_KEY).decrypt(sec["password"]) == SECRET

    for path in ("/api/runs", f"/api/runs/{run['id']}", "/api/overview"):
        assert SECRET not in client.get(path).text


def test_production_is_blocked_and_errors_do_not_echo_password(client, store):
    r = client.post("/api/runs", json={**VALID_RUN, "environment": "production"})
    assert r.status_code == 422
    assert "production is blocked" in r.text
    assert SECRET not in r.text
    assert store.runs.count_documents({}) == 0 and store.secrets.count_documents({}) == 0


def test_validation_rules(client):
    cases = [
        {"staging_confirmed": False},
        {"url": "ftp://example.com/x"},
        {"environment": "qa-prod"},
        {"password": None},                       # username without password
        {"limits": {"max_pages": 0}},
        {"unknown_field": 1},
    ]
    for override in cases:
        r = client.post("/api/runs", json={**VALID_RUN, **override})
        assert r.status_code == 422, override
        assert SECRET not in r.text


def test_public_only_run_without_credentials(client, new_run):
    run = new_run(username=None, password=None)
    assert run["has_password"] is False and run["username_masked"] is None


def test_missing_secret_key_refuses_credentials(make_client, store):
    c = make_client(secret="")
    r = c.post("/api/runs", json=VALID_RUN)
    assert r.status_code == 503 and "APP_SECRET_KEY" in r.text
    assert store.runs.count_documents({}) == 0


def test_get_run_404s(client):
    assert client.get("/api/runs/not-an-id").status_code == 404
    assert client.get("/api/runs/0123456789abcdef01234567").status_code == 404


def test_workspace_isolation_and_cli_runs(client, store, make_client, new_run):
    mine = new_run()
    cli_run = store.create_run("http://cli.example/", {"max_pages": 5})     # Phase 1 CLI: no workspace_id
    other = make_client(workspace="acme")
    ids = {r["id"] for r in other.get("/api/runs").json()}
    # CLI runs (no workspace_id) belong to the default / owner workspace only: another account never sees them
    assert mine["id"] not in ids and cli_run not in ids
    assert cli_run in {r["id"] for r in client.get("/api/runs").json()}
    assert other.get(f"/api/runs/{mine['id']}").status_code == 404
    cli = client.get(f"/api/runs/{cli_run}").json()
    assert cli["origin"] == "cli" and cli["counters"]["human_handoffs"] is None


def test_counters_and_pages_while_running(client, store, new_run):
    run = new_run()
    fake_crawl(store, run["id"], finished=False)
    store.update_run(run["id"], status="running", llm_calls=4, tokens=1234)

    got = client.get(f"/api/runs/{run['id']}").json()
    c = got["counters"]
    assert c["pages_done"] == 4 and c["queued"] == 1
    assert c["pages_by_status"] == {"generated": 3, "skipped": 1}
    assert c["cases"] == 7 and c["needs_review"] == 2
    assert c["by_source"] == {"dom_fact": 3, "convention": 2, "assumed": 2}
    assert (c["llm_calls"], c["tokens"]) == (4, 1234)

    pages = client.get(f"/api/runs/{run['id']}/pages").json()
    assert [(p["url"].split("8800")[1], p["status"]) for p in pages] == [
        ("/", "done"), ("/login.html", "done"), ("/app/settings.html", "done"),
        ("/app/orders.html", "skipped"), ("/app/reports.html", "now"), ("/app/users.html", "queued"),
    ]
    assert pages[1]["n_cases"] == 3 and pages[3]["reason"] == "redirected to login"

    store.update_run(run["id"], status="waiting_human",
                     human={"kind": "otp", "url": "http://127.0.0.1:8800/app/reports.html", "message": "Enter the code"})
    pages = client.get(f"/api/runs/{run['id']}/pages").json()
    assert pages[4]["status"] == "waiting"
    assert client.get(f"/api/runs/{run['id']}").json()["human"]["kind"] == "otp"


def test_list_runs_newest_first_and_status_filter(client, store, new_run):
    a = new_run()
    b = new_run(url="http://127.0.0.1:9000/")
    fake_crawl(store, a["id"])
    items = client.get("/api/runs").json()
    assert [i["id"] for i in items] == [b["id"], a["id"]]
    assert items[1]["cases"] == 7 and items[1]["status"] == "completed"
    assert [i["id"] for i in client.get("/api/runs?status=queued").json()] == [b["id"]]
    assert client.get("/api/runs?status=bogus").status_code == 422


def test_estimate_from_history(client, store, new_run):
    assert client.get("/api/runs/estimate?max_pages=30").json() == {
        "max_pages": 30, "seconds_per_page": None, "estimate_seconds": None, "based_on_runs": 0}
    run = new_run()
    fake_crawl(store, run["id"], duration_s=120)       # 4 pages in 120 s
    est = client.get("/api/runs/estimate?max_pages=30").json()
    assert est == {"max_pages": 30, "seconds_per_page": 30.0, "estimate_seconds": 900, "based_on_runs": 1}


def test_overview_and_health(client, store, new_run):
    assert client.get("/api/overview").json() == {"latest_run": None, "recent_runs": [], "latest_execution": None}
    run = new_run()
    fake_crawl(store, run["id"])
    ov = client.get("/api/overview").json()
    assert ov["latest_run"]["id"] == run["id"] and ov["latest_run"]["counters"]["cases"] == 7
    assert len(ov["recent_runs"]) == 1
    h = client.get("/api/health").json()
    assert h["secret_key_configured"] is True and set(h) == {"mongo", "llm_key_configured", "secret_key_configured", "worker_online"}
    assert h["worker_online"] is False
