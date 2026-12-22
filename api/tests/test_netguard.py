"""The agent's browser must not be usable to look inside our own network (core/netguard.py).

- the API refuses a run on localhost / an internal address / the cloud metadata address
- the browser itself refuses such requests: a "public" page that redirects to, embeds or fetches an internal
  address never gets its content (checked in a real Chromium)
- "same site" is decided on the parsed address, not on a text prefix
"""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from api.tests.conftest import VALID_RUN
from core import netguard

SECRET = "INTERNAL-SECRET-42"


@pytest.fixture
def guard_on(monkeypatch):
    monkeypatch.setenv("ALLOW_PRIVATE_TARGETS", "0")
    monkeypatch.setattr(netguard, "_active", True)
    monkeypatch.setattr(netguard, "_cache", {})


def test_which_addresses_are_public():
    for ip in ("127.0.0.1", "10.0.0.5", "172.16.3.4", "192.168.1.10", "169.254.169.254", "100.64.0.1", "0.0.0.0",
               "::1", "fe80::1", "fd00::1", "::ffff:127.0.0.1", "::ffff:10.0.0.1", "224.0.0.1", "not-an-ip"):
        assert not netguard._is_public(ip), ip
    for ip in ("8.8.8.8", "93.184.216.34", "2606:4700:4700::1111"):
        assert netguard._is_public(ip), ip


def test_url_problem(guard_on, monkeypatch):
    names = {"shop.example": ["93.184.216.34"], "intranet.example": ["10.1.2.3"],
             "mixed.example": ["93.184.216.34", "127.0.0.1"]}

    def resolve(host):
        if host in names:
            return names[host]
        import ipaddress
        try:
            ipaddress.ip_address(host)
            return [host]
        except ValueError:
            raise OSError("unknown host") from None

    monkeypatch.setattr(netguard, "_resolve", resolve)
    assert netguard.url_problem("https://shop.example/login") is None
    for url in ("http://127.0.0.1:8000/docs", "http://localhost.:27017/", "http://169.254.169.254/latest/meta-data/",
                "http://[::1]/", "http://intranet.example/admin", "http://mixed.example/", "http://10.0.0.1/"):
        monkeypatch.setitem(names, "localhost", ["127.0.0.1"])
        assert netguard.url_problem(url) == netguard.PRIVATE_MESSAGE, url
    assert "could not be found" in netguard.url_problem("https://no-such-host.example/")
    assert "http" in netguard.url_problem("file:///etc/passwd")


def test_guard_is_off_when_allowed(monkeypatch):
    monkeypatch.setattr(netguard, "_active", True)
    monkeypatch.setenv("ALLOW_PRIVATE_TARGETS", "1")
    assert netguard.url_problem("http://127.0.0.1/") is None
    monkeypatch.delenv("ALLOW_PRIVATE_TARGETS")
    monkeypatch.setenv("AUTH_REQUIRED", "0")            # one local workspace: private targets are the normal case
    assert netguard.url_problem("http://127.0.0.1/") is None
    monkeypatch.setenv("AUTH_REQUIRED", "1")            # accounts on: refused unless allowed explicitly
    assert netguard.url_problem("http://127.0.0.1/") == netguard.PRIVATE_MESSAGE
    monkeypatch.setattr(netguard, "_active", False)     # a command line script (never activated): not affected
    assert netguard.url_problem("http://127.0.0.1/") is None


def test_same_site_is_not_a_prefix_check():
    base = "https://app.test"
    assert netguard.same_site("https://app.test/cart?x=1", base)
    assert netguard.same_site("https://APP.test:443/", base)
    for url in ("https://app.test.evil.com/", "https://app.test@evil.com/", "http://app.test/", "https://app.test:8443/",
                "https://evil.com/?https://app.test", "javascript:alert(1)", ""):
        assert not netguard.same_site(url, base), url


def test_api_refuses_a_run_on_an_internal_address(client, guard_on):
    for url in ("http://127.0.0.1:8000/docs", "http://169.254.169.254/latest/meta-data/", "http://192.168.0.1/"):
        r = client.post("/api/runs", json={**VALID_RUN, "url": url})
        assert r.status_code == 422, url
        err = r.json()["detail"][0]
        assert err["loc"] == ["body", "url"] and "private network" in err["msg"]
    assert client.get("/api/runs").json() == []           # nothing was queued


