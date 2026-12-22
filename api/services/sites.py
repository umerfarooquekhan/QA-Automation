"""api/services/sites.py - a workspace may only test a site it has shown to be its own.

"Production is blocked" used to be a word the user picked from a list, so anyone could point the agent - which
logs in, fills forms and clicks buttons - at any website on the internet. Now a site has to be confirmed once
per workspace, the way search consoles do it. The owner puts a short code on the site, either

    a file   https://<site>/.well-known/proofrun-verify.txt   that contains the code, or
    a tag    <meta name="proofrun-verify" content="<code>">   on the start page

and we fetch it. Only somebody who can change the site can do that.

Public practice sites that exist for trying test tools (DEMO_HOSTS in .env) need no confirmation, so a new
user can still try the product in a minute.

  verified_sites  {workspace_id, host, method, verified_at}   - unique per (workspace_id, host)
"""
from __future__ import annotations

import hashlib
import hmac
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Iterable, Optional
from urllib.parse import urlsplit

from pymongo import ASCENDING
from pymongo.database import Database

from core import netguard

WELL_KNOWN = "/.well-known/proofrun-verify.txt"
META_NAME = "proofrun-verify"
MAX_BYTES = 512 * 1024
_META_RE = re.compile(r"<meta\b[^>]*>", re.I)
_ATTR_RE = re.compile(r"""([\w:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""")


def ensure_indexes(db: Database) -> None:
    db["verified_sites"].create_index([("workspace_id", ASCENDING), ("host", ASCENDING)], unique=True)


def site_host(url: str) -> str:
    """The name a site is confirmed under: lower case, without 'www.' and without the port."""
    host = (urlsplit(url or "").hostname or "").lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def is_demo(host: str, demo_hosts: Iterable[str]) -> bool:
    return host in {h.strip().lower().removeprefix("www.") for h in demo_hosts if h.strip()}


def site_code(secret: str, workspace_id: str, host: str) -> str:
    """The code this workspace puts on this site. It is derived from the server's secret key, so it does not
    have to be stored, can not be guessed, and is different for every workspace and every site."""
    mac = hmac.new((secret or "proofrun").encode(), f"{workspace_id}|{host}".encode(), hashlib.sha256).hexdigest()
    return f"proofrun-{mac[:32]}"


def is_verified(db: Database, workspace_id: str, host: str) -> bool:
    return db["verified_sites"].count_documents({"workspace_id": workspace_id, "host": host}) > 0


def mark_verified(db: Database, workspace_id: str, host: str, method: str) -> None:
    db["verified_sites"].update_one({"workspace_id": workspace_id, "host": host},
                                    {"$set": {"method": method, "verified_at": datetime.now(timezone.utc)}}, upsert=True)


def _fetch(url: str) -> Optional[str]:
    """The text at url, or None. Goes through the network guard's proxy when the guard is on, so the check can
    not be used to read an internal address either (redirects included)."""
    proxy = (netguard.launch_options().get("proxy") or {}).get("server")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy} if proxy else {}))
    req = urllib.request.Request(url, headers={"User-Agent": "Proofrun-site-check/1.0", "Accept": "text/html,text/plain,*/*"})
    try:
        with opener.open(req, timeout=15) as resp:
            if resp.status != 200:
                return None
            return resp.read(MAX_BYTES).decode("utf-8", "replace")
    except (urllib.error.URLError, OSError, ValueError):
        return None


def _meta_codes(html: str) -> list[str]:
    out = []
    for tag in _META_RE.findall(html or ""):
        attrs = {m.group(1).lower(): (m.group(2) or m.group(3) or m.group(4) or "") for m in _ATTR_RE.finditer(tag)}
        if attrs.get("name", "").strip().lower() == META_NAME:
            out.append(attrs.get("content", "").strip())
    return out


def check_ownership(url: str, code: str) -> Optional[str]:
    """How the code was found on the site ("file" / "meta"), or None when it is not there."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc or netguard.url_problem(url):
        return None
    origin = f"{parts.scheme}://{parts.netloc}"
    text = _fetch(origin + WELL_KNOWN)
    if text is not None and code in {line.strip() for line in text.splitlines()}:
        return "file"
    for page in dict.fromkeys([url, origin + "/"]):
        html = _fetch(page)
        if html is not None and code in _meta_codes(html):
            return "meta"
    return None
