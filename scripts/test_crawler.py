"""Step 6 check: python scripts/test_crawler.py   (needs MongoDB running; no DeepSeek calls, no internet)

Crawls a local fake multi-page site with a FAKE test-case generator, and checks the crawler's rules:
  login first, BFS + depth/page limits, same-page-type de-duplication, never following logout/delete/
  external/pdf/mailto links, resume, failure isolation, session loss, public crawl, user stop.
"""
import http.server
import sys
import tempfile
import threading
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.llm_client import LLMError  # noqa: E402
from core.login import Credentials  # noqa: E402
from explorer.crawler import CrawlConfig, crawl  # noqa: E402
from explorer.fingerprint import fingerprint_snapshot  # noqa: E402
from generation.schema import Check, GeneratedTestCase, Step  # noqa: E402
from generation.test_case_generator import GenerationResult  # noqa: E402

DEMO = Credentials("demo", "demo123")
HITS: list[str] = []

# ------------------------------------------------------------------ fake site
PROTECT = "<script>if(!document.cookie.includes('auth=1'))location.replace('/login.html')</script>"
NAV = ('<nav><a href="/app/users.html">Users</a><a href="/app/settings.html">Settings</a>'
       '<a href="/app/reports.html">Reports</a><a href="/logout">Logout</a></nav>')
NAV2 = ('<nav><a href="/app/expire.html">Expire</a><a href="/app/users.html">Users</a>'
        '<a href="/app/settings.html">Settings</a><a href="/app/reports.html">Reports</a></nav>')


def app_page(title: str, body: str = "", nav: str = NAV, extra_head: str = "") -> str:
    return (f"<!doctype html><html><head><title>{title}</title>{PROTECT}{extra_head}</head>"
            f"<body>{nav}<main><h1>{title}</h1>{body}</main></body></html>")


LOGIN = """<!doctype html><html><head><title>Sign in</title></head><body><h1>Sign in</h1>
<form id="f"><input name="email" placeholder="Email address"><input type="password" name="password" placeholder="Password">
<button type="submit">Sign in</button></form><div class="error-message" id="err" style="display:none">Invalid credentials</div>
<script>document.getElementById('f').addEventListener('submit', function(e) { e.preventDefault();
 if (this.email.value==='demo' && this.password.value==='demo123') {
   document.cookie='auth=1; path=/';
   location.href = new URLSearchParams(location.search).get('next') || '/app/dashboard.html';
 } else document.getElementById('err').style.display='block'; });</script></body></html>"""

