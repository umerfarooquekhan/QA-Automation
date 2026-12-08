"""executor/locate.py - live element lookup for replay (core/locators.resolve + the 'nth' duplicate index)."""
from __future__ import annotations

from typing import Any

from playwright.sync_api import Locator, Page

from core.locators import LocatorNotFound, resolve


def live_locator(page: Page, loc: dict[str, Any], *, timeout_ms: int = 5000) -> Locator:
    try:
        return resolve(page, loc, timeout_ms=timeout_ms)
    except LocatorNotFound:
        nth = loc.get("nth")
        if nth is None:
            raise
        # several controls share this role+name (e.g. 'Add to cart' per product): pick by position
        for cand in (
            page.get_by_role(loc["role"], name=loc["name"], exact=True) if loc.get("role") and loc.get("name") else None,
            page.get_by_placeholder(loc["placeholder"], exact=True) if loc.get("placeholder") else None,
            page.get_by_label(loc["label"], exact=True) if loc.get("label") else None,
        ):
            try:
                if cand is not None and cand.count() > nth:
                    return cand.nth(nth)
            except Exception:
                pass
        raise