def test_api_accepts_local_sites_when_allowed(client):
    assert client.post("/api/runs", json=VALID_RUN).status_code == 201     # ALLOW_PRIVATE_TARGETS=1 in the tests


# ---------------------------------------------------------------- in a real browser
class _Site(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        host = (self.headers.get("Host") or "").split(":")[0]
        port = self.server.server_address[1]
        internal = f"http://127.0.0.2:{port}/secret"
        if host == "127.0.0.2":                                     # the "internal" service
            return self._send(200, f"<h1>{SECRET}</h1>")
        if self.path == "/go":                                      # a public page that redirects inside
            self.send_response(302)
            self.send_header("Location", internal)
            self.end_headers()
            return None
        if self.path == "/embed":                                   # a public page that embeds / fetches inside
            return self._send(200, f"""<h1>Public page</h1><iframe id="f" src="{internal}"></iframe><p id="out">waiting</p>
              <script>fetch("{internal}", {{mode: "no-cors"}}).then(() => out.textContent = "fetched", () => out.textContent = "fetch failed")</script>""")
        return self._send(200, "<h1>Public page</h1><p>Hello from the public site, nothing secret here.</p>")

    def _send(self, code, body):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture
def two_hosts(monkeypatch, guard_on):
    """One server reached under two loopback addresses: 127.0.0.1 plays the public site, 127.0.0.2 the
    internal service that must stay out of reach."""
    try:
        srv = ThreadingHTTPServer(("0.0.0.0", 0), _Site)
    except OSError as exc:
        pytest.skip(f"cannot start the test server: {exc}")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(netguard, "_is_public", lambda ip: ip == "127.0.0.1")
    yield f"http://127.0.0.1:{srv.server_address[1]}", f"http://127.0.0.2:{srv.server_address[1]}"
    srv.shutdown()


def _sessions():
    from core.browser import BrowserSession
    from executor.session import ExecSession
    return [BrowserSession, ExecSession]


def _shown(bs) -> str:
    """Everything the page shows now, in every frame (waits for a navigation that is still going on)."""
    for _ in range(20):
        try:
            bs.page.wait_for_load_state("load", timeout=3000)
            return "\n".join(f.content() for f in bs.page.frames)
        except Exception:
            bs.page.wait_for_timeout(250)
    raise AssertionError("the page never became readable")


@pytest.mark.parametrize("kind", [0, 1], ids=["explorer-browser", "executor-browser"])
def test_browser_never_shows_an_internal_address(two_hosts, kind):
    public, internal = two_hosts
    Session = _sessions()[kind]
    try:
        bs = Session(headless=True).start()
    except Exception as exc:
        pytest.skip(f"Playwright Chromium not available: {type(exc).__name__}")
    try:
        bs.goto(public + "/")                                       # the public site still works
        assert "Hello from the public site" in bs.page.inner_text("body")

        with pytest.raises(Exception):                              # typed directly: refused
            bs.page.goto(internal + "/secret", timeout=8000)
        assert SECRET not in _shown(bs)

        try:                                                        # a redirect from the public site: refused
            bs.page.goto(public + "/go", timeout=8000)
        except Exception:
            pass
        assert SECRET not in _shown(bs)

        bs.goto(public + "/embed")                                  # embedded in an iframe and fetched by script
        bs.page.wait_for_function("document.getElementById('out').textContent !== 'waiting'", timeout=8000)
        assert bs.page.inner_text("#out") == "fetch failed"
        assert "Public page" in _shown(bs) and SECRET not in _shown(bs)
    finally:
        bs.close()


def test_guard_off_reaches_local_sites(two_hosts, monkeypatch):
    """The same browser without the guard (a self-hosted install testing its own network) opens everything."""
    monkeypatch.setenv("ALLOW_PRIVATE_TARGETS", "1")
    _, internal = two_hosts
    from core.browser import BrowserSession
    try:
        bs = BrowserSession(headless=True).start()
    except Exception as exc:
        pytest.skip(f"Playwright Chromium not available: {type(exc).__name__}")
    try:
        bs.goto(internal + "/secret")
        assert SECRET in bs.page.content()
    finally:
        bs.close()
