"""api/services/gate.py - ApiHumanGate: Phase 1's PollingHumanGate, driven from the UI.

While a human step (OTP / captcha / bot check) is open, the run document carries `human`
and status `waiting_human`; a screenshot of the page is saved for the Live run screen.
The wait ends when one of these happens:
  the page no longer shows the blocker      -> True  ("done", the agent noticed by itself)
  UI "I have done it, continue"              -> True  ("continued", also covers a false alarm)
  UI "Skip this page"                        -> False ("skipped": the crawler marks the page blocked)
  UI "Stop run"                              -> False ("stopped")
  timeout                                    -> False ("timeout")
"""
from __future__ import annotations

import threading
import time
from urllib.parse import urlsplit
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from bson import ObjectId

from core.blockers import Blocker
from core.human_gate import BLOCKS_AUTOMATION, PollingHumanGate
from api.services.events import EventLog


# A bot check (Cloudflare challenge page) that a person cannot get through: the site refuses automated browsers,
# whoever clicks. A real check passes within seconds of the click; one that keeps restarting does not.
BOT_CHECK_RELOADS = 3          # the challenge page reloaded itself this often while we waited
BOT_CHECK_GIVE_UP_S = 120      # or is still there after this long
# Nobody is at the screen: after this many human steps in a row that ran into the timeout, the job stops asking.
# Without it a plan of 100 tests on a site with a captcha waits 100 x 10 minutes and holds a worker slot all day.
UNANSWERED_MAX = 2


class ApiHumanGate(PollingHumanGate):
    def __init__(self, runs_coll, run_id: str, events: EventLog, *, screenshot_path: Optional[Path] = None,
                 timeout_s: float = 600, poll_s: float = 1.0, requires_visible_browser: bool = True,
                 on_poll: Optional[Callable[[Any], None]] = None,
                 live_key_fn: Optional[Callable[[], Optional[str]]] = None) -> None:
        super().__init__(timeout_s=timeout_s, poll_s=poll_s, requires_visible_browser=requires_visible_browser,
                         notify=lambda m: events.emit("log", message=m))
        self.runs, self.run_id, self.events = runs_coll, run_id, events
        self.screenshot_path = screenshot_path
        self.on_poll = on_poll      # e.g. perform clicks/typing sent from the live view in the web app
        self.live_key_fn = live_key_fn   # which live browser picture belongs to the page that needs the person
        self._one_at_a_time = threading.Lock()   # tests run in parallel: one human step is shown at a time
        self.blocked_hosts: set[str] = set()     # sites found to refuse automated browsers: never ask again
        self.last_result: Optional[str] = None
        self.bot_check_reloads, self.bot_check_give_up_s = BOT_CHECK_RELOADS, BOT_CHECK_GIVE_UP_S
        self.unanswered = 0                      # human steps in a row that nobody answered in time
        self.unanswered_max = UNANSWERED_MAX

    def _control(self) -> dict:
        doc = self.runs.find_one({"_id": ObjectId(self.run_id)}, {"control": 1}) or {}
        return doc.get("control") or {}

    def _screenshot(self, page) -> bool:
        if not self.screenshot_path:
            return False
        try:
            self.screenshot_path.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(self.screenshot_path))
            return True
        except Exception:
            return False

    def wait(self, page, blocker: Blocker, check: Callable[[], Optional[Blocker]]) -> bool:
        self.last_result = None
        host = urlsplit(blocker.url or "").netloc
        if blocker.kind == "cloudflare" and host in self.blocked_hosts:
            self.last_result = "blocked_by_site"           # already known: do not make a person try again
            return False
        if self.unanswered >= self.unanswered_max:
            self.last_result = "nobody_there"              # asked twice, nobody came: do not wait again
            return False
        if not self._one_at_a_time.acquire(blocking=False):
            self._one_at_a_time.acquire()        # another test is being helped: wait for it to finish
            try:
                if check() is None:              # solved meanwhile (often by that same help: one login, one session)
                    self._one_at_a_time.release()
                    return True
            except Exception:
                pass
        try:
            if self.unanswered >= self.unanswered_max:     # decided while this test waited for its turn
                self.last_result = "nobody_there"
                return False
            ok = self._wait(page, blocker, check)
            if self.last_result == "timeout":
                self.unanswered += 1
                if self.unanswered >= self.unanswered_max:
                    self.events.emit("log", level="error", message=(
                        f"Nobody answered the last {self.unanswered} human steps (captcha / code / bot check). "
                        "The remaining ones are skipped without waiting. Run it again when someone can help in the live view."))
            elif self.last_result in ("done", "continued", "skipped"):
                self.unanswered = 0                        # somebody is there
            return ok
        finally:
            self._one_at_a_time.release()

    def _wait(self, page, blocker: Blocker, check: Callable[[], Optional[Blocker]]) -> bool:
        since = datetime.now(timezone.utc)
        has_shot = self._screenshot(page)
        human = {"kind": blocker.kind, "url": blocker.url, "message": blocker.message,
                 "since": since, "timeout_s": int(self.timeout_s)}
        if self.live_key_fn:
            human["live_key"] = self.live_key_fn()
        update = {"$set": {"status": "waiting_human", "human": human, "updated_at": since},
                  "$unset": {"control.human_action": ""}, "$inc": {"human_handoffs": 1}}
        if has_shot:
            update["$set"]["screenshot"] = str(self.screenshot_path)
        self.runs.update_one({"_id": ObjectId(self.run_id)}, update)
        self.events.emit("human_needed", **{**human, "since": since.isoformat()}, has_screenshot=has_shot)
        if self.on_wait:
            self.on_wait(blocker, page)

        result, ok = "timeout", False
        start = time.monotonic()
        deadline = start + self.timeout_s
        reloads = [0]

        def on_nav(frame) -> None:
            try:
                if frame == page.main_frame:
                    reloads[0] += 1
            except Exception:
                pass

        watch = blocker.kind == "cloudflare"
        if watch:
            try:
                page.on("framenavigated", on_nav)
            except Exception:
                watch = False
        try:
            while time.monotonic() < deadline:
                control = self._control()
                if control.get("stop"):
                    result, ok = "stopped", False
                    break
                action = control.get("human_action")
                if action == "continue":
                    result, ok = "continued", True
                    break
                if action == "skip":
                    result, ok = "skipped", False
                    break
                if self.on_poll:
                    try:
                        self.on_poll(page)
                    except Exception:
                        pass
                try:
                    if check() is None:
                        result, ok = "done", True
                        break
                except Exception:
                    pass  # page is navigating right now; look again next poll
                if watch and (reloads[0] >= self.bot_check_reloads or time.monotonic() - start >= self.bot_check_give_up_s):
                    result, ok = "blocked_by_site", False
                    self.blocked_hosts.add(urlsplit(blocker.url or "").netloc)
                    self.events.emit("log", message=BLOCKS_AUTOMATION, level="error")
                    break
                page.wait_for_timeout(int(self.poll_s * 1000 if not self.on_poll else 300))
        finally:
            if watch:
                try:
                    page.remove_listener("framenavigated", on_nav)
                except Exception:
                    pass
            self.last_result = result
            stopping = bool(self._control().get("stop"))
            self.runs.update_one({"_id": ObjectId(self.run_id)}, {
                "$set": {"status": "stopping" if stopping else "running", "updated_at": datetime.now(timezone.utc)},
                "$unset": {"human": "", "control.human_action": ""}})
            self.events.emit("human_resolved", result=result, kind=blocker.kind, url=blocker.url)
        return ok
