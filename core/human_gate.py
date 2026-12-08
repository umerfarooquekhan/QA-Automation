"""core/human_gate.py - "stop and wait for a human", behind a small interface.

Now      : PollingHumanGate prints a message and polls until the blocker is gone.
Step 7   : the Streamlit UI passes its own `notify` (to show a banner) - nothing else changes.
on_wait  : optional hook called once when the wait starts (used by tests to simulate the human).
The human acts directly in the visible browser window; the agent just keeps checking.
"""
from __future__ import annotations

import time
from typing import Callable, Optional

from playwright.sync_api import Page

from core.blockers import Blocker


# Shown when a bot check keeps refusing the test browser even after a person clicked it.
BLOCKS_AUTOMATION = ("This site blocks automated browsers (bot protection such as Cloudflare): a person cannot get "
                     "past it in the test browser. Ask the site owner to allowlist the testing tool (for example a "
                     "Cloudflare rule that skips the check for its IP address), or test a staging copy without bot "
                     "protection.")


def site_blocks_automation(gate: object) -> bool:
    return getattr(gate, "last_result", None) == "blocked_by_site"


class HumanHandoffError(RuntimeError):
    """A human step is needed but the browser is headless (nobody can act)."""


class PollingHumanGate:
    def __init__(
        self,
        *,
        timeout_s: float = 600,
        poll_s: float = 2.0,
        notify: Callable[[str], None] = print,
        on_wait: Optional[Callable[[Blocker, Page], None]] = None,
        requires_visible_browser: bool = True,
    ) -> None:
        self.timeout_s = timeout_s
        self.poll_s = poll_s
        self.notify = notify
        self.on_wait = on_wait
        self.requires_visible_browser = requires_visible_browser

    def wait(self, page: Page, blocker: Blocker, check: Callable[[], Optional[Blocker]]) -> bool:
        """Block until check() reports no blocker. Returns False on timeout."""
        self.notify(f"[HUMAN NEEDED - {blocker.kind}] {blocker.message}")
        if self.on_wait:
            self.on_wait(blocker, page)
        deadline = time.monotonic() + self.timeout_s
        while time.monotonic() < deadline:
            page.wait_for_timeout(int(self.poll_s * 1000))
            try:
                still = check()
            except Exception:
                continue  # page is navigating right now; look again next poll
            if still is None:
                self.notify("[HUMAN STEP DONE] continuing...")
                return True
        self.notify(f"[HUMAN STEP TIMED OUT after {int(self.timeout_s)}s]")
        return False