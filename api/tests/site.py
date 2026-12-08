"""A tiny local website for worker tests (no internet). User 'demo' logs in directly; user 'otp'
gets a one-time-code page first (code 123456)."""
from __future__ import annotations

import http.server
import tempfile
import threading
from functools import partial
from pathlib import Path

PROTECT = "<script>if(!document.cookie.includes('auth=1'))location.replace('/login.html')</script>"
NAV = ('<nav><a href="/app/dashboard.html">Dashboard</a><a href="/app/users.html">Users</a>'
       '<a href="/app/settings.html">Settings</a><a href="/logout">Logout</a></nav>')


def app_page(title: str, body: str = "") -> str:
    return (f"<!doctype html><html><head><title>{title}</title>{PROTECT}</head>"
            f"<body>{NAV}<main><h1>{title}</h1>{body}</main></body></html>")


SITE = {
    "index.html": '<!doctype html><html><head><title>Welcome</title></head><body><nav><a href="/login.html">Log in</a>'
                  '<a href="/about.html">About</a></nav><h1>Welcome</h1></body></html>',
    "about.html": '<!doctype html><html><head><title>About</title></head><body><h1>About us</h1>'
                  '<a href="/index.html">Home</a></body></html>',
    "login.html": """<!doctype html><html><head><title>Sign in</title></head><body><h1>Sign in</h1>
<form id="f"><input name="email" placeholder="Email address"><input type="password" name="password" placeholder="Password">
<button type="submit">Sign in</button></form><div id="err" style="display:none">Invalid credentials</div>
<script>document.getElementById('f').addEventListener('submit', function(e) { e.preventDefault();
 if (this.password.value === 'demo123' && this.email.value === 'demo') { document.cookie='auth=1; path=/'; location.href='/app/dashboard.html'; }
 else if (this.password.value === 'demo123' && this.email.value === 'otp') { location.href='/otp.html'; }
 else document.getElementById('err').style.display='block'; });</script></body></html>""",
    "otp.html": """<!doctype html><html><head><title>Verify</title></head><body><h1>Enter your code</h1>
<form id="o"><label for="code">One-time code</label><input id="code" name="code" autocomplete="one-time-code">
<button type="submit">Verify</button></form>
<script>document.getElementById('o').addEventListener('submit', function(e) { e.preventDefault();
 if (this.code.value === '123456') { document.cookie='auth=1; path=/'; location.href='/app/dashboard.html'; } });</script>
</body></html>""",
    "app/dashboard.html": app_page("Dashboard", "<p>Welcome back</p>"),
    "app/users.html": app_page("Users", '<form><input name="q" placeholder="Search users"><button>Search</button></form>'),
    "app/settings.html": app_page("Settings", '<form><label><input type="checkbox"> Email alerts</label><button>Save settings</button></form>'),
}


def start_site():
    root = Path(tempfile.mkdtemp(prefix="api_site_"))
    for name, html in SITE.items():
        f = root / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(html, encoding="utf-8")

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(root)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"
