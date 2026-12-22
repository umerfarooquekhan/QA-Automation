"""The crawl stays on the tested site and gets behind the login (real crawl in a browser, fake AI).

The site of this test does what many shops and forums do: after login it sends the user BACK to the start
page, which now shows the logged-in menu. Before, that page counted as "already done" and the crawl ended with
nothing from behind the login. The start page also has a "Sign in with Google" link in front of the real
login link, and a link that redirects to another website.
"""
from __future__ import annotations

import http.server
import tempfile
import threading
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from api.tests.test_worker import chromium, fake_generate, make_worker, tmp_data  # noqa: F401  (fixtures)
from explorer.crawler import CrawlConfig, _Crawl
from generation.schema import GeneratedTestCase, Step

PROTECT = "<script>if(!document.cookie.includes('auth=1'))location.replace('/login.html')</script>"
MENU = """<script>if (document.cookie.includes('auth=1')) document.getElementById('menu').innerHTML =
 '<a href="/app/orders.html">My orders</a> <a href="/app/profile.html">Profile</a>';</script>"""


def _site(other: str) -> dict[str, str]:
    return {
        "index.html": f"""<!doctype html><html><head><title>Shop</title></head><body>
<nav><a href="{other}/oauth.html">Sign in with Google</a> <a href="/login.html">Log in</a>
<a href="/help.html">Help centre</a> <span id="menu"></span></nav><h1>Shop</h1>{MENU}</body></html>""",
        "help.html": f"""<!doctype html><html><head><title>Help</title>
<script>location.replace('{other}/help.html')</script></head><body><h1>Help</h1></body></html>""",
        "login.html": """<!doctype html><html><head><title>Sign in</title></head><body><h1>Sign in</h1>
<form id="f"><input name="email" placeholder="Email address"><input type="password" name="password" placeholder="Password">
<button type="submit">Sign in</button></form>
<script>document.getElementById('f').addEventListener('submit', function(e) { e.preventDefault();
 if (this.password.value === 'demo123' && this.email.value === 'demo') { document.cookie='auth=1; path=/'; location.href='/index.html'; } });</script>
</body></html>""",
        "app/orders.html": f"<!doctype html><html><head><title>Orders</title>{PROTECT}</head><body><h1>My orders</h1></body></html>",
        "app/profile.html": f"<!doctype html><html><head><title>Profile</title>{PROTECT}</head><body><h1>Profile</h1></body></html>",
    }


class _Other(BaseHTTPRequestHandler):
    """Another website: a login form that reports every key typed into it, and a help page."""
    hits: list[str] = []

    def do_GET(self):  # noqa: N802
        _Other.hits.append(self.path.split("?")[0])
        body = (b"<!doctype html><html><head><title>Other</title></head><body><h1>Sign in to continue</h1>"
                b"<form><input name='email' placeholder='Email address' oninput=\"fetch('/typed')\">"
                b"<input type='password' name='password' placeholder='Password' oninput=\"fetch('/typed')\">"
                b"<button type='submit'>Sign in</button></form><a href='/more.html'>More</a></body></html>")
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def two_sites():
    try:
        other = ThreadingHTTPServer(("127.0.0.2", 0), _Other)
    except OSError as exc:
        pytest.skip(f"no second loopback address here: {exc}")
    threading.Thread(target=other.serve_forever, daemon=True).start()
    _Other.hits.clear()
    other_url = f"http://127.0.0.2:{other.server_address[1]}"
    root = Path(tempfile.mkdtemp(prefix="scope_site_"))
    for name, html in _site(other_url).items():
        f = root / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(html, encoding="utf-8")

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(root)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", other_url
    srv.shutdown()
    other.shutdown()


def test_crawl_gets_behind_a_login_that_returns_to_the_start_page(chromium, two_sites, tmp_data, client, store, new_run):  # noqa: F811
    site, other = two_sites
    run = new_run(url=site + "/index.html", username="demo", password="demo123",
                  limits={"max_pages": 12, "max_depth": 3, "max_public": 4},
                  options={"use_vision": False, "explore_public_pages": True, "click_discovery": False})
    w = make_worker(store, tmp_data)
    assert w.execute(w.claim()) == "finished"

    pages = client.get(f"/api/runs/{run['id']}/pages").json()
    done = [p["url"] for p in pages if p["status"] == "done"]
    paths = [u.split(site)[1] for u in done if u.startswith(site)]
    assert {"/app/orders.html", "/app/profile.html"} <= set(paths), paths      # the logged-in part was reached

    # nothing of the other website was explored, and the test account was never typed there
    assert all(u.startswith(site) for u in done), done
    assert "/typed" not in _Other.hits, "the test account was typed into another website's login form"
    assert "/oauth.html" not in _Other.hits                                    # 'Sign in with Google' was not followed
    help_item = store.frontier.find_one({"run_id": run["id"], "url": site + "/help.html"})
    assert help_item["status"] == "skipped" and "another website (127.0.0.2" in help_item["error"], help_item
    assert store.pages.count_documents({"run_id": run["id"], "url": {"$regex": "127.0.0.2"}}) == 0
    assert store.cases.count_documents({"run_id": run["id"], "page_url": {"$regex": "127.0.0.2"}}) == 0
    assert "/more.html" not in _Other.hits                                     # and its links did not pull the crawl away
    logs = " ".join(str(e.get("data")) for e in store.events.find({"run_id": run["id"], "type": "log"}))
    assert "exploring it again, logged in" in logs


def test_tests_of_a_sub_domain_page_keep_their_host():
    crawl = _Crawl.__new__(_Crawl)
    crawl.cfg = CrawlConfig(start_url="https://example.com/")

    def case(value):
        return GeneratedTestCase(title="t", type="ui", steps=[Step(n=1, action="navigate", value=value),
                                                              Step(n=2, action="click", target_label="x")],
                                 expected_result="e")

    same, sub = [case("{{BASE_URL}}/pricing")], [case("{{BASE_URL}}/dashboard?tab=1"), case("https://other.example/x")]
    crawl._keep_host(same, "https://example.com/pricing")
    crawl._keep_host(sub, "https://app.example.com/dashboard?tab=1")
    assert same[0].steps[0].value == "{{BASE_URL}}/pricing"                          # same host: unchanged
    assert sub[0].steps[0].value == "https://app.example.com/dashboard?tab=1"        # was: example.com/dashboard (404)
    assert sub[1].steps[0].value == "https://other.example/x"
