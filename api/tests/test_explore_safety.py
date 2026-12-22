"""While EXPLORING the agent only looks for pages. It must never use a control that changes something:
- delete / pay / log out in several languages, as a label, an icon's label, an id or a test id
- the user's own never-click words (enforced, not only told to the AI)
- action buttons (Save, Approve, Export ...) and text-less icons in the page content
- logout / delete endpoints by URL, also in the query string
Checked on plain data and with real clicks in a browser.
"""
from __future__ import annotations

import pytest

from explorer.click_discovery import discover_by_clicking, pick_candidates
from explorer.link_discovery import discover_links
from explorer.page_snapshot import capture_snapshot
from explorer.safety import is_destructive, is_destructive_link, is_destructive_url, never_click_reason

BASE = "https://app.test/home"


@pytest.mark.parametrize("label", [
    "Delete", "deleteBtn", "removeItem", "logout_sidebar_link", "Buy", "Place your order", "Confirm and pay",
    "Pay with card", "Submit order", "Book now", "Cancel order", "Empty cart", "Terminate", "Withdraw",
    "Eliminar", "ELIMINAR CUENTA", "Löschen", "Supprimer", "Abmelden", "Cerrar sesión", "Pagar", "Excluir", "Sair",
    "Esci", "Sil", "حذف", "لاگ آؤٹ"])
def test_destructive_labels(label):
    assert is_destructive(label), label


@pytest.mark.parametrize("label", [
    "Pay Grades", "Payroll", "Login", "Save", "Add to cart", "Search", "Buyers", "Silver plan", "Paginate", "Salary",
    "Deleted items", "Eliminatorias", "Basil", "Comprador", "Withdrawal history", "Wissenschaft", ""])
def test_harmless_labels(label):
    assert not is_destructive(label), label


def test_a_link_that_only_opens_a_page_is_followed():
    assert is_destructive_link("Cerrar sesión") and is_destructive_link("signOut") and is_destructive_link("Löschen")
    for money in ("Transfer Funds", "Pagar", "Checkout", "Pay Bills", "Comprar"):
        assert not is_destructive_link(money), money          # the page with the form is opened, the form never sent


@pytest.mark.parametrize("path, query", [
    ("/logout", ""), ("/users/sign_out", ""), ("/auth/log_out", ""), ("/signoff", ""), ("/doLogout", ""),
    ("/deleteAccount", ""), ("/wp-login.php", "action=logout"), ("/item", "action=delete&id=5"), ("/cart", "remove=3"),
    ("/account/delete-account", ""), ("/logout.do", "")])
def test_destructive_urls(path, query):
    assert is_destructive_url(path, query), (path, query)


@pytest.mark.parametrize("path, query", [
    ("/blog/how-to-delete-your-account", ""), ("/docs/remove-background-from-image", ""), ("/products", "page=2"),
    ("/search", "q=how+to+delete+a+file+quickly"), ("/login", "next=/dashboard"), ("/", "")])
def test_pages_about_deleting_are_still_visited(path, query):
    assert not is_destructive_url(path, query), (path, query)


def _a(name, href=None, region="main", **kw):
    return {"id": "e1", "tag": "a", "role": "link", "name": name, "href": href, "region": region,
            "locator": {"role": "link", "name": name}, "attrs": {}, **kw}


def test_links_respect_urls_icons_and_the_users_words():
    data = {"elements": [
        _a("Reports", "https://app.test/reports"),
        _a("", "https://app.test/session?action=logout"),                       # icon-only logout by query
        _a("", "https://app.test/out", vlabel="Cerrar sesión"),                 # icon-only, label only on the icon
        _a("Sync now", "https://app.test/sync"),
        _a("Billing", "https://app.test/billing"),
    ]}
    assert [l["name"] for l in discover_links(data, BASE)] == ["Reports", "Sync now", "Billing"]
    assert [l["name"] for l in discover_links(data, BASE, ["sync now", "Billing"])] == ["Reports"]