SITE = {
    "index.html": '<!doctype html><html><head><title>Welcome</title></head><body><nav><a href="/login.html">Log in</a>'
                  '<a href="/about.html">About</a></nav><h1>Welcome</h1><form><input type="email" name="newsletter" '
                  'placeholder="Your email"><button>Subscribe</button></form></body></html>',
    "about.html": '<!doctype html><html><head><title>About</title></head><body><h1>About us</h1><a href="/index.html">Home</a></body></html>',
    "login.html": LOGIN,
    "app/dashboard.html": app_page("Dashboard", '<a href="https://external.example.com/">Partner site</a>'
                                   '<a href="/files/report.pdf">Download report</a><a href="mailto:a@b.c">Mail us</a>'
                                   '<a href="/app/delete.html">Delete account</a>'),
    "app/dashboard2.html": app_page("Dashboard 2", nav=NAV2),
    "app/expire.html": app_page("Expire", '<button>Ok</button>', nav=NAV2,
                                extra_head=""),
    "app/users.html": app_page("Users", '<a href="/app/user.html?id=1">Alice</a><a href="/app/user.html?id=2">Bob</a>'
                               '<a href="/app/user.html?id=3">Cara</a>'),
    "app/user.html": app_page("User", '<form><input name="fullname" placeholder="Full name"><button type="submit">Save</button></form>'
                              '<a href="/app/users.html">Back to users</a>'),
    "app/settings.html": app_page("Settings", '<form><label><input type="checkbox"> Email alerts</label><button>Save settings</button></form>'),
    "app/reports.html": app_page("Reports", '<a href="/app/deep1.html">Quarterly</a>'),
    "app/deep1.html": app_page("Deep 1", '<a href="/app/deep2.html">Next</a>'),
    "app/deep2.html": app_page("Deep 2", '<a href="/app/deep3.html">Next</a>'),
    "app/deep3.html": app_page("Deep 3", "end"),
}
SITE["spa.html"] = r"""<!doctype html><html><head><title>Shop</title></head><body>
<header><button id="menu">Open Menu</button>
<a data-test="cart-link" onclick="location.hash='/cart'" style="display:inline-block;width:30px;height:30px;background:#ccc;cursor:pointer"></a>
<div id="drawer" style="display:none">
  <a href="/spa.html#/about">About</a>
  <a href="#" id="logout_sidebar_link" onclick="new Image().src='/__hit/logout';return false">Logout</a>
  <a href="#" id="reset_sidebar_link" onclick="new Image().src='/__hit/reset';return false">Reset App State</a>
</div></header>
<main id="view"></main>
<script>
document.getElementById('menu').onclick = function() { var d = document.getElementById('drawer'); d.style.display = d.style.display === 'none' ? 'block' : 'none'; };
function render() {
  var h = location.hash.replace(/^#/, '') || '/';
  var v = document.getElementById('view');
  if (h === '/') v.innerHTML = '<h1>Products</h1><a href="#" onclick="location.hash=\'/item/4\';return false">Backpack</a> <a href="#" onclick="location.hash=\'/item/7\';return false">Bike light</a> <button onclick="new Image().src=\'/__hit/addcart\'">Add to cart</button>';
  else if (h === '/cart') v.innerHTML = '<h1>Your cart</h1><a href="#" onclick="location.hash=\'/\';return false">Continue shopping</a>';
  else if (h.indexOf('/item/') === 0) v.innerHTML = '<h1>Item</h1><button onclick="new Image().src=\'/__hit/addcart\'">Add to cart</button><a href="#" onclick="location.hash=\'/\';return false">Back to products</a>';
  else if (h === '/about') v.innerHTML = '<h1>About</h1><p>We sell things.</p>';
}
window.addEventListener('hashchange', render); render();
</script></body></html>"""
# a classic server-rendered portal: login box in the sidebar of every page (posting elsewhere), session ids in the
# links, a money page behind a plain link, an API description (XML) and a certificate download among the links
SIDEBAR = ('<div id="left"><h2>Member Services</h2><form action="/classic/login.do" method="post">'
           '<p><b>Username</b></p><div><input name="username"></div><p><b>Password</b></p>'
           '<div><input type="password" name="password"></div><input type="submit" value="Log In"></form></div>')
CLASSIC_LINKS = ('<a href="/classic/about.html;jsessionid=AB12CD34">About Us</a> '
                 '<a href="/classic/transfer.html;jsessionid=AB12CD34">Transfer Funds</a> '
                 '<a href="/classic/services/Bank?wsdl">Bank service</a> <a href="/classic/cert">Download certificate</a>')


def classic(title: str, body: str) -> str:
    return (f"<!doctype html><html><head><title>{title}</title></head><body>{SIDEBAR}"
            f"<div id='right'><h1>{title}</h1>{body}{CLASSIC_LINKS}</div></body></html>")


SITE["classic/index.html"] = classic("Welcome", "<p>Online banking.</p>")
SITE["classic/about.html"] = classic("About the bank", "<p>Since 1990.</p>")
SITE["classic/transfer.html"] = classic("Transfer Funds", '<form><input name="amount"><input type="submit" value="Transfer"></form>')
SITE["classic/cert"] = "BINARY"
# login lands on an address with a one-time token: opening it a second time is refused (OpenEMR, CSRF-link apps)
SITE["tok/login.html"] = LOGIN.replace("'/app/dashboard.html'", "'/tok/main?token_main=' + Date.now()")
TOKEN_USED: set[str] = set()
# expiring the session happens right after the page was read
SITE["app/expire.html"] = SITE["app/expire.html"].replace(
    "</body>", "<script>document.cookie='auth=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/';</script></body>")


