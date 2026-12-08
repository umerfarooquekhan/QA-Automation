"""explorer/safety.py - things the agent must never click or generate steps for.

Used by the test case generator now and by the crawler (Step 6) later.
"""
from __future__ import annotations

import re

DESTRUCTIVE_RE = re.compile(
    r"\b(delete|remove|destroy|erase|reset|deactivate|disable account|cancel subscription|sign ?off|log ?off|"
    r"unsubscribe|log ?out|sign ?out|purchase|buy now|place order|confirm order|checkout|"
    # "Pay" / "Pay now" / "Pay $20" / "Pay invoice" move money; "Pay Grades", "Payroll", "Pay Frequency" are menus
    r"^\s*pay\s*$|pay (now|securely|online|the )|pay (invoice|bill|order|balance)|pay\s*[$€£¥₹\d]|"
    r"refund|transfer funds|send money|publish|revoke)\b",
    re.IGNORECASE,
)


def is_destructive(text: str | None) -> bool:
    """True if a button/link label suggests deleting data, paying, or logging out."""
    if not text:
        return False
    text = re.sub(r"[_\-.]+", " ", text)  # logout_sidebar_link -> "logout sidebar link"
    return bool(DESTRUCTIVE_RE.search(text))


# A LINK only opens a page: "Transfer Funds", "Pay Bills", "Checkout" open the form where that happens, and the
# crawler never submits a form. Only what a plain visit can already do stays blocked for links: log out, delete ...
_LINK_DANGER_RE = re.compile(
    r"\b(delete|remove|destroy|erase|reset|deactivate|disable account|cancel subscription|sign ?off|log ?off|"
    r"unsubscribe|log ?out|sign ?out|revoke)\b",
    re.IGNORECASE,
)


def is_destructive_link(text: str | None) -> bool:
    """True if visiting a link with this label can itself change something (log out, delete, unsubscribe ...)."""
    if not text:
        return False
    return bool(_LINK_DANGER_RE.search(re.sub(r"[_\-.]+", " ", text)))


_DESTRUCTIVE_URL_RE = re.compile(
    r"(^|[/_.-])(log-?out|sign-?out|logoff|delete|remove|destroy|unsubscribe|deactivate)([/_.-]|$)", re.IGNORECASE
)


def is_destructive_url(path: str | None) -> bool:
    """True if a URL path looks like a logout/delete endpoint (never visited by the crawler)."""
    return bool(path and _DESTRUCTIVE_URL_RE.search(path))