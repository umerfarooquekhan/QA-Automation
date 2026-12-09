"""core/login.py - log in with given credentials, pausing for humans when needed.

find_login_form(elements)  : pick username / password / submit from a page snapshot
login(session, url, creds, gate) :
    open url -> [human gate if blocked] -> snapshot -> fill + submit -> repeat
    Handles one-step (user+password together) and two-step (user, then password) logins.
    After submitting the password: if a password field is still there the login FAILED;
    if no login form is left it SUCCEEDED. OTP/captcha/Cloudflare after submit go to the gate.
On success the session cookies are saved (storage_state) so later runs can skip login.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError

from config import DATA_DIR
from core.blockers import Blocker, detect_blocker
from core.browser import BrowserSession
from core.human_gate import BLOCKS_AUTOMATION, HumanHandoffError, PollingHumanGate, site_blocks_automation
from core.locators import LocatorNotFound, resolve
from explorer.page_snapshot import capture_snapshot

_USER_RE = re.compile(r"user|e-?mail|login|account|phone|mobile|identifier|member|customer", re.I)
_LOGIN_BTN_RE = re.compile(r"log ?in|sign ?in|continue|next|submit", re.I)
_NEG_BTN_RE = re.compile(r"forgot|reset|create|sign ?up|register|google|facebook|apple|github|microsoft|sso|back|cancel", re.I)
_USER_TYPES = {"text", "email", "tel", ""}


@dataclass(frozen=True)
class Credentials:
    username: str
    password: str


@dataclass
class LoginForm:
    username: Optional[dict]
    password: Optional[dict]
    submit: Optional[dict]


@dataclass
class LoginResult:
    success: bool
    reason: str
    final_url: str = ""
    handoffs: list[str] = field(default_factory=list)   # blocker kinds a human handled
    session_file: Optional[str] = None


def _text(el: dict) -> str:
    loc = el.get("locator") or {}
    return " ".join(
        str(x) for x in (el.get("name"), (el.get("attrs") or {}).get("placeholder"), loc.get("label"),
                         loc.get("name_attr"), loc.get("id"), el.get("testid")) if x
    )


def find_login_form(elements: list[dict]) -> Optional[LoginForm]:
    pw = next((e for e in elements if e.get("role") == "password"), None)
    anchor_form = pw.get("form") if pw else None

    users = [
        e for e in elements
        if e.get("tag") == "input" and (e.get("type") or "") in _USER_TYPES and not (e.get("attrs") or {}).get("disabled")
    ]
    scored = []
    for e in users:
        score = (2 if _USER_RE.search(_text(e)) else 0) + (1 if anchor_form and e.get("form") == anchor_form else 0)
        if pw and elements.index(e) < elements.index(pw):
            score += 1  # username normally sits before the password
        scored.append((score, e))
    user = None
    if scored:
        best_score, best = max(scored, key=lambda t: t[0])
        # with a password field a weak guess is still fine; without one we need a real name hint
        if pw or _USER_RE.search(_text(best)):
            user = best
    if not pw and not user:
        return None

    anchor = pw or user
    buttons = [e for e in elements if e.get("role") == "button" and not _NEG_BTN_RE.search(e.get("name") or "")]
    same_form = [b for b in buttons if anchor.get("form") and b.get("form") == anchor.get("form")]
    submit = (
        next((b for b in same_form if b.get("type") == "submit" or _LOGIN_BTN_RE.search(b.get("name") or "")), None)
        or (same_form[0] if same_form else None)
        or next((b for b in buttons if _LOGIN_BTN_RE.search(b.get("name") or "")), None)
    )
    return LoginForm(username=user, password=pw, submit=submit)


def session_file_for(url: str) -> Path:
    host = re.sub(r"[^a-zA-Z0-9.-]+", "_", urlsplit(url).netloc or "site")
    return DATA_DIR / "sessions" / f"{host}.json"


def clear_blockers(session: BrowserSession, gate: PollingHumanGate, handoffs: list[str]) -> bool:
    """Hand any blocker to the human. False = the human did not finish in time."""
    for _ in range(5):  # a solved blocker may be followed by another (e.g. Cloudflare, then OTP)
        blocker: Optional[Blocker] = detect_blocker(session.page)
        if blocker is None:
            return True
        if session.headless and gate.requires_visible_browser:
            raise HumanHandoffError(
                f"{blocker.kind} detected but the browser is headless - run with a visible browser (headless=False)."
            )
        handoffs.append(blocker.kind)
        if not gate.wait(session.page, blocker, lambda: detect_blocker(session.page)):
            return False
        session.settle()
    return True


def login(
    session: BrowserSession,
    url: str,
    creds: Credentials,
    gate: Optional[PollingHumanGate] = None,
    *,
    max_rounds: int = 5,
    save_session: bool = True,
    state_file: Optional[Path] = None,
) -> LoginResult:
    gate = gate or PollingHumanGate()
    handoffs: list[str] = []
    page = session.page
    session.goto(url)
    password_submitted = False

    for rnd in range(max_rounds):
        if not clear_blockers(session, gate, handoffs):
            if site_blocks_automation(gate):
                return LoginResult(False, BLOCKS_AUTOMATION, page.url, handoffs)
            return LoginResult(False, "a human step (captcha/OTP/bot check) was not completed in time", page.url, handoffs)

        snap = capture_snapshot(page)
        form = find_login_form(snap.elements)

        if form is None:
            if rnd == 0:
                return LoginResult(False, "no login form found on the page", page.url, handoffs)
            return _success(session, url, handoffs, state_file)

        if form.password and password_submitted:
            msg = snap.data["messages"][0] if snap.data["messages"] else "login form is still showing"
            return LoginResult(False, f"login failed: {msg}", page.url, handoffs)

        try:
            if form.username and not (form.username.get("attrs") or {}).get("readonly"):
                resolve(page, form.username["locator"]).fill(creds.username)
            if form.password:
                resolve(page, form.password["locator"]).fill(creds.password)
                password_submitted = True
            if form.submit:
                resolve(page, form.submit["locator"]).click()
            elif form.password:
                resolve(page, form.password["locator"]).press("Enter")
            else:
                return LoginResult(False, "found a username field but no button to continue", page.url, handoffs)
        except (LocatorNotFound, PlaywrightError) as exc:
            return LoginResult(False, f"could not interact with the login form: {exc}", page.url, handoffs)

        session.settle()

    return LoginResult(False, f"login did not complete after {max_rounds} steps", page.url, handoffs)


def _success(session: BrowserSession, start_url: str, handoffs: list[str],
             state_file: Optional[Path] = None) -> LoginResult:
    """state_file: where this job keeps its login. Jobs of different users must never share one (the default,
    one file per site, is only for the command-line tools)."""
    saved = None
    try:
        saved = session.save_state(state_file or session_file_for(start_url))
    except Exception:
        pass
    return LoginResult(True, "logged in", session.page.url, handoffs, saved)