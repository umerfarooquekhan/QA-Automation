"""explorer/click_discovery.py - find pages that plain <a href> parsing cannot see.

Modern apps (React/Vue/...) navigate with JavaScript: cart icons, product titles and menus are often
<a> tags without a real href. This module CLICKS a limited set of navigation-like elements, watches what
happens and puts the page back:
    URL changed              -> new route found (recorded, page reloaded to the original URL)
    new same-site links show -> (e.g. a burger menu opened) recorded
    anything else            -> ignored
Only navigation-like things are clicked: links/tabs/menu items without a usable href, and plain buttons
inside header/nav/aside (hamburger menus). Never page-content buttons, form controls, submit buttons, or
anything whose label/id/test-id sounds destructive (delete, logout, reset, pay ...).
New tabs are closed, alert/confirm dialogs are dismissed, other sites are never followed.
"""
from __future__ import annotations

from typing import Callable, Optional
from urllib.parse import urlsplit

from core.browser import BrowserSession
from core.locators import LocatorNotFound, resolve
from explorer.fingerprint import route_template
from explorer.link_discovery import _host, discover_links
from explorer.page_snapshot import PageSnapshot, capture_snapshot
from explorer.safety import is_destructive, is_destructive_url

_REGION_RANK = {"nav": 0, "aside": 1, "header": 2, "main": 3, None: 3, "footer": 5}
_NAVLIKE_ROLES = {"link", "tab", "menuitem"}
_MENU_REGIONS = {"header", "nav", "aside"}


def _label(e: dict) -> str:
    loc = e.get("locator") or {}
    return " ".join(str(x) for x in (e.get("name"), e.get("testid"), loc.get("id"), loc.get("name_attr")) if x)


def _has_real_href(e: dict, base_url: str) -> bool:
    href = e.get("href")
    return bool(href) and route_template(href) != route_template(base_url)


def pick_candidates(data: dict, base_url: str, max_n: int) -> list[dict]:
    out, seen = [], set()
    for e in data.get("elements", []):
        if _has_real_href(e, base_url) or e.get("form") or (e.get("attrs") or {}).get("disabled"):
            continue
        navlike = e.get("role") in _NAVLIKE_ROLES or e.get("tag") == "a"
        menu_button = e.get("tag") == "button" and e.get("region") in _MENU_REGIONS and e.get("type") != "submit"
        if not (navlike or menu_button):
            continue
        if is_destructive(_label(e)):
            continue
        key = (e.get("role"), e.get("name") or e.get("testid") or (e.get("locator") or {}).get("css"))
        if key in seen:
            continue
        seen.add(key)
        out.append(e)
    out.sort(key=lambda e: _REGION_RANK.get(e.get("region"), 4))
    return out[:max_n]


def _close_extra_tabs(bs: BrowserSession) -> None:
    for pg in list(bs.context.pages):
        if pg is not bs.page:
            try:
                pg.close()
            except Exception:
                pass


def discover_by_clicking(
    bs: BrowserSession,
    snap: PageSnapshot,
    *,
    max_clicks: int = 12,
    known_urls: Optional[set[str]] = None,
    avoid_path: Optional[str] = None,
    note: Callable[[str], None] = lambda m: None,
) -> list[dict]:
    """Returns [{"url", "name", "region": "click"}] for pages found by clicking. Leaves the browser on snap.url."""
    page = bs.page
    base_url = snap.url
    base_site = _host(urlsplit(base_url).netloc)
    known = set(known_urls or ())
    found: list[dict] = []

    def add(url: str, name: str) -> None:
        if url not in known and url != base_url:
            known.add(url)
            found.append({"url": url, "name": name, "region": "click"})

    for el in pick_candidates(snap.data, base_url, max_clicks):
        name = el.get("name") or el.get("testid") or el["id"]
        try:
            target = resolve(page, el["locator"], timeout_ms=2000)
            target.click(timeout=3000)
        except (LocatorNotFound, Exception):
            continue
        try:
            bs.settle(idle_timeout_ms=2000, stable_timeout_ms=800)
        except Exception:
            pass
        _close_extra_tabs(bs)
        try:
            new_url = page.url
            if new_url != base_url:
                p = urlsplit(new_url)
                if (_host(p.netloc) == base_site and route_template(new_url) != route_template(base_url)
                        and not is_destructive_url(p.path)):
                    add(new_url, name)
                bs.goto(base_url)              # put the page back for the next candidate
                if avoid_path and route_template(page.url).split("?")[0] == avoid_path:
                    note("clicking led to the login page - stopped click discovery on this page")
                    break
            else:
                after = capture_snapshot(page)  # same URL: did a menu/drawer reveal new links?
                for link in discover_links(after.data, base_url):
                    add(link["url"], link["name"] or name)
                page.keyboard.press("Escape")
        except Exception:
            try:
                bs.goto(base_url)
            except Exception:
                break
    if page.url != base_url:
        try:
            bs.goto(base_url)
        except Exception:
            pass
    return found