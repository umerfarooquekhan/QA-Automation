"""core/netguard.py - the agent's browser must not be usable to look inside our own network (SSRF).

A user gives a URL and the server opens it in a browser whose screen the user watches. Without a guard the
URL could be http://localhost:8000, an internal admin panel or the cloud metadata address 169.254.169.254.

Two layers, both from the same rule (the host must resolve to public internet addresses only):
  url_problem(url)   checked by the API before a run is accepted (a clear message for the user)
  launch_options()   every browser is started behind a small filtering proxy: each connection it makes
                     (the page, redirects, iframes, scripts, websockets) is checked, so a public page that
                     redirects to or embeds an internal address is stopped too

The guard is on in the service processes (the API and the worker call activate()). Command line scripts and
the local demo site are not affected. ALLOW_PRIVATE_TARGETS=1 turns it off (a self-hosted install that tests
apps on its own network); with AUTH_REQUIRED=0 (one local workspace, no accounts) it is off by default.

The proxy connects to the very address it checked, so a DNS name that answers differently a moment later
(DNS rebinding) does not get through either.
"""
from __future__ import annotations

import ipaddress
import os
import socket
import threading
import time
from typing import Any, Optional
from urllib.parse import urlsplit

_ON = {"1", "true", "yes", "on"}
_OFF = {"0", "false", "no", "off"}
_active = False
_cache: dict[str, tuple[float, Optional[str]]] = {}
_cache_lock = threading.Lock()
CACHE_SECONDS = 60
PRIVATE_MESSAGE = ("this address is on a private network (localhost or an internal address). "
                   "Only sites that are reachable from the internet can be opened")


def activate() -> None:
    """Called by the API and the worker: from now on private addresses are refused (unless allowed by .env)."""
    global _active
    _active = True


def private_targets_allowed() -> bool:
    v = (os.getenv("ALLOW_PRIVATE_TARGETS") or "").strip().lower()
    if v in _ON:
        return True
    if v in _OFF:
        return False
    return (os.getenv("AUTH_REQUIRED") or "1").strip().lower() not in _ON     # auto: only without accounts


def blocking() -> bool:
    return _active and not private_targets_allowed()


