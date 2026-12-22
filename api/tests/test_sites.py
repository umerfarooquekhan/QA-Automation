"""A workspace only tests a site it has confirmed as its own (api/services/sites.py).
- an unconfirmed site can not be explored; a public practice site can
- the code is found in the well-known file or in a <meta> tag of the real site (fetched over HTTP)
- the code of one workspace does not confirm the site for another workspace
"""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from api.services import sites
from api.tests.conftest import VALID_RUN
from api.tests.test_accounts import PW, _settings

PAGES: dict[str, tuple[int, str]] = {}


class _Site(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        code, body = PAGES.get(self.path, (404, "not found"))
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture
def site():
    PAGES.clear()
    PAGES["/"] = (200, "<html><head><title>Shop</title></head><body>Shop</body></html>")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture
def users(store):
    made = []

    def _user(email, **kw) -> TestClient:
        c = TestClient(create_app(store=store, settings=_settings(site_verification=True,
                                                                  demo_hosts=("saucedemo.com",), **kw)))
        c.__enter__()
        made.append(c)
        assert c.post("/api/auth/signup", json={"email": email, "password": PW, "name": "T"}).status_code == 201
        return c
    yield _user
    for c in made:
        c.__exit__(None, None, None)


def _run(c, url):
    return c.post("/api/runs", json={**VALID_RUN, "url": url})


def test_host_and_code():
    assert sites.site_host("https://WWW.Shop.Example.com:8443/a?b") == "shop.example.com"
    a = sites.site_code("k", "ws1", "shop.example.com")
    assert a.startswith("proofrun-") and len(a) == 41
    assert a == sites.site_code("k", "ws1", "shop.example.com")
    assert len({a, sites.site_code("k", "ws2", "shop.example.com"), sites.site_code("k", "ws1", "other.example.com"),
                sites.site_code("k2", "ws1", "shop.example.com")}) == 4


def test_meta_tag_parsing():
    code = "proofrun-abc"
    for html in (f'<meta name="proofrun-verify" content="{code}">', f"<META content='{code}' NAME='proofrun-verify' />",
                 f"<meta name=proofrun-verify content={code}>"):
        assert sites._meta_codes(html) == [code], html
    assert sites._meta_codes(f'<meta name="description" content="{code}">') == []
    assert sites._meta_codes(f"<p>{code}</p><!-- proofrun-verify -->") == []       # the code in the text is not enough


def test_unconfirmed_site_can_not_be_explored(users, site, store):
    c = users("ann@example.com")
    st = c.get("/api/sites/check", params={"url": site + "/"}).json()
    assert st["required"] and not st["verified"] and st["code"].startswith("proofrun-")
    assert st["file_url"] == site + "/.well-known/proofrun-verify.txt" and st["code"] in st["meta_tag"]
    r = _run(c, site + "/")
    assert r.status_code == 403 and "your site" in r.json()["detail"]
    assert store.runs.count_documents({}) == 0 and c.get("/api/auth/me").json()["credits"] == 100   # nothing reserved
    v = c.post("/api/sites/verify", json={"url": site + "/"})
    assert v.status_code == 422 and "could not find the code" in v.json()["detail"]


@pytest.mark.parametrize("method", ["file", "meta"])
def test_confirm_with_the_code_on_the_site(users, site, store, method):
    c = users("ann@example.com")
    code = c.get("/api/sites/check", params={"url": site + "/login"}).json()["code"]
    if method == "file":
        PAGES["/.well-known/proofrun-verify.txt"] = (200, code + "\n")
    else:
        PAGES["/"] = (200, f'<html><head><meta name="proofrun-verify" content="{code}"></head><body>Shop</body></html>')
    v = c.post("/api/sites/verify", json={"url": site + "/login"})
    assert v.status_code == 200 and v.json()["verified"] is True and v.json()["code"] is None
    assert store.db["verified_sites"].find_one({"host": "127.0.0.1"})["method"] == method
    assert _run(c, site + "/").status_code == 201
    PAGES.pop("/.well-known/proofrun-verify.txt", None)                      # confirmed once: stays confirmed
    assert c.get("/api/sites/check", params={"url": site + "/other"}).json()["verified"] is True


def test_a_wrong_code_or_another_workspace_does_not_count(users, site):
    ann, bob = users("ann@example.com"), users("bob@example.com")
    ann_code = ann.get("/api/sites/check", params={"url": site + "/"}).json()["code"]
    bob_code = bob.get("/api/sites/check", params={"url": site + "/"}).json()["code"]
    assert ann_code != bob_code
    PAGES["/.well-known/proofrun-verify.txt"] = (200, "proofrun-" + "0" * 32)
    assert ann.post("/api/sites/verify", json={"url": site + "/"}).status_code == 422
    PAGES["/.well-known/proofrun-verify.txt"] = (200, ann_code)                  # Ann owns it ...
    assert ann.post("/api/sites/verify", json={"url": site + "/"}).status_code == 200
    assert bob.post("/api/sites/verify", json={"url": site + "/"}).status_code == 422     # ... Bob does not
    assert _run(bob, site + "/").status_code == 403
    PAGES["/.well-known/proofrun-verify.txt"] = (404, "gone")
    PAGES["/"] = (200, f"<html><body>the code {bob_code} only in the page text</body></html>")
    assert bob.post("/api/sites/verify", json={"url": site + "/"}).status_code == 422


def test_practice_sites_need_no_confirmation(users, store):
    c = users("ann@example.com")
    for url in ("https://www.saucedemo.com/", "https://saucedemo.com/inventory.html"):
        st = c.get("/api/sites/check", params={"url": url}).json()
        assert st == {"host": "saucedemo.com", "required": True, "demo": True, "verified": True,
                      "code": None, "file_url": None, "meta_tag": None}
    assert _run(c, "https://www.saucedemo.com/").status_code == 201
    assert _run(c, "https://saucedemo.com.evil.example/").status_code == 403       # a look-alike name is not it


def test_off_when_not_configured(client):
    """A single local workspace (accounts off) tests its own sites: nothing to confirm."""
    st = client.get("/api/sites/check", params={"url": "http://127.0.0.1:8800/"}).json()
    assert st["required"] is False and st["verified"] is True
    assert client.post("/api/runs", json=VALID_RUN).status_code == 201
    assert client.get("/api/sites/check", params={"url": "not a url"}).status_code == 422