def _c(tag, name, region="main", **kw):
    return {"id": "e" + name.replace(" ", "") + region, "tag": tag, "role": "link" if tag == "a" else "button",
            "name": name, "href": None, "region": region, "locator": {"role": "x", "name": name}, "attrs": {}, **kw}


def test_only_navigation_is_picked_for_clicking():
    els = [
        _c("a", "Products", "nav"), _c("button", "Open menu", "header"), _c("a", "Blue mug"),
        _c("a", "Export", "nav"), _c("a", "Sync now", "nav"),     # an action stays an action inside a menu too
        _c("a", "Trash", vtext=None),                     # named by a hidden <title>, but a person sees only an icon
        _c("button", "Cart", "header", vtext=None),       # an icon in the header is a menu: allowed
        _c("a", "Save"), _c("a", "Approve all"), _c("button", "Export", "header"), _c("a", "Send invite"),
        _c("a", ""),                                      # a text-less icon in the page content (a row's trash icon)
        _c("a", "", vlabel="Delete icon"), _c("a", "deleteBtn"), _c("a", "Eliminar"), _c("button", "Cerrar sesión", "header"),
        _c("a", "Archive"),
    ]
    picked = [e["name"] for e in pick_candidates({"elements": els}, BASE, 20)]
    assert picked == ["Products", "Open menu", "Cart", "Blue mug"]
    assert "Blue mug" not in [e["name"] for e in pick_candidates({"elements": els}, BASE, 20, ["blue mug"])]


def test_never_click_reason_is_shared():
    assert never_click_reason("Eliminar") and never_click_reason("Sync now", ["sync now"])
    assert never_click_reason("Products", ["sync now"]) is None


# ---------------------------------------------------------------- real clicks in a browser
PAGE = """<!doctype html><html><head><title>Admin</title></head><body>
<nav><a href="#" id="m-orders" onclick="go('orders')">Orders</a> <a href="#" onclick="hit('nav-sync')">Sync now</a></nav>
<main><h1>Admin</h1>
<a href="#" onclick="hit('eliminar')">Eliminar</a>
<a href="#" onclick="hit('approve')">Approve all</a>
<a href="#" onclick="hit('icon')" class="btn-del"><svg width="12" height="12"><title>Trash</title></svg></a>
<a href="#" id="deleteBtn" onclick="hit('camel')">X</a>
<a href="#" onclick="hit('archive')">Archive</a>
<a href="#" onclick="go('mug')">Blue mug</a>
<p id="log"></p></main>
<script>
function hit(n) { document.getElementById('log').textContent += n + ' '; window.__hits = (window.__hits || []).concat(n); }
function go(n) { history.pushState({}, '', '/' + n); }
</script></body></html>"""


def test_exploring_clicks_only_navigation(tmp_path):
    import threading
    from functools import partial
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

    from core.browser import BrowserSession
    (tmp_path / "index.html").write_text(PAGE, encoding="utf-8")
    for name in ("orders", "mug"):
        (tmp_path / name).write_text("<!doctype html><title>x</title><h1>" + name + "</h1>", encoding="utf-8")

    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(tmp_path)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/index.html"
    try:
        bs = BrowserSession(headless=True).start()
    except Exception as exc:
        srv.shutdown()
        pytest.skip(f"Playwright Chromium not available: {type(exc).__name__}")
    try:
        bs.page.add_init_script("window.__hits = JSON.parse(sessionStorage.getItem('hits') || '[]');"
                                "setInterval(() => sessionStorage.setItem('hits', JSON.stringify(window.__hits)), 50);")
        bs.goto(base)
        found = discover_by_clicking(bs, capture_snapshot(bs.page), max_clicks=20, never_click=["archive"])
        bs.page.wait_for_timeout(200)
        hits = bs.page.evaluate("JSON.parse(sessionStorage.getItem('hits') || '[]')")
        assert hits == [], f"the explorer used a control that changes something: {hits}"
        assert sorted(f["url"].rsplit("/", 1)[1] for f in found) == ["mug", "orders"]      # navigation was still found
    finally:
        bs.close()
        srv.shutdown()
