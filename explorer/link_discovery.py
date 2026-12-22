"""explorer/link_discovery.py - which links on a page may the crawler follow?

Kept: same-site http(s) links with a real href.
Dropped: other sites, mailto/tel/javascript, downloads (pdf, zip, images, ...), links to the
page itself, and links whose visit itself changes something (logout/delete ... by label or by URL).
Money words (Transfer Funds, Pay Bills) only open a form: the crawler opens it, it never submits it.
Order: nav/sidebar links first (the important pages), footer last.
Menu items WITHOUT an href (JS-only navigation) are not followed yet - known limitation.
"""
from __future__ import annotations

from typing import Sequence
from urllib.parse import urlsplit

from explorer.fingerprint import route_template, strip_session
from explorer.safety import is_destructive_link, is_destructive_url, never_click_reason

_SKIP_EXT = {
    ".pdf", ".zip", ".rar", ".7z", ".tar", ".gz", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico",
    ".mp3", ".mp4", ".mov", ".avi", ".csv", ".xls", ".xlsx", ".doc", ".docx", ".ppt", ".pptx", ".exe", ".dmg", ".apk",
    # machine files, not pages: data / API descriptions / certificates
    ".xml", ".json", ".yaml", ".yml", ".wsdl", ".wadl", ".xsd", ".txt", ".pfx", ".p12", ".cer", ".crt", ".pem", ".jar", ".war",
}
_REGION_RANK = {"nav": 0, "aside": 1, "header": 2, "main": 3, None: 3, "footer": 5}


def _host(netloc: str) -> str:
    h = netloc.lower()
    for suffix in (":80", ":443"):
        if h.endswith(suffix):
            h = h[: -len(suffix)]
    return h[4:] if h.startswith("www.") else h


def discover_links(data: dict, base_url: str, never_click: Sequence[str] = ()) -> list[dict]:
    """data: PageSnapshot.data. Returns [{"url", "name", "region"}], de-duplicated, best first.
    never_click: the user's own words for this site; a link with such a label is not followed either."""
    base = urlsplit(base_url)
    base_route = route_template(base_url)
    seen: set[str] = set()
    out: list[dict] = []
    for e in data.get("elements", []):
        href = e.get("href")
        if not href:
            continue
        href = strip_session(href)
        p = urlsplit(href)
        if p.scheme not in ("http", "https") or _host(p.netloc) != _host(base.netloc):
            continue
        if any(p.path.lower().endswith(ext) for ext in _SKIP_EXT):
            continue
        label = " ".join(filter(None, [e.get("name"), e.get("vlabel")]))      # vlabel: what an icon-only link shows
        if is_destructive_link(label) or is_destructive_url(p.path, p.query):
            continue
        if never_click and never_click_reason(label, list(never_click)):
            continue
        frag = p.fragment if p.fragment.startswith(("/", "!/")) else ""   # keep SPA hash routes only
        url = p._replace(fragment=frag).geturl()
        if url in seen or route_template(url) == base_route:
            continue
        seen.add(url)
        out.append({"url": url, "name": e.get("name"), "region": e.get("region")})
    out.sort(key=lambda d: _REGION_RANK.get(d["region"], 4))  # stable: keeps page order inside a region
    return out