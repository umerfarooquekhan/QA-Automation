"""Accounts (AUTH_REQUIRED=1): sign up with free credits, log in, every user sees only their own workspace,
credits are reserved when a job is queued and the unused part comes back when it ends."""
from __future__ import annotations

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient

from api.main import create_app
from api.services.credits import settle
from api.settings import ApiSettings
from api.tests.conftest import TEST_KEY, VALID_RUN

PW = "correct-horse-9"


def _settings(**kw) -> ApiSettings:
    base = dict(secret_key=TEST_KEY, workspace_id="default", cors_origins=["http://localhost:5173"],
                auth_required=True, free_credits=100)
    base.update(kw)
    return ApiSettings(**base)


@pytest.fixture
def app_clients(store):
    made = []

    def _make(**kw) -> TestClient:
        c = TestClient(create_app(store=store, settings=_settings(**kw)))
        c.__enter__()
        made.append(c)
        return c
    yield _make
    for c in made:
        c.__exit__(None, None, None)


def signup(c: TestClient, email: str, password: str = PW) -> dict:
    r = c.post("/api/auth/signup", json={"email": email, "password": password, "name": "Tester"})
    assert r.status_code == 201, r.text
    return r.json()


def test_everything_needs_login_but_health(app_clients):
    c = app_clients()
    for path in ("/api/runs", "/api/overview", "/api/executions"):
        assert c.get(path).status_code == 401
    assert c.post("/api/runs", json=VALID_RUN).status_code == 401
    assert c.get("/api/health").status_code == 200
    assert c.get("/api/auth/config").json() == {"auth_required": True, "free_credits": 100,
                                                 "email_verification": False}
    assert c.get("/api/auth/me").status_code == 401


def test_signup_gives_free_credits_and_a_session(app_clients):
    c = app_clients()
    me = signup(c, "Ann@Example.com")
    assert me["user"]["email"] == "ann@example.com" and me["credits"] == 100
    assert c.get("/api/auth/me").json()["credits"] == 100
    hist = c.get("/api/auth/credits").json()
    assert hist[0]["delta"] == 100 and "sign" in hist[0]["reason"].lower()
    # the password never comes back, the cookie is httpOnly
    assert PW not in str(me)
    r = TestClient(c.app).post("/api/auth/login", json={"email": "ann@example.com", "password": PW})
    assert "httponly" in r.headers["set-cookie"].lower()


def test_signup_rules(app_clients):
    c = app_clients()
    assert c.post("/api/auth/signup", json={"email": "nope", "password": PW}).status_code == 422
    assert c.post("/api/auth/signup", json={"email": "a@b.co", "password": "short"}).status_code == 422
    signup(c, "dup@x.io")
    assert c.post("/api/auth/signup", json={"email": "DUP@x.io", "password": PW}).status_code == 409


def test_login_logout_and_password_guessing(app_clients):
    c = app_clients()
    signup(c, "bob@x.io")
    c.post("/api/auth/logout")
    assert c.get("/api/runs").status_code == 401
    assert c.post("/api/auth/login", json={"email": "bob@x.io", "password": "wrong-pass"}).status_code == 401
    assert c.post("/api/auth/login", json={"email": "BOB@x.io", "password": PW}).status_code == 200
    assert c.get("/api/runs").status_code == 200
    other = TestClient(c.app)
    for _ in range(10):
        other.post("/api/auth/login", json={"email": "bob@x.io", "password": "wrong-pass"})
    assert other.post("/api/auth/login", json={"email": "bob@x.io", "password": PW}).status_code == 429


def test_users_never_see_each_others_data(app_clients, store):
    a, b = app_clients(), app_clients()
    signup(a, "a@x.io")
    signup(b, "b@x.io")
    run = a.post("/api/runs", json=VALID_RUN).json()
    assert [r["id"] for r in a.get("/api/runs").json()] == [run["id"]]
    assert b.get("/api/runs").json() == []
    assert b.get(f"/api/runs/{run['id']}").status_code == 404
    assert b.get(f"/api/runs/{run['id']}/cases").status_code == 404
    assert b.post(f"/api/runs/{run['id']}/stop").status_code == 404
    # data made before accounts existed (no workspace_id) is not shown to new accounts
    store.runs.insert_one({"start_url": "http://old/", "status": "completed", "origin": "cli"})
    assert len(b.get("/api/runs").json()) == 0


