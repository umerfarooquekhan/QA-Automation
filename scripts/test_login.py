"""Step 5 check: login + human handoff.

    python scripts/test_login.py                       # automatic tests on a local fake site (headless, human simulated)
    python scripts/test_login.py --manual otp          # YOU act as the human in a real browser window: otp | cloudflare | captcha
    python scripts/test_login.py --url https://www.saucedemo.com/ --username standard_user --password secret_sauce --headed
"""
import argparse
import getpass
import http.server
import sys
import tempfile
import threading
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.blockers import detect_blocker  # noqa: E402
from core.browser import BrowserSession  # noqa: E402
from core.human_gate import HumanHandoffError, PollingHumanGate  # noqa: E402
from core.login import Credentials, login  # noqa: E402

DEMO = Credentials("demo", "demo123")

# ---------------------------------------------------------------- fake site
def _login_page(next_url: str, extra: str = "") -> str:
    return f"""<!doctype html><html><head><title>Sign in</title></head><body>
<h1>Sign in</h1>
<form id="f"><input name="username" placeholder="Username">
<input type="password" name="password" placeholder="Password">{extra}
<button type="submit">Log in</button></form>
<div class="error-message" id="err" style="display:none">Invalid credentials</div>
<script>
document.getElementById('f').addEventListener('submit', function(e) {{
  e.preventDefault();
  var cap = document.querySelector('textarea[name="g-recaptcha-response"]');
  if (cap && !cap.value) {{ var m = document.getElementById('err'); m.textContent='Please complete the captcha'; m.style.display='block'; return; }}
  if (this.username.value==='demo' && this.password.value==='demo123') location.href='{next_url}';
  else {{ var m2 = document.getElementById('err'); m2.textContent='Invalid credentials'; m2.style.display='block'; }}
}});
</script></body></html>"""


PAGES = {
    "login_plain.html": _login_page("dashboard.html"),
    "login_otp.html": _login_page("otp.html"),
    "login_cf.html": _login_page("cf.html"),
    "login_captcha.html": _login_page(
        "dashboard.html",
        '<div class="g-recaptcha"><iframe src="https://www.google.com/recaptcha/api2/anchor?k=x" '
        'style="width:300px;height:80px"></iframe>'
        '<label><input type="checkbox" id="robot" onchange="document.querySelector(\'textarea\').value=this.checked?\'tok\':\'\'"> I am not a robot</label>'
        '<textarea name="g-recaptcha-response" style="display:none"></textarea></div>',
    ),
    "login_twostep.html": """<!doctype html><html><head><title>Sign in</title></head><body><h1>Sign in</h1>
<div id="box"><label>Email <input name="email" type="email" id="em"></label><button id="go">Continue</button></div>
<div class="error-message" id="err" style="display:none">Invalid credentials</div>
<script>
document.getElementById('go').onclick = function() {
  document.getElementById('box').innerHTML = '<label>Password <input type="password" id="pw"></label><button id="si">Sign in</button>';
  document.getElementById('si').onclick = function() {
    if (document.getElementById('pw').value === 'demo123') location.href = 'dashboard.html';
    else document.getElementById('err').style.display = 'block';
  };
};
</script></body></html>""",
    "otp.html": """<!doctype html><html><head><title>Verify</title></head><body><h1>Two-factor authentication</h1>
<p>Enter the code we sent you</p>
<input autocomplete="one-time-code" name="otp_code" placeholder="6-digit code"><button id="verify">Verify</button>
<div class="error-message" id="e" style="display:none">Wrong code</div>
<script>document.getElementById('verify').onclick = function() {
  if (document.querySelector('input').value === '123456') location.href = 'dashboard.html';
  else document.getElementById('e').style.display = 'block'; };</script></body></html>""",
    "cf.html": """<!doctype html><html><head><title>Just a moment...</title></head><body>
<p>Checking your browser before accessing the site.</p>
<form id="challenge-form"><button type="button" id="human" onclick="location.href='dashboard.html'">I am human</button></form>
</body></html>""",
    "dashboard.html": """<!doctype html><html><head><title>Dashboard</title></head><body><h1>Dashboard</h1>
<a href="/logout">Logout</a><script>document.cookie = 'auth=1; path=/';</script></body></html>""",
}


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):  # keep the console clean
        pass


def start_site():
    root = Path(tempfile.mkdtemp(prefix="fake_site_"))
    for name, html in PAGES.items():
        (root / name).write_text(html, encoding="utf-8")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(root)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


