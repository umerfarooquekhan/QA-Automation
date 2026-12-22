"""core/browser.py - Playwright session (sync API).

BrowserSession owns browser + context + one page. Use as a context manager:

    with BrowserSession(headless=True) as bs:
        bs.goto("https://example.com")
        page = bs.page

settle() waits for the page to be "quiet" before we read the DOM:
load state -> best-effort network idle -> DOM size stable.
save_state() stores cookies/localStorage so a logged-in session can be reused.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

from playwright.sync_api import Browser, BrowserContext, Page, Playwright, sync_playwright
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from core import netguard


# HTTP/3 (QUIC) runs over UDP, which many office / ISP networks drop or break (net::ERR_QUIC_PROTOCOL_ERROR).
# Chrome normally falls back by itself; an automated Chromium can fail instead. HTTP/1.1 and HTTP/2 work everywhere.
LAUNCH_ARGS = ["--disable-quic"]
# network hiccups worth one more try (not "site does not exist" or "connection refused")
_TRANSIENT_NET = ("ERR_QUIC_PROTOCOL_ERROR", "ERR_CONNECTION_RESET", "ERR_CONNECTION_CLOSED", "ERR_NETWORK_CHANGED",
                  "ERR_HTTP2_PROTOCOL_ERROR", "ERR_EMPTY_RESPONSE", "ERR_TIMED_OUT")


def launch_chromium(pw: Playwright, *, headless: bool = True, slow_mo: int = 0) -> Browser:
    """The ONLY way the agent starts a browser. While the network guard is on (core/netguard.py) the browser
    runs behind its filtering proxy and can not reach localhost or internal addresses."""
    return pw.chromium.launch(headless=headless, slow_mo=slow_mo, args=LAUNCH_ARGS, **netguard.launch_options())


class BrowserSession:
    def __init__(
        self,
        *,
        headless: bool = True,
        storage_state: Optional[str] = None,
        viewport: tuple[int, int] = (1366, 768),
        slow_mo_ms: int = 0,
    ) -> None:
        self.headless = headless
        self.storage_state = storage_state
        self.viewport = viewport
        self.slow_mo_ms = slow_mo_ms
        self._pw: Optional[Playwright] = None
        self._browser: Optional[Browser] = None
        self._context: Optional[BrowserContext] = None
        self._page: Optional[Page] = None

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> "BrowserSession":
        self._pw = sync_playwright().start()
        self._browser = launch_chromium(self._pw, headless=self.headless, slow_mo=self.slow_mo_ms)
        self._context = self._browser.new_context(
            viewport={"width": self.viewport[0], "height": self.viewport[1]},
            storage_state=self.storage_state,
        )
        self._page = self._context.new_page()
        self._page.on("dialog", lambda d: d.dismiss())  # alert/confirm: always cancel
        return self

    def close(self) -> None:
        for obj in (self._context, self._browser):
            try:
                if obj:
                    obj.close()
            except Exception:
                pass
        try:
            if self._pw:
                self._pw.stop()
        except Exception:
            pass
        self._context = self._browser = self._pw = self._page = None

    def __enter__(self) -> "BrowserSession":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.close()

    # -- accessors ---------------------------------------------------------
    @property
    def page(self) -> Page:
        if self._page is None:
            raise RuntimeError("BrowserSession not started")
        return self._page

    @property
    def context(self) -> BrowserContext:
        if self._context is None:
            raise RuntimeError("BrowserSession not started")
        return self._context

    # -- navigation --------------------------------------------------------
    def goto(self, url: str, *, timeout_ms: int = 30000) -> None:
        """Open a page. Slow servers and pages with endless background requests (chat, ads, analytics) can keep
        the browser from ever reporting the page ready: a page that already shows content is used as it is,
        an empty one gets one more, longer try. A server that never answers still raises TimeoutError."""
        before = self.page.url
        try:
            try:
                self.page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            except PlaywrightError as exc:
                if "ERR_ABORTED" in str(exc) and not isinstance(exc, PlaywrightTimeoutError):
                    # the page sent the browser on (a script or meta redirect) before the first load finished,
                    # or the server refused a link that works only once: whatever is shown now is the page
                    try:
                        self.page.wait_for_load_state("domcontentloaded", timeout=5000)
                    except PlaywrightError:
                        pass
                    if self.page.url != before and self._has_content():   # not the page we were already on
                        self.settle()
                        return
                    raise
                if isinstance(exc, PlaywrightTimeoutError) or not any(e in str(exc) for e in _TRANSIENT_NET):
                    raise
                self.page.wait_for_timeout(1500)          # a network hiccup: one more try
                self.page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        except PlaywrightTimeoutError:
            if not self._has_content():
                self.page.goto(url, wait_until="commit", timeout=timeout_ms * 2)
                try:
                    self.page.wait_for_function(
                        "() => !!document.body && document.body.innerText.trim().length > 20", timeout=timeout_ms)
                except PlaywrightTimeoutError:
                    pass
        self.settle()

    def _has_content(self) -> bool:
        try:
            return self.page.url not in ("", "about:blank") and bool(self.page.evaluate(
                "() => !!document.body && document.body.innerText.trim().length > 20"))
        except Exception:
            return False

    def settle(self, *, idle_timeout_ms: int = 8000, stable_timeout_ms: int = 2500) -> None:
        """Wait until the page has (probably) finished rendering. Never raises."""
        page = self.page
        try:
            page.wait_for_load_state("load", timeout=idle_timeout_ms)
        except PlaywrightTimeoutError:
            pass
        try:
            # Many apps keep connections open forever, so this is best-effort.
            page.wait_for_load_state("networkidle", timeout=idle_timeout_ms)
        except PlaywrightTimeoutError:
            pass

        deadline = time.monotonic() + stable_timeout_ms / 1000
        last = -1
        stable_hits = 0
        while time.monotonic() < deadline:
            try:
                size = page.evaluate("document.getElementsByTagName('*').length")
            except Exception:
                break  # page is navigating; give up waiting
            stable_hits = stable_hits + 1 if size == last else 0
            if stable_hits >= 2:
                break
            last = size
            page.wait_for_timeout(300)

    def save_state(self, path: str | Path) -> str:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.context.storage_state(path=str(path))
        return str(path)