class _Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        HITS.append(self.path)
        if "wsdl" in self.path:
            body = b'<?xml version="1.0"?><definitions name="Bank"><service name="Bank"/></definitions>'
            self.send_response(200)
            self.send_header("Content-Type", "text/xml")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/tok/main"):
            if self.path in TOKEN_USED:             # second visit: refused (the browser reports ERR_ABORTED)
                self.send_response(204)
                self.end_headers()
                return
            TOKEN_USED.add(self.path)
            body = (b'<!doctype html><html><head><title>Home</title></head><body><h1>Home</h1>'
                    b'<a href="/app/settings.html">Settings</a></body></html>')
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.endswith("/cert"):
            self.send_response(200)
            self.send_header("Content-Type", "application/x-pkcs12")
            self.send_header("Content-Disposition", 'attachment; filename="cert.pfx"')
            self.send_header("Content-Length", "6")
            self.end_headers()
            self.wfile.write(b"BINARY")
            return
        super().do_GET()


def start_site():
    root = Path(tempfile.mkdtemp(prefix="crawl_site_"))
    for name, html in SITE.items():
        f = root / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(html, encoding="utf-8")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(_Handler, directory=str(root)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


# ------------------------------------------------------- fake test generator
def make_generate(fail_on: str = "", always_fail: bool = False, shared_only_on: str = ""):
    def fake_generate(llm, snap, *, requires_login=False, business_context="", model=None, **kw):
        if always_fail or (fail_on and fail_on in snap.url):
            raise LLMError("simulated LLM failure")
        fp = fingerprint_snapshot(snap)
        if shared_only_on and shared_only_on in snap.url:     # every case the AI wrote only covered header/footer
            return GenerationResult(cases=[], rejected=[{"title": "t", "reasons": [
                "only tests page elements (header/footer/menu) already covered on other pages"]}], page_key=fp.key)
        first = snap.elements[0] if snap.elements else None
        check = Check(check="element_visible", target=first["id"]) if first else Check(check="url_unchanged")
        case = GeneratedTestCase(
            id="TC_PAGE_001", title=f"Page loads: {snap.title}", type="ui",
            steps=[Step(n=1, action="navigate", value="{{BASE_URL}}/")], expected_result="Page is shown",
            checks=[check], source="dom_fact", confidence="high", page_url=snap.url, page_key=fp.key,
            page_name="page", requires_login=requires_login,
        )
        return GenerationResult(cases=[case], page_name="page", page_key=fp.key)
    return fake_generate


# ---------------------------------------------------------------------- tests
EXPECTED = {"index.html", "login.html", "about.html", "app/dashboard.html", "app/users.html", "app/settings.html",
            "app/reports.html", "app/user.html?id", "app/deep1.html"}


def _routes(store, run_id, status="generated"):
    return {p["route"].split("/", 1)[1] for p in store.list_pages(run_id) if p["status"] == status}


def run_tests(store) -> list[str]:
    srv, base = start_site()
    failures: list[str] = []

    def check(name, cond, extra=""):
        print(f"  {'OK  ' if cond else 'FAIL'} {name} {extra}")
        if not cond:
            failures.append(name)

    def cfg(path="index.html", creds=DEMO, **kw):
        return CrawlConfig(start_url=f"{base}/{path}", credentials=creds, headless=True, delay_ms=0, **{"max_depth": 2, **kw})

    quiet = dict(on_event=lambda ev: None, llm=None, store=store)
    runs: list[str] = []
    try:
        print("1. Full crawl: login first, limits, never-follow rules")
        HITS.clear()
        s = crawl(cfg(), generate_fn=make_generate(), **quiet)
        runs.append(s.run_id)
        got = _routes(store, s.run_id)
        check("visited exactly the expected page types", got == EXPECTED, f"-> missing={EXPECTED - got} extra={got - EXPECTED}")
        check("stopped because queue is empty", s.stopped_reason == "finished", f"-> {s.stopped_reason}")
        paths = [h.split("?")[0] for h in HITS]
        check("never requested logout / delete / pdf / external", not any(
            x in " ".join(HITS) for x in ("/logout", "delete.html", ".pdf", "external")))
        check("depth limit: deep2 never requested", "/app/deep2.html" not in paths)
        check("same page type visited once (users 2 and 3 skipped)", not any("id=2" in h or "id=3" in h for h in HITS))
        check("newsletter email box did not look like a login page", "login.html" in got)
        cases = store.list_test_cases(s.run_id)
        ids = [c["id"] for c in cases]
        check("every page has test cases and ids are unique", len(cases) == len(EXPECTED) and len(set(ids)) == len(ids), f"-> {len(cases)} cases")
        pub = {c["page_url"].split("/", 3)[3].split("?")[0] for c in cases if not c["requires_login"]}
        check("only pre-login pages (incl. public About page) are marked 'no login needed'", pub == {"index.html", "login.html", "about.html"}, f"-> {pub}")
        check("summary + files written", s.test_cases == len(EXPECTED) and all(Path(f).exists() for f in s.files))

        print("\n2. Stop at page limit, then resume")
        s1 = crawl(cfg(max_pages=4), generate_fn=make_generate(), **quiet)
        runs.append(s1.run_id)
        check("first run stops at the limit", s1.stopped_reason == "max_pages" and s1.test_cases == 4, f"-> {s1.stopped_reason}, {s1.test_cases} cases")
        s2 = crawl(cfg(max_pages=30), generate_fn=make_generate(), run_id=s1.run_id, **quiet)
        ids2 = [c["id"] for c in store.list_test_cases(s1.run_id)]
        check("resume finishes the rest, nothing done twice",
              s2.stopped_reason == "finished" and _routes(store, s1.run_id) == EXPECTED and len(set(ids2)) == len(ids2) == len(EXPECTED),
              f"-> {s2.stopped_reason}, {len(ids2)} cases")

        print("\n3. One failing page does not stop the run")
        s3 = crawl(cfg(), generate_fn=make_generate(fail_on="settings"), **quiet)
        runs.append(s3.run_id)
        check("others generated, settings marked failed",
              _routes(store, s3.run_id) == EXPECTED - {"app/settings.html"} and s3.pages.get("failed") == 1 and s3.stopped_reason == "finished",
              f"-> {s3.pages}")

        print("\n3b. A page with nothing new is skipped, not counted as an AI failure")
        s3b = crawl(cfg(), generate_fn=make_generate(shared_only_on="settings"), **quiet)
        runs.append(s3b.run_id)
        check("settings skipped (nothing new), no failures, run finished",
              s3b.pages.get("failed", 0) == 0 and s3b.pages.get("skipped", 0) >= 1 and s3b.stopped_reason == "finished", f"-> {s3b.pages}, {s3b.stopped_reason}")

        print("\n4. LLM down: stops after 3 failures in a row")
        s4 = crawl(cfg(), generate_fn=make_generate(always_fail=True), **quiet)
        runs.append(s4.run_id)
        check("aborts with llm_errors", s4.stopped_reason == "llm_errors", f"-> {s4.stopped_reason}, {s4.pages}")

        print("\n5. Session expires mid-crawl")
        s5 = crawl(cfg(path="login.html?next=/app/dashboard2.html"), generate_fn=make_generate(), **quiet)
        runs.append(s5.run_id)
        check("detected and stopped", s5.stopped_reason == "session_lost", f"-> {s5.stopped_reason}, {s5.pages}")

        print("\n6. No credentials: public pages only")
        s6 = crawl(cfg(creds=None), generate_fn=make_generate(), **quiet)
        runs.append(s6.run_id)
        req = {c["requires_login"] for c in store.list_test_cases(s6.run_id)}
        check("crawled public pages, none need login",
              _routes(store, s6.run_id) == {"index.html", "about.html", "login.html"} and req == {False},
              f"-> {_routes(store, s6.run_id)}")

        print("\n7. Wrong password")
        s7 = crawl(cfg(creds=Credentials("demo", "wrong")), generate_fn=make_generate(), **quiet)
        runs.append(s7.run_id)
        check("login_failed, only pre-login pages generated",
              s7.stopped_reason == "login_failed" and _routes(store, s7.run_id) == {"index.html", "login.html", "about.html"},
              f"-> {s7.stopped_reason}")

        print("\n8. User presses stop")
        flag = {"stop": False}

        def watch(ev):
            if ev["type"] == "page" and ev["pages_done"] >= 3:
                flag["stop"] = True

        s8 = crawl(cfg(), generate_fn=make_generate(), llm=None, store=store, on_event=watch, should_stop=lambda: flag["stop"])
        runs.append(s8.run_id)
        check("stops cleanly", s8.stopped_reason == "stopped_by_user" and s8.test_cases >= 3, f"-> {s8.stopped_reason}, {s8.test_cases} cases")

        print("\n9. JavaScript-only navigation (no real hrefs, hash routes, burger menu)")
        HITS.clear()
        s9 = crawl(cfg(path="spa.html", creds=None), generate_fn=make_generate(), **quiet)
        runs.append(s9.run_id)
        got9 = _routes(store, s9.run_id)
        check("found cart, product, about pages by clicking",
              got9 == {"spa.html", "spa.html#/cart", "spa.html#/item/:id", "spa.html#/about"}, f"-> {got9}")
        check("never clicked logout / reset / add-to-cart", not any("/__hit/" in h for h in HITS), f"-> {[h for h in HITS if '__hit' in h]}")

        print("\n10. Classic server-rendered site (sidebar login, session ids, XML and download links)")
        HITS.clear()
        seen_kw: dict[str, dict] = {}
        gen = make_generate()

        def spy(llm, snap, **kw):
            seen_kw[snap.url.rsplit("/", 1)[-1]] = kw
            return gen(llm, snap, **kw)
        s10 = crawl(cfg(path="classic/index.html", creds=None, max_pages=10), generate_fn=spy, **quiet)
        runs.append(s10.run_id)
        got10 = _routes(store, s10.run_id)
        check("opened the money page behind a plain link and the about page",
              {"classic/transfer.html", "classic/about.html"} <= got10, f"-> {got10}")
        check("session ids never requested", not any("jsessionid" in h.lower() for h in HITS), f"-> {HITS}")
        check("XML and download are not pages and do not use up the limit",
              not any("wsdl" in r or "cert" in r for r in got10) and s10.pages.get("generated") == len(got10),
              f"-> {got10} {s10.pages}")
        check("sidebar login form tested once: shared on later pages",
              bool(seen_kw.get("about.html", {}).get("shared_element_ids")) and not seen_kw.get("index.html", {}).get("shared_element_ids"),
              f"-> { {k: bool(v.get('shared_element_ids')) for k, v in seen_kw.items()} }")
        print("\n11. Login lands on a one-time token address")
        s11 = crawl(cfg(path="tok/login.html", max_pages=3), generate_fn=make_generate(), **quiet)
        runs.append(s11.run_id)
        got11 = _routes(store, s11.run_id)
        check("the landing page is read, not opened again", any(r.startswith("tok/main") for r in got11), f"-> {got11}")
        check("and the crawl goes on from it", "app/settings.html" in got11, f"-> {got11}")
        check("the sidebar title is not the page's own heading",
              "Member Services" in (seen_kw.get("about.html", {}).get("shared_headings") or set()))
    finally:
        srv.shutdown()
        for r in runs:
            store.delete_run(r)
    print("\nALL OK" if not failures else f"\nFAILED: {failures}")
    return failures


if __name__ == "__main__":
    from config import MongoSettings, load_mongo_settings
    from storage.store import Store

    base_cfg = load_mongo_settings()
    test_db = "qa_platform_test"
    st = Store(MongoSettings(uri=base_cfg.uri, db_name=test_db))
    try:
        st.ping()
    except Exception as exc:
        print(f"MongoDB not reachable: {exc}")
        sys.exit(2)
    try:
        sys.exit(1 if run_tests(st) else 0)
    finally:
        st._client.drop_database(test_db)