# ------------------------------------------------------- simulated human
def simulated_human(blocker, page):
    if blocker.kind == "otp":
        page.fill("input[autocomplete=one-time-code]", "123456")
        page.click("#verify")
    elif blocker.kind == "cloudflare":
        page.click("#human")
    elif blocker.kind == "captcha":
        page.check("#robot")


def quiet_gate(**kw):
    return PollingHumanGate(poll_s=0.4, timeout_s=kw.pop("timeout_s", 20), notify=lambda m: None,
                            on_wait=kw.pop("on_wait", simulated_human), requires_visible_browser=False, **kw)


# ------------------------------------------------------------------ tests
def run_auto() -> None:
    srv, base = start_site()
    failures = []

    def check(name, cond, extra=""):
        print(f"  {'OK  ' if cond else 'FAIL'} {name} {extra}")
        if not cond:
            failures.append(name)

    try:
        with BrowserSession(headless=True) as bs:
            p = bs.page
            print("Blocker detection (no false positives):")
            for page_name in ("login_plain.html", "dashboard.html", "login_twostep.html"):
                bs.goto(f"{base}/{page_name}")
                check(f"no blocker on {page_name}", detect_blocker(p) is None)

        print("\nLogin flows:")
        cases = [
            ("plain login", "login_plain.html", DEMO, quiet_gate(), True, []),
            ("two-step login (email, then password)", "login_twostep.html", DEMO, quiet_gate(), True, []),
            ("login + OTP step", "login_otp.html", DEMO, quiet_gate(), True, ["otp"]),
            ("login + Cloudflare-style page", "login_cf.html", DEMO, quiet_gate(), True, ["cloudflare"]),
            ("login + captcha on the form", "login_captcha.html", DEMO, quiet_gate(), True, ["captcha"]),
            ("wrong password is reported", "login_plain.html", Credentials("demo", "nope"), quiet_gate(), False, []),
        ]
        for name, page_name, creds, gate, want_ok, want_handoffs in cases:
            with BrowserSession(headless=True) as bs:
                res = login(bs, f"{base}/{page_name}", creds, gate, save_session=False)
            check(name, res.success == want_ok and res.handoffs == want_handoffs,
                  f"-> success={res.success} handoffs={res.handoffs} reason={res.reason!r}")

        with BrowserSession(headless=True) as bs:
            res = login(bs, f"{base}/login_plain.html", DEMO, quiet_gate())
            check("session file saved with auth cookie",
                  bool(res.session_file) and "auth" in Path(res.session_file).read_text(), f"-> {res.session_file}")

        print("\nHuman never acts:")
        with BrowserSession(headless=True) as bs:
            res = login(bs, f"{base}/login_otp.html", DEMO, quiet_gate(timeout_s=2, on_wait=lambda b, pg: None))
        check("times out cleanly", (not res.success) and "not completed" in res.reason, f"-> {res.reason!r}")

        with BrowserSession(headless=True) as bs:
            try:
                login(bs, f"{base}/login_otp.html", DEMO, PollingHumanGate(notify=lambda m: None))
                check("headless browser refuses human handoff", False)
            except HumanHandoffError as exc:
                check("headless browser refuses human handoff", True, f"-> {exc}")
    finally:
        srv.shutdown()

    print("\nALL OK" if not failures else f"\nFAILED: {failures}")
    sys.exit(1 if failures else 0)


def run_manual(kind: str) -> None:
    srv, base = start_site()
    page_name = {"otp": "login_otp.html", "cloudflare": "login_cf.html", "captcha": "login_captcha.html"}[kind]
    hint = {"otp": "type 123456 in the code box and click Verify",
            "cloudflare": "click the 'I am human' button",
            "captcha": "tick the 'I am not a robot' box"}[kind]
    print(f"Demo login: demo / demo123.  When the agent asks for you, {hint}.")
    try:
        with BrowserSession(headless=False) as bs:
            res = login(bs, f"{base}/{page_name}", DEMO, PollingHumanGate(timeout_s=180))
        print(res)
    finally:
        srv.shutdown()


def run_real(args) -> None:
    password = args.password or getpass.getpass("Password: ")
    with BrowserSession(headless=not args.headed) as bs:
        res = login(bs, args.url, Credentials(args.username, password), PollingHumanGate())
    print(res)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--manual", choices=["otp", "cloudflare", "captcha"])
    ap.add_argument("--url")
    ap.add_argument("--username")
    ap.add_argument("--password")
    ap.add_argument("--headed", action="store_true")
    a = ap.parse_args()
    if a.manual:
        run_manual(a.manual)
    elif a.url:
        if not a.username:
            ap.error("--url needs --username")
        run_real(a)
    else:
        run_auto()