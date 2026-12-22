"""api/services/live.py - the agent's browser, shown live inside the web app (no window on the computer).

Worker side
  Screencast(page, key)   Chromium streams JPEG frames of the page (CDP Page.startScreencast); the newest
                          frame is written to data/live/<key>.jpg (atomic replace).
  apply_inputs(page, ...) clicks / typing / keys / scrolling sent from the web app are queued in MongoDB
                          (live_inputs) and performed on the real page - used while a person does an
                          OTP / captcha step.
  live_session_class(key) a BrowserSession that streams itself; the worker swaps it into the crawler
                          for one run (explorer/crawler.py is not edited).
API side
  frame_path(key)         where the newest frame is.

Keys: "run-<run id>" for exploring, "exec-<execution id>-<slot>" for executing tests.
"""
from __future__ import annotations

import base64
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from config import DATA_DIR
from core.browser import BrowserSession

LIVE_DIR = DATA_DIR / "live"
KEY_RE = re.compile(r"^(run|exec)-[0-9a-f]{24}(-[0-9]{1,2})?$")
SPECIAL_KEYS = {"Enter", "Tab", "Backspace", "Delete", "Escape", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight",
                "Home", "End", "PageUp", "PageDown", "Space"}


def frame_path(key: str) -> Path:
    if not KEY_RE.match(key):
        raise ValueError("bad live key")
    return LIVE_DIR / f"{key}.jpg"


def meta_path(key: str) -> Path:
    return LIVE_DIR / f"{key}.json"


def _replace(src: Path, dst: Path, tries: int = 8) -> None:
    """os.replace that survives Windows: there it fails while the API is reading the old frame."""
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.015)


def read_frame(path: Path, tries: int = 5) -> Optional[bytes]:
    """Read the newest frame; None while the worker is replacing it (Windows locks the file for a moment)."""
    for i in range(tries):
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError:
            time.sleep(0.015)
    return None


class Screencast:
    def __init__(self, page: Any, key: str, *, max_width: int = 1280, quality: int = 60) -> None:
        self.page, self.key = page, key
        self.max_width, self.quality = max_width, quality
        self.cdp = None
        self.frames = 0
        self._path = frame_path(key)
        self._last_write = 0.0
        self._lock = threading.Lock()
        self._pending: Optional[tuple[bytes, dict]] = None
        self._timer: Optional[threading.Timer] = None
        self._stopped = False
        self._url_cached = ""

    def _clear(self) -> None:
        """Remove the last picture of this slot, so a new test never shows the page of the test before it."""
        for p in (self._path, meta_path(self.key)):
            try:
                p.unlink()
            except OSError:          # missing, or being read right now (Windows): a new frame replaces it soon
                pass

    def start(self) -> "Screencast":
        try:
            LIVE_DIR.mkdir(parents=True, exist_ok=True)
            self._clear()
            self.cdp = self.page.context.new_cdp_session(self.page)
            self.cdp.on("Page.screencastFrame", self._on_frame)
            self.cdp.send("Page.startScreencast", {"format": "jpeg", "quality": self.quality,
                                                   "maxWidth": self.max_width, "everyNthFrame": 1})
        except Exception:
            self.cdp = None        # live view is a convenience: never break a run because of it
        return self

    def _on_frame(self, params: dict) -> None:
        try:
            self.cdp.send("Page.screencastFrameAck", {"sessionId": params["sessionId"]})
        except Exception:
            pass
        try:
            data = base64.b64decode(params["data"])
        except Exception:
            return
        self._url_cached = self._url()
        # At most 5 pictures a second: the web app asks 4 times a second, and writing every frame of an animated
        # page cost CPU the tests needed. A held-back picture is still written shortly after, so the last state
        # of the page is never lost when it stops changing.
        with self._lock:
            self._pending = (data, params.get("metadata") or {})
            wait = 0.2 - (time.monotonic() - self._last_write)
            if wait > 0:
                if self._timer is None:
                    self._timer = threading.Timer(wait, self._flush)
                    self._timer.daemon = True
                    self._timer.start()
                return
        self._flush()

    def _flush_now(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
        self._flush()

    def _flush(self) -> None:
        with self._lock:
            self._timer = None
            pending, self._pending = self._pending, None
            if pending is None or self._stopped:
                return
            self._last_write = time.monotonic()
        data, md = pending
        try:
            tmp = self._path.with_suffix(".tmp")
            tmp.write_bytes(data)
            _replace(tmp, self._path)
            self.frames += 1
            if self.frames == 1 or self.frames % 20 == 0:
                meta_path(self.key).write_text(json.dumps({
                    "width": md.get("deviceWidth"), "height": md.get("deviceHeight"), "url": self._url_cached,
                    "updated": time.time()}))
        except Exception:
            pass

    def _url(self) -> str:
        try:
            return self.page.url
        except Exception:
            return ""

    def stop(self) -> None:
        with self._lock:
            pending = self._pending is not None
        if pending:
            self._flush_now()
        with self._lock:
            self._stopped = True
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
        if self.cdp is None:
            return
        try:
            self.cdp.send("Page.stopScreencast")
            self.cdp.detach()
        except Exception:
            pass
        self.cdp = None
        # the last picture stays while the test saves its evidence: it is this test's final page (the label
        # still names this test); the next test in this browser removes it when it starts


def apply_inputs(page: Any, coll: Any, key: str, *, limit: int = 50) -> int:
    """Perform queued inputs from the web app on the real page. x/y are 0..1 of the picture."""
    done = 0
    for doc in coll.find({"live_key": key, "done": False}).sort("_id", 1).limit(limit):   # _id = arrival order
        try:
            vp = page.viewport_size or {"width": 1366, "height": 768}
            t = doc.get("type")
            if t == "click":
                page.mouse.click(float(doc["x"]) * vp["width"], float(doc["y"]) * vp["height"])
            elif t == "type":
                page.keyboard.type(str(doc.get("text") or "")[:500])
            elif t == "key" and doc.get("key") in SPECIAL_KEYS:
                page.keyboard.press(doc["key"])
            elif t == "scroll":
                page.mouse.wheel(0, max(-3000, min(3000, float(doc.get("dy") or 0))))
        except Exception:
            pass
        coll.update_one({"_id": doc["_id"]}, {"$set": {"done": True, "applied_at": datetime.now(timezone.utc)}})
        done += 1
    return done


def live_session_class(key: str) -> type:
    """A BrowserSession that streams its page to data/live/<key>.jpg for the whole session."""

    class LiveBrowserSession(BrowserSession):
        live_key = key                      # which live view this class streams to (one class per run)
        _cast: Optional[Screencast] = None

        def start(self):
            super().start()
            self._cast = Screencast(self.page, key).start()
            return self

        def close(self) -> None:
            if self._cast:
                self._cast.stop()
            super().close()

    return LiveBrowserSession
