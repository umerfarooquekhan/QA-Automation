"""core/locators.py - turn a snapshot "locator" dict into a live Playwright Locator.

Candidates are tried in a fixed order (most stable first) and the first one that
matches EXACTLY one element wins:
    testid -> role+name -> label -> placeholder -> id -> name attribute -> css path
Used by login now and by the test runner (Phase 2) later.
"""
from __future__ import annotations

import time
from typing import Any

from playwright.sync_api import Locator, Page

TESTID_ATTRS = ("data-testid", "data-test", "data-qa", "data-cy", "data-test-id")


class LocatorNotFound(RuntimeError):
    pass


def _attr_sel(attr: str, value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'[{attr}="{escaped}"]'


def candidates(page: Page, loc: dict[str, Any]) -> list[tuple[str, Locator]]:
    out: list[tuple[str, Locator]] = []
    if loc.get("testid"):
        out.append(("testid", page.locator(", ".join(_attr_sel(a, loc["testid"]) for a in TESTID_ATTRS))))
    if loc.get("role") and loc.get("name"):
        out.append(("role", page.get_by_role(loc["role"], name=loc["name"], exact=True)))
    if loc.get("label"):
        out.append(("label", page.get_by_label(loc["label"], exact=True)))
    if loc.get("placeholder"):
        out.append(("placeholder", page.get_by_placeholder(loc["placeholder"], exact=True)))
    if loc.get("id"):
        out.append(("id", page.locator(_attr_sel("id", loc["id"]))))
    if loc.get("name_attr"):
        out.append(("name", page.locator(_attr_sel("name", loc["name_attr"]))))
    if loc.get("css"):
        out.append(("css", page.locator(loc["css"])))
    return out


def resolve(page: Page, loc: dict[str, Any], *, timeout_ms: int = 5000) -> Locator:
    """Return a Locator that matches exactly one element, or raise LocatorNotFound."""
    deadline = time.monotonic() + timeout_ms / 1000
    while True:
        for _kind, candidate in candidates(page, loc):
            try:
                if candidate.count() == 1:
                    return candidate
            except Exception:
                pass  # page may be mid-navigation; retry
        if time.monotonic() >= deadline:
            raise LocatorNotFound(f"no unique element for locator {loc}")
        page.wait_for_timeout(250)