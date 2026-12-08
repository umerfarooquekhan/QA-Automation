"""A demo website to practise on - runs on YOUR computer, no internet needed.

    python scripts/demo_site.py            # then open http://127.0.0.1:8800/   (Ctrl+C to stop)

Login      : username  demo     password  demo123
OTP step   : code 123456  (use the "Log in with OTP" link)
Other logins on the landing page: "bot check" (Cloudflare-style page) and "captcha" - you solve them by hand.

Contains: landing page, 4 kinds of login, dashboard, users (+ detail pages, a delete link the crawler must avoid),
orders (table + detail), settings (form with required/maxlength/min/max/email/url rules), reports, external + pdf
links, and /shop.html - a JavaScript-only shop (no real links, hash routes, burger menu).
"""
import argparse
import http.server
import tempfile
from functools import partial
from pathlib import Path

CSS = ("<style>body{font-family:Arial,sans-serif;margin:0;color:#222}nav,footer{background:#1f3a5f;padding:12px}"
       "nav a,footer a{color:#fff;margin-right:16px;text-decoration:none}main{padding:20px}table{border-collapse:collapse}"
       "td,th{border:1px solid #ccc;padding:6px 10px}input,select,textarea{display:block;margin:6px 0 12px;padding:6px}"
       ".error-message{color:#b00020}.ok{color:#0a7d2c}</style>")
PROTECT = "<script>if(!document.cookie.includes('auth=1'))location.replace('/login.html')</script>"
APP_NAV = ('<nav><a href="/app/dashboard.html">Dashboard</a><a href="/app/users.html">Users</a>'
           '<a href="/app/orders.html">Orders</a><a href="/app/settings.html">Settings</a>'
           '<a href="/app/reports.html">Reports</a><a href="/logout">Logout</a></nav>')
APP_FOOTER = ('<footer><a href="https://example.com/help">Help center (external)</a>'
              '<a href="/files/handbook.pdf">Handbook (PDF)</a></footer>')


def page(title, body, protected=True, nav=APP_NAV, footer=APP_FOOTER):
    guard = PROTECT if protected else ""
    return f"<!doctype html><html><head><title>{title}</title>{CSS}{guard}</head><body>{nav}<main><h1>{title}</h1>{body}</main>{footer}</body></html>"


def login_page(next_url, extra=""):
    return f"""<!doctype html><html><head><title>Sign in</title>{CSS}</head><body><main><h1>Sign in</h1>
<form id="f"><label>Username<input name="username" placeholder="Username"></label>
<label>Password<input type="password" name="password" placeholder="Password"></label>{extra}
<button type="submit">Log in</button></form>
<div class="error-message" id="err" style="display:none">Invalid credentials</div></main>
<script>document.getElementById('f').addEventListener('submit', function(e) {{
  e.preventDefault();
  var cap = document.querySelector('textarea[name="g-recaptcha-response"]');
  if (cap && !cap.value) {{ var m = document.getElementById('err'); m.textContent = 'Please complete the captcha'; m.style.display = 'block'; return; }}
  if (this.username.value === 'demo' && this.password.value === 'demo123') {{ document.cookie = 'auth=1; path=/'; location.href = '{next_url}'; }}
  else {{ var m2 = document.getElementById('err'); m2.textContent = 'Invalid credentials'; m2.style.display = 'block'; }}
}});</script></body></html>"""


USERS = [(1, "Alice Khan", "alice@example.com", "Admin"), (2, "Bilal Ahmed", "bilal@example.com", "Editor"),
         (3, "Sara Malik", "sara@example.com", "Viewer"), (4, "Omar Farooq", "omar@example.com", "Viewer")]
ORDERS = [(101, "Alice Khan", "Paid", "$120.00"), (102, "Sara Malik", "Pending", "$45.50"), (103, "Omar Farooq", "Shipped", "$310.00")]

