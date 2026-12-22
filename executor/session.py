"""executor/session.py - one fresh browser per test, with video + Playwright trace as evidence.

ExecSession extends Phase 1's BrowserSession (same settle/goto/save_state, so core/login.login works with it)
and only adds video recording. Tracing is started on the context by the runner.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from playwright.sync_api import Browser, sync_playwright

from core.browser import BrowserSession, launch_chromium
from executor.state import track

# A page is still loading while it shows a spinner / skeleton / busy region, or has almost no text yet.
# Checked after the normal settle, so slow pages (an app shell that loads its data later) are not judged
# half-drawn. Generic: class names and ARIA only, nothing site-specific.
_LOADING_JS = r"""
() => {
  if (!document.body) return true;
  const vis = (el) => { const cs = getComputedStyle(el); if (cs.display === 'none' || cs.visibility === 'hidden' || cs.opacity === '0') return false;
                        const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  if ((document.body.innerText || '').trim().length < 20) return true;
  // whole class words only: "oxd-loading-spinner", "page_loader" yes; "uploader", "lazyloading" no
  const WORD = /(^|[-_])(spinner|loader|loading|skeleton)($|[-_])/i;
  const sel = '[aria-busy="true"],[role=progressbar],[class*="spinner" i],[class*="loader" i],[class*="loading" i],[class*="skeleton" i]';
  for (const el of document.querySelectorAll(sel)) {
    const byClass = (el.getAttribute('class') || '').split(/\s+/).some(c => WORD.test(c));
    if ((byClass || el.matches('[aria-busy="true"],[role=progressbar]')) && vis(el)) return true;
  }
  return false;
}
"""


class ExecSession(BrowserSession):
    def __init__(self, *, video_dir: Optional[Path] = None, idle_ms: int = 2500,
                 browser: Optional[Browser] = None, never_click: Optional[list[str]] = None, **kw) -> None:
        super().__init__(**kw)
        self.never_click = list(never_click or [])     # dialogs that name one of these are cancelled
        self.video_dir = video_dir
        self.idle_ms = idle_ms
        self.shared_browser = browser        # given: only a new context is opened (fast); closing keeps the browser

    def settle(self, *, idle_timeout_ms: int = 8000, stable_timeout_ms: int = 2500) -> None:
        """Same as Phase 1 but with shorter waits: many sites never become 'network idle' (analytics,
        long polling), and waiting the full 8 s after every click made each test very slow."""
        super().settle(idle_timeout_ms=min(idle_timeout_ms, self.idle_ms), stable_timeout_ms=min(stable_timeout_ms, 1500))
        self.wait_loaded()

    def wait_loaded(self, *, timeout_ms: int = 8000) -> None:
        """Extra wait only while the page still looks like it is loading. Never raises."""
        page = self.page
        waited = 0
        while waited < timeout_ms:
            try:
                if not page.evaluate(_LOADING_JS):
                    return
            except Exception:
                pass                     # navigating: try again shortly
            page.wait_for_timeout(250)
            waited += 250

    def start(self) -> "ExecSession":
        if self.shared_browser is not None:
            self._browser = self.shared_browser
        else:
            self._pw = sync_playwright().start()
            self._browser = launch_chromium(self._pw, headless=self.headless, slow_mo=self.slow_mo_ms)
        opts = {"viewport": {"width": self.viewport[0], "height": self.viewport[1]}, "storage_state": self.storage_state}
        if self.video_dir:
            opts["record_video_dir"] = str(self.video_dir)
            # a smaller video is enough to watch a test and is much cheaper to encode: at full size, with
            # several browsers at once, saving the video took minutes after the test itself had ended
            w = min(960, self.viewport[0])
            opts["record_video_size"] = {"width": w, "height": round(w * self.viewport[1] / self.viewport[0])}
        self._context = self._browser.new_context(**opts)
        track(self._context, self.never_click)      # also answers alert / confirm dialogs (see executor/state.track)
        self._page = self._context.new_page()
        return self

    def close(self) -> None:
        if self.shared_browser is None:
            return super().close()
        try:
            if self._context:
                self._context.close()
        except Exception:
            pass
        self._context = self._page = self._browser = None
