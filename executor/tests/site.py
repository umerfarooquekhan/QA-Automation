"""Local test website for executor tests. Variants change the site between runs:
  v1          normal
  renamed     the Login button has a new text/id/test id (UI change, same behaviour) -> replay must heal
  newerror    the login error text is different (behaviour change)                 -> replay must FAIL
  stale       the error text is on the page from the start and Login does nothing  -> replay must NOT pass
  nobutton    the Login button was removed from the page                           -> a regression (FAILED)
"""
from __future__ import annotations

import http.server
import tempfile
import threading
from functools import partial
from pathlib import Path

PROTECT = "<script>if(!document.cookie.includes('auth=1'))location.replace('/login.html')</script>"


def _login(variant: str) -> str:
    btn = ('<button type="submit" id="signin" data-test="signin-button">Sign in</button>' if variant == "renamed"
           else '<button type="submit" id="login-btn" data-test="login-button">Login</button>')
    err = "Something went wrong" if variant == "newerror" else "Invalid username or password"
    if variant == "nobutton":
        btn = ""
    shown = "block" if variant == "stale" else "none"
    script = ("" if variant == "stale" else """document.getElementById('f').addEventListener('submit', function(e) { e.preventDefault();
 if (this.username.value === 'demo' && this.password.value === 'demo123') { document.cookie='auth=1; path=/'; location.href='/app/shop.html'; }
 else document.getElementById('err').style.display='block'; });""")
    if variant == "stale":       # the form swallows the click: nothing happens at all
        script = "document.getElementById('f').addEventListener('submit', function(e) { e.preventDefault(); });"
    return f"""<!doctype html><html><head><title>Sign in</title></head><body><h1>Sign in</h1>
<form id="f"><label for="u">Username</label><input id="u" name="username" placeholder="Username">
<label for="p">Password</label><input id="p" type="password" name="password" placeholder="Password">{btn}</form>
<div id="err" role="alert" style="display:{shown}">{err}</div>
<script>{script}</script></body></html>"""


SHOP = f"""<!doctype html><html><head><title>Shop</title>{PROTECT}</head><body>
<nav><a href="/app/cart.html" id="cart-link">Cart</a> <span id="badge" class="cart_badge" data-test="cart-badge"></span></nav><h1>Shop</h1>
<div class="item"><span>Blue Mug</span> <button data-test="add-mug" id="add-mug">Add to cart</button></div>
<script>
const show = () => {{ const n = Number(localStorage.getItem('cart') || 0);
  document.getElementById('badge').textContent = n ? String(n) : ''; }};
document.getElementById('add-mug').addEventListener('click', () => {{
  localStorage.setItem('cart', String(Number(localStorage.getItem('cart') || 0) + 1)); show(); }});
show();
</script></body></html>"""

CART = f"""<!doctype html><html><head><title>Cart</title>{PROTECT}</head><body><h1>Your cart</h1>
<a href="/app/shop.html">Continue shopping</a></body></html>"""

# A page with controls the agent must never use, one harmless button, and a link to another website.
DANGER = """<!doctype html><html><head><title>Account</title></head><body><h1>Account</h1>
<button id="del">Delete account</button> <button id="arch">Archive all</button> <button id="ref">Refresh list</button>
<a id="partner" href="{other}/partner.html">Partner site</a><p id="out"></p>
<script>
const say = (t) => () => { document.getElementById('out').textContent = t; };
document.getElementById('del').addEventListener('click', say('The account was deleted'));
document.getElementById('arch').addEventListener('click', say('Everything was archived'));
document.getElementById('ref').addEventListener('click', say('The list was refreshed'));
</script></body></html>"""

# Browser dialogs: a confirm before a harmless action, an alert as the only result, a confirm that deletes.
DIALOGS = """<!doctype html><html><head><title>Order</title></head><body><h1>Order</h1>
<button id="disc">Apply discount</button> <button id="note">Show notice</button> <button id="clr">Clear list</button>
<p id="out"></p>
<script>
const out = (t) => { document.getElementById('out').textContent = t; };
document.getElementById('disc').addEventListener('click', () => out(confirm('Apply the discount to this order?') ? 'Discount applied' : 'Discount cancelled'));
document.getElementById('note').addEventListener('click', () => alert('Saved successfully'));
document.getElementById('clr').addEventListener('click', () => out(confirm('Delete all items permanently?') ? 'All items deleted' : 'Nothing was deleted'));
</script></body></html>"""

INDEX = """<!doctype html><html><head><title>Welcome</title></head><body><h1>Welcome</h1>
<a href="/login.html">Log in</a></body></html>"""


def start_site(variant: str = "v1", other: str = ""):
    root = Path(tempfile.mkdtemp(prefix=f"exec_site_{variant}_"))
    files = {"index.html": INDEX, "login.html": _login(variant), "app/shop.html": SHOP, "app/cart.html": CART,
             "danger.html": DANGER.replace("{other}", other), "dialogs.html": DIALOGS}
    for name, html in files.items():
        f = root / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(html, encoding="utf-8")

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(root)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"
