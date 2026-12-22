"""Test setup. Uses a separate database (qa_platform_test) on your local MongoDB, like scripts/test_crawler.py.

Without a MongoDB server (e.g. CI), run with  TEST_MONGO=mongomock  to use an in-memory fake instead.
"""
from __future__ import annotations

import os

from cryptography.fernet import Fernet

os.environ["MONGODB_DB"] = os.environ.get("TEST_MONGODB_DB", "qa_platform_test")
TEST_KEY = Fernet.generate_key().decode()
os.environ["APP_SECRET_KEY"] = TEST_KEY          # the worker reads it from the environment
os.environ.setdefault("ALLOW_PRIVATE_TARGETS", "1")        # the tests explore local sites (127.0.0.1); test_netguard turns it off

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import storage.store as store_mod  # noqa: E402
from api.main import create_app  # noqa: E402
from api.services.run_store import ApiStore  # noqa: E402
from api.settings import ApiSettings  # noqa: E402

if os.environ.get("TEST_MONGO") == "mongomock":
    import mongomock

    _shared = mongomock.MongoClient()            # one in-memory server, like one real MongoDB
    store_mod.MongoClient = lambda *a, **k: _shared


def _settings(secret: str = TEST_KEY, workspace: str = "default") -> ApiSettings:
    return ApiSettings(secret_key=secret, workspace_id=workspace, cors_origins=["http://localhost:5173"])


@pytest.fixture
def store():
    s = ApiStore(workspace_id="default")
    if os.environ.get("TEST_MONGO") != "mongomock":
        try:
            s.ping()
        except Exception as exc:  # pragma: no cover
            pytest.skip(f"MongoDB not reachable ({type(exc).__name__}); start it or set TEST_MONGO=mongomock")
    assert s.db.name.endswith("_test"), "refusing to run tests against a non-test database"
    s._client.drop_database(s.db.name)
    s.ensure_indexes()
    yield s
    s._client.drop_database(s.db.name)


@pytest.fixture
def client(store):
    with TestClient(create_app(store=store, settings=_settings())) as c:
        yield c


@pytest.fixture
def make_client(store):
    """Client with custom settings (e.g. no secret key, other workspace)."""
    clients = []

    def _make(**kw) -> TestClient:
        ws = kw.get("workspace", "default")
        st = store if ws == "default" else ApiStore(workspace_id=ws)   # same database, other workspace
        c = TestClient(create_app(store=st, settings=_settings(**kw)))
        c.__enter__()
        clients.append(c)
        return c

    yield _make
    for c in clients:
        c.__exit__(None, None, None)


VALID_RUN = {
    "url": "http://127.0.0.1:8800/",
    "environment": "staging",
    "staging_confirmed": True,
    "username": "demo",
    "password": "demo123-secret",
    "business_context": "Back-office app.",
    "never_touch": ["Archive", "archive", "  Export   all "],
    "limits": {"max_pages": 30, "max_depth": 3, "max_public": 8},
    "options": {"use_vision": True, "explore_public_pages": True, "click_discovery": True},
}


@pytest.fixture
def new_run(client):
    def _create(**overrides) -> dict:
        r = client.post("/api/runs", json={**VALID_RUN, **overrides})
        assert r.status_code == 201, r.text
        return r.json()

    return _create
