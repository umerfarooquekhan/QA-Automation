"""explorer/fingerprint.py - "have we already seen this page?" identity.

page_key = route_template + "::" + dom_signature

route_template : URL with dynamic parts collapsed, so /users/1 and /users/2
                 are the same page type (numbers/uuids/hashes -> :id, :uuid, ...).
                 Query VALUES are dropped (names kept, tracking params removed);
                 SPA hash routes (#/path) are kept, plain anchors (#section) dropped.
dom_signature  : hash of the page's *controls* (buttons, inputs, selects, table
                 headers, dialogs). Headings, links and nav/header/footer are left
                 out on purpose: they carry data (user names, row links) and shared
                 chrome, which would make every detail page look different.
                 This separates states that share one URL (e.g. SPA with a modal open).
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, urlsplit

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
_NUM = re.compile(r"^\d+$")
_HEX = re.compile(r"^[0-9a-f]{12,}$", re.I)
_TOKEN = re.compile(r"^(?=.*\d)[A-Za-z0-9_-]{16,}$")   # long token containing a digit
_SLUG_ID = re.compile(r"^[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*-\d+$")  # my-post-123

_TRACKING_PREFIXES = ("utm_",)
_TRACKING_NAMES = {"fbclid", "gclid", "msclkid", "mc_cid", "mc_eid", "_ga", "_gl"}
_IGNORED_REGIONS = {"nav", "header", "footer", "floating"}


def _template_segment(seg: str) -> str:
    if not seg:
        return seg
    if _UUID.match(seg):
        return ":uuid"
    if _NUM.match(seg):
        return ":id"
    if _HEX.match(seg):
        return ":hash"
    if _SLUG_ID.match(seg):  # must run before _TOKEN: "my-first-post-12" also looks like a long token
        return ":slug-id"
    if _TOKEN.match(seg):
        return ":token"
    return seg.lower()


def _template_path(path: str) -> str:
    segs = [_template_segment(s) for s in path.split("/")]
    out = "/".join(segs).rstrip("/")
    return out or "/"


# Session ids some servers write into the address when a cookie is not set yet (Java ;jsessionid=, PHP PHPSESSID,
# ASP.NET cookieless /(S(...))/, ColdFusion CFID/CFTOKEN, osCommerce osCsid ...). They change on every visit, so
# the same page would look new each time and a test that checks such an address fails on the next run.
_SESSION_PATH_PARAM = re.compile(r";(jsessionid|phpsessid|sid|sessionid)=[^/?#;]*", re.I)
_SESSION_ASPNET = re.compile(r"/\([A-Za-z]\([A-Za-z0-9_-]{8,}\)\)", re.I)
_SESSION_QUERY_NAMES = {"jsessionid", "phpsessid", "sessionid", "session_id", "sessid", "cfid", "cftoken",
                        "oscsid", "zenid", "aspsessionid"}


def strip_session(url: str | None) -> str | None:
    """The address without the session id the server added: the same page on every visit."""
    if not url or not re.search(r"sess|sid|cfid|cftoken|zenid|/\([A-Za-z]\(", url, re.I):
        return url
    p = urlsplit(url)
    path = _SESSION_ASPNET.sub("", _SESSION_PATH_PARAM.sub("", p.path)) or "/"
    query = p.query
    if query:
        pairs = [kv for kv in query.split("&") if kv.split("=", 1)[0].lower() not in _SESSION_QUERY_NAMES]
        query = "&".join(pairs)
    return p._replace(path=path, query=query).geturl()


def route_template(url: str) -> str:
    p = urlsplit(strip_session(url) or "")
    host = p.netloc.lower()
    if (p.scheme == "http" and host.endswith(":80")) or (p.scheme == "https" and host.endswith(":443")):
        host = host.rsplit(":", 1)[0]

    out = host + _template_path(p.path)

    names = sorted(
        {
            k.lower()
            for k, _ in parse_qsl(p.query, keep_blank_values=True)
            if k.lower() not in _TRACKING_NAMES and not k.lower().startswith(_TRACKING_PREFIXES)
        }
    )
    if names:
        out += "?" + "&".join(names)

    frag = p.fragment
    if frag.startswith("!"):
        frag = frag[1:]
    if frag.startswith("/"):  # SPA hash route, not a plain anchor
        frag_path = _template_path(frag.split("?", 1)[0])
        if frag_path != "/":
            out += "#" + frag_path
    return out


def _norm(text: str | None) -> str:
    t = re.sub(r"\d+", "#", (text or "").lower())
    return re.sub(r"\s+", " ", t).strip()[:60]


def dom_signature(data: dict[str, Any]) -> str:
    items: set[str] = set()
    for e in data.get("elements", []):
        if e.get("role") == "link" or e.get("region") in _IGNORED_REGIONS:
            continue
        items.add(f"{e.get('role') or e.get('tag')}|{e.get('type') or ''}|{_norm(e.get('name'))}")
    for t in data.get("tables", []):
        items.add("table|" + "/".join(_norm(h) for h in t.get("headers", [])))
    for d in data.get("dialogs", []):
        items.add("dialog|" + _norm(d.get("name")))
    raw = "\n".join(sorted(items))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


@dataclass(frozen=True)
class Fingerprint:
    route: str
    signature: str

    @property
    def key(self) -> str:
        return f"{self.route}::{self.signature}"


def fingerprint_snapshot(snapshot: Any) -> Fingerprint:
    """snapshot: PageSnapshot or its .data dict. Uses the final URL (after redirects)."""
    data = snapshot.data if hasattr(snapshot, "data") else snapshot
    return Fingerprint(route=route_template(data["url"]), signature=dom_signature(data))