def _is_public(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    mapped = getattr(addr, "ipv4_mapped", None)
    if mapped is not None:
        addr = mapped
    return bool(addr.is_global) and not addr.is_multicast


def _resolve(host: str) -> list[str]:
    return sorted({info[4][0] for info in socket.getaddrinfo(host, None)})


def host_problem(host: Optional[str], *, unknown_is_problem: bool = True) -> Optional[str]:
    """None when every address of the host is a public one; else the reason in plain words."""
    host = (host or "").strip().strip("[]").rstrip(".").lower()
    if not host:
        return "the address has no host name"
    problem = _lookup(host)
    if problem and problem != PRIVATE_MESSAGE and not unknown_is_problem:
        return None
    return problem


def _lookup(host: str) -> Optional[str]:
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(host)
        if hit and now - hit[0] < CACHE_SECONDS:
            return hit[1]
    try:
        addresses = _resolve(host)
    except (OSError, UnicodeError):
        addresses = []
    if not addresses:
        problem: Optional[str] = "this address could not be found. Check the spelling"
    elif all(_is_public(a) for a in addresses):
        problem = None
    else:
        problem = PRIVATE_MESSAGE
    with _cache_lock:
        if len(_cache) > 5000:
            _cache.clear()
        _cache[host] = (now, problem)
    return problem


def url_problem(url: str) -> Optional[str]:
    """Why this URL may not be opened by the agent, or None. Always None while the guard is off."""
    if not blocking():
        return None
    parts = urlsplit(url or "")
    if parts.scheme not in ("http", "https"):
        return "only http and https addresses can be opened"
    return host_problem(parts.hostname)


def same_site(url: str, base_url: str) -> bool:
    """True when url has exactly the origin of base_url (scheme, host and port), compared as parsed parts.
    A text prefix check is not enough: 'https://app.test.evil.com' starts with 'https://app.test'."""
    a, b = urlsplit(url or ""), urlsplit(base_url or "")
    if a.scheme not in ("http", "https") or not a.hostname:
        return False
    port = lambda p: p.port or (443 if p.scheme == "https" else 80)      # noqa: E731
    return (a.scheme, a.hostname.lower(), port(a)) == (b.scheme, (b.hostname or "").lower(), port(b))


_SHARED_ENDINGS = {"co", "com", "org", "net", "gov", "ac", "edu", "github", "gitlab", "herokuapp", "vercel", "netlify",
                   "pages", "web", "azurewebsites", "amazonaws", "cloudfront", "firebaseapp", "onrender", "fly"}


def same_site_family(url: str, base_url: str) -> bool:
    """Is url still the tested site? The same host, a sub-domain of it (app.shop.com / shop.com) or a sister
    sub-domain (app.shop.com / login.shop.com). Pages without a host (about:blank) count as the site."""
    a, b = (urlsplit(url or "").hostname or "").lower(), (urlsplit(base_url or "").hostname or "").lower()
    if not a or not b or a == b:
        return True
    if a.replace(".", "").isdigit() or b.replace(".", "").isdigit() or ":" in a or ":" in b:
        return False                                          # IP addresses: only the very same one
    if a.endswith("." + b) or b.endswith("." + a):
        return True
    pa, pb = a.split("."), b.split(".")
    # "shop.co.uk" and "evil.co.uk", or two apps on "herokuapp.com", share an ending without being one site
    n = 3 if len(pa) > 1 and pa[-2] in _SHARED_ENDINGS else 2
    return len(pa) > n and len(pb) > n and pa[-n:] == pb[-n:]


def launch_options() -> dict[str, Any]:
    """Extra options for chromium.launch(): while the guard is on, ALL traffic of the browser goes through
    the filtering proxy below (main page, redirects, iframes, scripts, service workers, websockets).

    A check on the page's requests inside Playwright is not enough: it is not asked again for a redirect,
    so a public page could answer "302 -> http://169.254.169.254/" and the browser would follow.
    "<-loopback>" makes Chromium send localhost / 127.0.0.1 through the proxy too (it bypasses it otherwise)."""
    if not blocking():
        return {}
    return {"proxy": {"server": f"http://127.0.0.1:{_proxy_port()}", "bypass": "<-loopback>"}}


# ---------------------------------------------------------------------------------------------------------
# The filtering proxy: a small forward proxy on 127.0.0.1, one per process. For every connection it resolves
# the host, refuses it unless ALL its addresses are public, and connects to the address it checked (so a name
# that resolves differently a moment later does not help). https and websockets are tunnelled (CONNECT);
# plain http is relayed one request per connection.
_proxy_lock = threading.Lock()
_proxy: Optional[tuple[int, Any]] = None        # (port, event loop)
MAX_HEAD = 64 * 1024


def _proxy_port() -> int:
    global _proxy
    with _proxy_lock:
        if _proxy is None:
            _proxy = _start_proxy()
        return _proxy[0]


def _start_proxy() -> tuple[int, Any]:
    import asyncio

    ready = threading.Event()
    box: dict[str, Any] = {}

    def run() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            server = loop.run_until_complete(asyncio.start_server(_serve, "127.0.0.1", 0, limit=MAX_HEAD))
            box["port"], box["loop"] = server.sockets[0].getsockname()[1], loop
        except Exception as exc:      # noqa: BLE001
            box["error"] = exc
        finally:
            ready.set()
        if "port" in box:
            loop.run_forever()

    threading.Thread(target=run, daemon=True, name="netguard-proxy").start()
    ready.wait(10)
    if "port" not in box:
        # no proxy = no guard: the browser must not start at all
        raise RuntimeError(f"the network guard could not start: {box.get('error', 'timeout')}")
    return box["port"], box["loop"]


async def _public_address(host: str, port: int) -> Optional[str]:
    """An address of the host to connect to, or None when the host is unknown or not purely public."""
    import asyncio
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host.strip("[]"), port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return None
    addresses = sorted({i[4][0] for i in infos}, key=lambda ip: (":" in ip, ip))     # IPv4 first
    if not addresses or not all(_is_public(a) for a in addresses):
        return None
    return addresses[0]


async def _pipe(reader: Any, writer: Any) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except Exception:      # noqa: BLE001 - either side went away
        pass
    finally:
        try:
            writer.close()
        except Exception:      # noqa: BLE001
            pass


async def _serve(reader: Any, writer: Any) -> None:
    import asyncio
    upstream = None
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
        first, *header_lines = head.decode("latin-1").split("\r\n")
        method, target, version = first.split(" ", 2)
        if method.upper() == "CONNECT":
            host, _, port_s = target.rpartition(":")
            port = int(port_s)
            address = await _public_address(host, port)
            if address is None:
                writer.write(b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n")
                await writer.drain()
                return
            up_reader, upstream = await asyncio.wait_for(asyncio.open_connection(address, port), 30)
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            await writer.drain()
        else:
            parts = urlsplit(target)
            if parts.scheme != "http" or not parts.hostname:
                return
            port = parts.port or 80
            address = await _public_address(parts.hostname, port)
            if address is None:
                return                                    # closed without an answer: the browser reports a failed load
            up_reader, upstream = await asyncio.wait_for(asyncio.open_connection(address, port), 30)
            path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
            keep = [h for h in header_lines if h and h.split(":", 1)[0].strip().lower()
                    not in ("proxy-connection", "connection", "keep-alive", "proxy-authorization")]
            upstream.write(("\r\n".join([f"{method} {path} {version}", *keep, "Connection: close"]) + "\r\n\r\n")
                           .encode("latin-1"))
            await upstream.drain()
        to_server = asyncio.ensure_future(_pipe(reader, upstream))
        await _pipe(up_reader, writer)                    # until the server is done
        to_server.cancel()
    except Exception:      # noqa: BLE001 - a broken request is simply dropped
        pass
    finally:
        for w in (upstream, writer):
            try:
                if w is not None:
                    w.close()
            except Exception:      # noqa: BLE001
                pass
