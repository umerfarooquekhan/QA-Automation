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
            tmp = self._path.with_suffix(".tmp")
            tmp.write_bytes(data)
            _replace(tmp, self._path)
            self.frames += 1
            if self.frames == 1 or self.frames % 20 == 0:
                md = params.get("metadata") or {}
                meta_path(self.key).write_text(json.dumps({
                    "width": md.get("deviceWidth"), "height": md.get("deviceHeight"), "url": self._url(),
                    "updated": time.time()}))
        except Exception:
            pass

    def _url(self) -> str:
        try:
            return self.page.url
        except Exception:
            return ""

    def stop(self) -> None:
        if self.cdp is None:
            return
        try:
            self.cdp.send("Page.stopScreencast")
            self.cdp.detach()
        except Exception:
            pass
        self.cdp = None
        self._clear()                # the slot is idle now: show no picture rather than an old one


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