SITE = {
    "index.html": page("Acme Demo", "<p>Welcome to the Acme demo app.</p>", protected=False, footer="",
                       nav='<nav><a href="/login.html">Log in</a><a href="/login_otp.html">Log in with OTP</a>'
                           '<a href="/login_cf.html">Log in with bot check</a><a href="/login_captcha.html">Log in with captcha</a>'
                           '<a href="/about.html">About</a><a href="/shop.html">Demo shop (JavaScript only)</a></nav>'),
    "about.html": page("About", "<p>A small app used to practise test automation.</p><a href='/index.html'>Home</a>", protected=False, nav="", footer=""),
    "login.html": login_page("/app/dashboard.html"),
    "login_otp.html": login_page("/otp.html"),
    "login_cf.html": login_page("/cf.html"),
    "login_captcha.html": login_page(
        "/app/dashboard.html",
        '<div class="g-recaptcha"><iframe src="https://www.google.com/recaptcha/api2/anchor?k=demo" style="width:300px;height:80px;border:1px solid #999"></iframe>'
        '<label><input type="checkbox" id="robot" onchange="document.querySelector(\'textarea\').value=this.checked?\'token\':\'\'"> I am not a robot (demo captcha)</label>'
        '<textarea name="g-recaptcha-response" style="display:none"></textarea></div>'),
    "otp.html": page("Two-factor authentication",
                     '<p>Enter the code we sent you (demo code: 123456)</p><input autocomplete="one-time-code" name="otp_code" placeholder="6-digit code">'
                     '<button id="verify">Verify</button><div class="error-message" id="e" style="display:none">Wrong code</div>'
                     "<script>document.getElementById('verify').onclick=function(){if(document.querySelector('input').value==='123456'){"
                     "document.cookie='auth=1; path=/';location.href='/app/dashboard.html';}else document.getElementById('e').style.display='block';};</script>",
                     protected=False, nav="", footer=""),
    "cf.html": ("<!doctype html><html><head><title>Just a moment...</title></head><body><p>Checking your browser before accessing the site.</p>"
                "<form id='challenge-form'><button type='button' onclick=\"document.cookie='auth=1; path=/';location.href='/app/dashboard.html'\">I am human</button></form></body></html>"),
    "app/dashboard.html": page("Dashboard", "<p>Users: 4 | Open orders: 2 | Revenue: $475.50</p>"
                               '<a href="/app/users.html">Manage users</a> <a href="/app/orders.html">View orders</a>'),
    "app/users.html": page("Users", "<table><tr><th>Name</th><th>Email</th><th>Role</th><th>Actions</th></tr>" + "".join(
        f"<tr><td>{n}</td><td>{e}</td><td>{r}</td><td><a href='/app/user.html?id={i}'>Edit</a> <a href='/app/delete.html?id={i}'>Delete</a></td></tr>"
        for i, n, e, r in USERS) + "</table>"),
    "app/user.html": page("Edit user", """<form onsubmit="event.preventDefault();document.getElementById('msg').textContent='Saved';">
<label>Full name<input name="fullname" required maxlength="40" placeholder="Full name"></label>
<label>Email<input type="email" name="email" required placeholder="Email"></label>
<label>Role<select name="role"><option>Admin</option><option>Editor</option><option>Viewer</option></select></label>
<label><input type="checkbox" name="active" checked> Active</label><button type="submit">Save user</button></form>
<p id="msg" class="ok"></p><a href="/app/users.html">Back to users</a>"""),
    "app/orders.html": page("Orders", "<label>Status<select aria-label='Status filter'><option>All</option><option>Paid</option><option>Pending</option><option>Shipped</option></select></label>"
                            "<table><tr><th>Order</th><th>Customer</th><th>Status</th><th>Total</th></tr>" + "".join(
                                f"<tr><td><a href='/app/order.html?id={i}'>#{i}</a></td><td>{c}</td><td>{s}</td><td>{t}</td></tr>" for i, c, s, t in ORDERS) + "</table>"),
    "app/order.html": page("Order details", "<p>Customer, items and shipping details.</p><a href='/app/orders.html'>Back to orders</a>"),
    "app/settings.html": page("Settings", """<form onsubmit="event.preventDefault();document.getElementById('msg').textContent='Settings saved';">
<label>Display name<input name="display" required maxlength="30" placeholder="Display name"></label>
<label>Age<input type="number" name="age" min="18" max="99" placeholder="Age"></label>
<label>Website<input type="url" name="site" placeholder="https://"></label>
<label>Bio<textarea name="bio" maxlength="200" placeholder="Short bio"></textarea></label>
<label><input type="checkbox" name="news"> Email me product news</label><button type="submit">Save settings</button></form><p id="msg" class="ok"></p>"""),
    "app/reports.html": page("Reports", "<a href='/app/report.html'>Monthly report</a>"),
    "app/report.html": page("Monthly report", "<p>Sales are up 12% compared with last month.</p>"),
    "shop.html": r"""<!doctype html><html><head><title>Demo Shop</title></head><body style="margin:0;font-family:Arial">
<div style="height:60px;background:#1f3a5f"><button id="menu">Open Menu</button>
<a data-test="cart-link" onclick="location.hash='/cart'" style="display:inline-block;width:30px;height:30px;background:#ccc;cursor:pointer"></a>
<div id="drawer" style="display:none;background:#fff"><a href="/shop.html#/about">About</a> <a href="#" onclick="return false">Logout</a></div></div>
<main id="view" style="padding:20px"></main>
<script>
document.getElementById('menu').onclick = function() { var d = document.getElementById('drawer'); d.style.display = d.style.display === 'none' ? 'block' : 'none'; };
function render() {
  var h = location.hash.replace(/^#/, '') || '/', v = document.getElementById('view');
  if (h === '/') v.innerHTML = '<h1>Products</h1><a href="#" onclick="location.hash=\'/item/4\';return false">Backpack</a> | <a href="#" onclick="location.hash=\'/item/7\';return false">Bike light</a><br><br><button>Add to cart</button>';
  else if (h === '/cart') v.innerHTML = '<h1>Your cart</h1><p>Your cart is empty.</p><a href="#" onclick="location.hash=\'/\';return false">Continue shopping</a>';
  else if (h.indexOf('/item/') === 0) v.innerHTML = '<h1>Product</h1><p>A very nice product.</p><button>Add to cart</button> <a href="#" onclick="location.hash=\'/\';return false">Back to products</a>';
  else if (h === '/about') v.innerHTML = '<h1>About the shop</h1>';
}
window.addEventListener('hashchange', render); render();
</script></body></html>""",
}


class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def write_site() -> Path:
    root = Path(tempfile.mkdtemp(prefix="demo_site_"))
    for name, html in SITE.items():
        f = root / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(html, encoding="utf-8")
    return root


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8800)
    args = ap.parse_args()
    root = write_site()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), partial(Handler, directory=str(root)))
    base = f"http://127.0.0.1:{args.port}"
    print(f"Demo site running at {base}/   (Ctrl+C to stop)")
    print("  login: demo / demo123   |   OTP code: 123456")
    print(f"  crawl it:  python scripts/run_crawl.py {base}/ --username demo --password demo123 --max-pages 12")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")


if __name__ == "__main__":
    main()