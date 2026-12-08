"""Local test website for executor tests. Variants change the site between runs:
  v1          normal
  renamed     the Login button has a new text/id/test id (UI change, same behaviour) -> replay must heal
  newerror    the login error text is different (behaviour change)                 -> replay must FAIL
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
    return f"""<!doctype html><html><head><title>Sign in</title></head><body><h1>Sign in</h1>
<form id="f"><label for="u">Username</label><input id="u" name="username" placeholder="Username">
<label for="p">Password</label><input id="p" type="password" name="password" placeholder="Password">{btn}</form>
<div id="err" role="alert" style="display:none">{err}</div>
<script>document.getElementById('f').addEventListener('submit', function(e) {{ e.preventDefault();
 if (this.username.value === 'demo' && this.password.value === 'demo123') {{ document.cookie='auth=1; path=/'; location.href='/app/shop.html'; }}
 else document.getElementById('err').style.display='block'; }});</script></body></html>"""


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

INDEX = """<!doctype html><html><head><title>Welcome</title></head><body><h1>Welcome</h1>
<a href="/login.html">Log in</a></body></html>"""


def start_site(variant: str = "v1"):
    root = Path(tempfile.mkdtemp(prefix=f"exec_site_{variant}_"))
    files = {"index.html": INDEX, "login.html": _login(variant), "app/shop.html": SHOP, "app/cart.html": CART}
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