def test_owner_keeps_the_data_made_before_accounts(app_clients, store):
    store.runs.insert_one({"start_url": "http://old/", "host": "old", "status": "completed", "origin": "cli"})
    owner, other = app_clients(owner_email="me@mine.io"), app_clients(owner_email="me@mine.io")
    assert signup(owner, "Me@Mine.io")["user"]["workspace_id"] == "default"
    assert signup(other, "you@x.io")["user"]["workspace_id"] != "default"
    assert [r["host"] for r in owner.get("/api/runs").json()] == ["old"]
    assert other.get("/api/runs").json() == []


def test_credits_are_reserved_and_the_unused_part_comes_back(app_clients, store):
    c = app_clients()
    signup(c, "cr@x.io")
    run = c.post("/api/runs", json={**VALID_RUN, "limits": {**VALID_RUN["limits"], "max_pages": 30}}).json()
    assert c.get("/api/auth/me").json()["credits"] == 70
    # the run explored 3 pages (1 failed page is not charged) and finished
    for i, st in enumerate(["generated", "generated", "generated", "failed"]):
        store.pages.insert_one({"run_id": run["id"], "page_key": f"p{i}", "status": st})
    store.runs.update_one({"_id": ObjectId(run["id"])}, {"$set": {"status": "completed"}})
    assert c.get("/api/auth/me").json()["credits"] == 97          # reading the balance settles it
    assert settle(store.db, "run", run["id"]) is None              # only once
    assert c.get("/api/auth/me").json()["credits"] == 97


def test_not_enough_credits_is_refused_with_a_clear_message(app_clients):
    c = app_clients(free_credits=10)
    signup(c, "few@x.io")
    r = c.post("/api/runs", json={**VALID_RUN, "limits": {**VALID_RUN["limits"], "max_pages": 30}})
    assert r.status_code == 402 and "10" in r.json()["detail"]
    assert c.get("/api/auth/me").json()["credits"] == 10           # nothing taken
    assert c.post("/api/runs", json={**VALID_RUN, "limits": {**VALID_RUN["limits"], "max_pages": 10}}).status_code == 201
    r = c.post("/api/runs", json={**VALID_RUN, "limits": {**VALID_RUN["limits"], "max_pages": 1}})
    assert r.status_code == 402 and "no credits" in r.json()["detail"].lower()


def test_running_tests_costs_one_credit_per_test(app_clients, store):
    c = app_clients()
    signup(c, "ex@x.io")
    run = c.post("/api/runs", json={**VALID_RUN, "limits": {**VALID_RUN["limits"], "max_pages": 5}}).json()
    ws = c.get("/api/auth/me").json()["user"]["workspace_id"]
    for i in range(4):
        store.cases.insert_one({"run_id": run["id"], "id": f"TC_{i}", "title": f"t{i}", "steps": [], "checks": [],
                                "requires_login": False, "workspace_id": ws})
    ex = c.post(f"/api/runs/{run['id']}/executions", json={"scope": "plan"})
    assert ex.status_code == 201, ex.text
    assert c.get("/api/auth/me").json()["credits"] == 100 - 5 - 4
    eid = ex.json()["id"]
    store.db["execution_results"].insert_many([
        {"execution_id": eid, "case_uid": "u1", "status": "passed"},
        {"execution_id": eid, "case_uid": "u2", "status": "blocked"},       # could not run: not charged
    ])
    store.db["executions"].update_one({"_id": ObjectId(eid)}, {"$set": {"status": "completed"}})
    assert settle(store.db, "execution", eid) == 3
    assert c.get("/api/auth/me").json()["credits"] == 100 - 5 - 1


def test_accounts_off_works_as_before(client):
    assert client.get("/api/auth/me").json() == {"auth_required": False, "user": None, "credits": None,
                                                 "is_operator": True, "email_verified": True}
    assert client.post("/api/runs", json=VALID_RUN).status_code == 201
