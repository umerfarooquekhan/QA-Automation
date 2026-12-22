"""explorer/crawler.py - Phase 1 orchestrator: explore the site page by page, generate test cases.

Flow
  1. Open the start URL. Generate test cases for it BEFORE logging in (public / login page).
     If it is a landing page, follow its "Log in" link and do the same for the login page.
  2. Log in (credentials from the UI; OTP / captcha / Cloudflare -> human gate).
  3. Breadth-first crawl from the page we land on, shallowest pages first.
     Per page: open -> human gate if blocked -> snapshot -> fingerprint ->
     already generated? skip : generate + save -> queue its links.
  4. Export CSV/JSON/summary for the run.

Safe by construction: observe-only (never clicks page content), same-site links only,
logout/delete links never followed, limits on pages and depth, credentials never stored.
Resumable: pass run_id of an earlier run (it logs in again and continues the queue).
"""
from __future__ import annotations

import json
import re
import time
import traceback
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from pathlib import Path
from typing import Any, Callable, Optional

from config import DATA_DIR
from core.blockers import detect_blocker
from core.browser import BrowserSession
from core.netguard import same_site_family
from core.human_gate import PollingHumanGate
from core.llm_client import LLMError
from core.vision import describe_page, dismiss_consent
from core.human_gate import BLOCKS_AUTOMATION, site_blocks_automation
from core.login import Credentials, clear_blockers, find_login_form, login
from explorer.click_discovery import discover_by_clicking
from explorer.fingerprint import fingerprint_snapshot, route_template
from explorer.link_discovery import discover_links
from explorer.page_snapshot import PageSnapshot, capture_snapshot, element_signature, is_chrome, is_repeatable
from generation.schema import GeneratedTestCase
from generation.test_case_generator import generate_test_cases
from storage.exporter import write_csv, write_json
from storage.store import Store

_LOGIN_LINK_RE = re.compile(r"^\s*(log ?in|sign ?in)\b", re.I)
_LOGIN_WORDS_RE = re.compile(r"log ?in|sign ?in", re.I)
# "Sign in with Google" is somebody else's login page: the test account is never typed there
_OTHER_LOGIN_RE = re.compile(r"\b(with|via|using|google|facebook|apple|github|gitlab|microsoft|twitter|linkedin|sso|saml)\b", re.I)
_DONE_STATUSES = {"generated", "skipped", "failed", "blocked"}


def _login_path(url: str) -> str:
    """Route of a URL without its query/hash: a redirect to /login?next=... must still count as the login page."""
    return route_template(url).split("?")[0].split("#")[0]

def _where(exc: BaseException) -> str:
    """'AttributeError: ... (explorer/x.py:12)': the error and the line of OUR code it came from, for the log."""
    frames = [f for f in traceback.extract_tb(exc.__traceback__) if "site-packages" not in f.filename]
    at = f" ({Path(frames[-1].filename).parent.name}/{Path(frames[-1].filename).name}:{frames[-1].lineno})" if frames else ""
    return f"{type(exc).__name__}: {str(exc)[:200]}{at}"


def _is_download(exc: BaseException) -> bool:
    return "download is starting" in str(exc).lower()


def _heading_key(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\d+", "#", (text or "").lower())).strip()[:80]


MAX_CONSECUTIVE_LLM_FAILURES = 3
MAX_LOGIN_REDIRECTS = 3


@dataclass
class CrawlConfig:
    start_url: str
    credentials: Optional[Credentials] = None
    session_file: Optional[Path] = None      # where this run keeps its login (one per run in the web app)
    max_pages: int = 30
    max_depth: int = 3
    business_context: str = ""
    delay_ms: int = 500
    headless: bool = False          # a human may have to act, so the browser is visible by default
    click_discovery: bool = True    # click link-like elements without a real href (JS-only navigation)
    max_clicks_per_page: int = 12
    use_vision: bool = True         # screenshots -> visual notes (needs a vision model; skipped if unavailable)
    max_public_pages: int = 8       # public (pre-login) pages linked from the start/login page
    retry_failed: bool = False      # with run_id: pages that failed earlier are tried again
    model: Optional[str] = None
    # The browser class of THIS run (the worker gives one that streams to this run's live view). It travels with
    # the run's own config: runs of different users run side by side in threads, and anything shared between
    # them (a module global) would show one user's browser in another user's live view.
    session_class: Optional[type] = None
    # The user's own never-click words for this site. They are ENFORCED while exploring (no link or control with
    # such a label is followed or clicked); before, they were only a sentence in the AI's prompt.
    never_click: list[str] = field(default_factory=list)


@dataclass
class CrawlSummary:
    run_id: str
    stopped_reason: str = ""
    pages: dict[str, int] = field(default_factory=dict)
    test_cases: int = 0
    needs_review: int = 0
    by_source: dict[str, int] = field(default_factory=dict)
    human_handoffs: list[str] = field(default_factory=list)
    export_dir: str = ""
    files: list[str] = field(default_factory=list)
    llm_calls: int = 0
    tokens: int = 0


def _print_event(ev: dict) -> None:
    if ev["type"] == "page":
        extra = f"{ev['n_cases']} cases" if ev["status"] == "generated" else ev.get("reason", "")
        print(f"[{ev['pages_done']}/{ev['max_pages']}] d{ev['depth']} {ev['status'].upper():<9} {extra:<22} {ev['url']}")
    else:
        print(f"  {ev['message']}")


class _Crawl:
    def __init__(self, cfg: CrawlConfig, llm: Any, store: Store, gate: Optional[PollingHumanGate],
                 generate_fn: Callable, on_event: Callable[[dict], None], should_stop: Callable[[], bool],
                 run_id: Optional[str]) -> None:
        self.cfg, self.llm, self.store = cfg, llm, store
        self.generate_fn, self.on_event, self.should_stop = generate_fn, on_event, should_stop
        self.run_id = run_id or ""
        self.gate = gate or PollingHumanGate(notify=lambda m: self.info(m))
        self.used_prefixes: set[str] = set()
        self.llm_failures = 0
        self.seen_chrome: set[str] = set()   # header/footer/menu controls already covered on earlier pages
        self.login_redirects = 0
        self.site_url = cfg.start_url     # the tested site (set to where the start URL really lands)
        self.handoffs: list[str] = []
        self.login_route: Optional[str] = None
        self.requires_login = False
        self.forms_done: list[dict] = []     # forms already covered: {sig, title, url, n_cases}
        # another state of an address already tested (after a search, a tab, an open panel): same page name,
        # its tests continue the numbering and the AI sees what is already covered
        self.by_route: dict[str, dict] = {}
        # a form with exactly the same fields was already tested on an earlier page: a sidebar login, a newsletter
        # box, a search bar drawn in the page body. Tested once, where it was first seen.
        self.forms_seen: set[frozenset] = set()
        # headings by the routes they were seen on: one seen on another page is part of the layout (a sidebar
        # title), not this page's own heading
        self.heading_routes: dict[str, set[str]] = {}
        # (address without #fragment, page signature): '#/Accounts' of a docs page is the same page again
        self.states_seen: set[tuple] = set()   # + headings and text: a real hash route (#/cart) shows other content

    # ------------------------------------------------------------ helpers
    def _open(self, bs: BrowserSession, url: str) -> None:
        """Pages with live widgets (chat, activity feeds, ads) can keep the browser from ever reporting the page
        ready. A page whose content is already there is used as it is; an empty one is tried once more."""
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
        if bs.page.url == url and self._shows_content(bs):
            # already open (the page login landed on): addresses with a one-time token (?token_main=..., CSRF
            # links) are refused when opened a second time, so the page is used as it is
            bs.settle()
            return
        try:
            bs.goto(url)
            return
        except PlaywrightTimeoutError:
            pass
        try:
            ready = bs.page.url not in ("", "about:blank") and bs.page.evaluate(
                "() => !!document.body && document.body.innerText.trim().length > 50")
        except Exception:
            ready = False
        if ready:
            self.info("The page kept loading in the background; using what is already shown")
            return
        self.info("The page did not load in time; trying once more")
        bs.goto(url, timeout_ms=45000)

    @staticmethod
    def _shows_content(bs: BrowserSession) -> bool:
        try:
            # anything shown: a frame-based app's top page can have almost no text of its own
            return bool(bs.page.evaluate(
                "() => !!document.body && (document.body.innerText.trim().length > 0 || !!document.querySelector('body *'))"))
        except Exception:
            return False

    @staticmethod
    def _not_a_page(bs: BrowserSession) -> Optional[str]:
        """'application/xml' for an XML / API description / data file the browser shows: no page to test."""
        try:
            ct = (bs.page.evaluate("() => document.contentType || ''") or "").lower()
        except Exception:
            return None
        return ct if ct and "html" not in ct else None

    def _skip_not_page(self, item: dict, depth: int, why: str) -> None:
        """Not a web page: does not use up the page limit."""
        self.store.finish_frontier(self.run_id, item["route"], "skipped", error=why)
        self._emit_page("skipped", item["url"], depth, reason=why)
        self.info(f"Skipped {item['url']}: {why}")

    @staticmethod
    def _page_forms(snap: PageSnapshot) -> list[tuple[frozenset, list[str]]]:
        by_form: dict[int, list[dict]] = {}
        for e in snap.elements:
            if e.get("form") and not is_chrome(e):
                by_form.setdefault(e["form"], []).append(e)
        return [(frozenset(element_signature(e) for e in els), [e["id"] for e in els])
                for els in by_form.values() if len(els) >= 2]

    def info(self, message: str) -> None:
        self.on_event({"type": "info", "message": message})

    def pages_done(self) -> int:
        return sum(v for k, v in self.store.page_counts(self.run_id).items() if k in _DONE_STATUSES)

    def _emit_page(self, status: str, url: str, depth: int, n_cases: int = 0, reason: str = "") -> None:
        self.on_event({"type": "page", "status": status, "url": url, "depth": depth, "n_cases": n_cases,
                       "reason": reason, "pages_done": self.pages_done(), "max_pages": self.cfg.max_pages})

    def _snapshot(self, bs: BrowserSession) -> PageSnapshot:
        label = dismiss_consent(bs.page)       # a cookie banner would otherwise be tested as page content
        if label:
            self.info(f"Closed a cookie/consent banner ('{label}')")
        last: Optional[Exception] = None
        for _ in range(3):  # a page that is still redirecting can break the first read
            try:
                return capture_snapshot(bs.page)
            except Exception as exc:
                last = exc
                bs.settle()
        raise RuntimeError(f"could not read the page: {last}")

    def _unique_ids(self, cases: list[GeneratedTestCase]) -> None:
        if not cases:
            return
        prefix = cases[0].id.rsplit("_", 1)[0]
        new, n = prefix, 1
        while new in self.used_prefixes:
            n += 1
            new = f"{prefix}_{n}"
        if new != prefix:
            for c in cases:
                c.id = f"{new}_{c.id.rsplit('_', 1)[1]}"
        self.used_prefixes.add(new)

    # ---------------------------------------------------------- one page
    def process(self, snap: PageSnapshot, *, depth: int, parent_url: Optional[str], bs: Optional[BrowserSession] = None) -> str:
        """Generate + save test cases for this page state. Returns the page status."""
        fp = fingerprint_snapshot(snap)
        if self.store.is_generated(self.run_id, fp.key):
            self._emit_page("skipped", snap.url, depth, reason="same page state already done")
            return "duplicate"
        state = (fp.route.split("#")[0], fp.signature,
                 frozenset(_heading_key(h["text"]) for h in snap.data.get("headings", [])),
                 hash(re.sub(r"\s+|\d+", "", (snap.data.get("text_excerpt") or "")[:1500].lower())))
        if "#" in fp.route and state in self.states_seen:
            self._emit_page("skipped", snap.url, depth, reason="same page as without the #part")
            return "duplicate"
        forms = self._page_forms(snap)
        shared_form_ids = {i for sig, ids in forms if sig in self.forms_seen for i in ids}
        shared_headings = {h["text"] for h in snap.data.get("headings", [])
                           if self.heading_routes.get(_heading_key(h["text"]), set()) - {fp.route}}
        base = dict(url=snap.url, route=fp.route, signature=fp.signature, depth=depth, parent_url=parent_url)
        self.store.upsert_page(self.run_id, fp.key, status="in_progress", **base)
        self.info(f"Reading '{snap.title}' ({len(snap.elements)} elements) - asking the AI for test cases; this can take 10-60 seconds, the browser waits meanwhile ...")
        notes = self._look(bs) if bs is not None else None
        extra = {"visual_notes": notes} if notes else {}
        similar = self._similar_form(snap, exclude=shared_form_ids)
        if shared_form_ids:
            extra["shared_element_ids"] = shared_form_ids
            self.info("A form here was already tested on an earlier page (same fields): it is not tested again")
        if shared_headings:
            extra["shared_headings"] = shared_headings
        if similar:
            extra["similar_to"] = similar
            self.info(f"This page's form is like '{similar['title']}' ({similar['url']}): only the differences are tested")
        same = self.by_route.get(fp.route)
        if same:
            extra.update(existing_titles=list(same["titles"]), id_prefix=same["prefix"], start_index=same["next"])
            self.info(f"Another state of a page already tested ({len(same['titles'])} tests): only what is new is tested")
        t0 = time.monotonic()
        try:
            res = self.generate_fn(
                self.llm, snap, requires_login=self.requires_login,
                business_context=self.cfg.business_context, model=self.cfg.model,
                shared_signatures=self.seen_chrome, **extra,
            )
        except LLMError as exc:
            self.llm_failures += 1
            self.store.upsert_page(self.run_id, fp.key, status="failed", error=str(exc)[:300], **base)
            self._emit_page("failed", snap.url, depth, reason=getattr(exc, "short", "LLM error"))
            self.info(f"AI error: {str(exc)[:400]}")
            return "failed"
        if not res.cases:
            reasons = sorted({r for rej in res.rejected for r in rej["reasons"]})
            self.info("No usable test case. Rejected by the quality rules: " + ("; ".join(reasons)[:500] or "AI returned none"))
            if res.rejected and all("already covered on other pages" in " ".join(r["reasons"]) for r in res.rejected):
                self.store.upsert_page(self.run_id, fp.key, status="skipped", error="only shared header/footer elements",
                                       rejected=len(res.rejected), **base)
                self._emit_page("skipped", snap.url, depth, reason="nothing new on this page")
                return "skipped"
            self.llm_failures += 1
            self.store.upsert_page(self.run_id, fp.key, status="failed", error=("no valid test cases: " + "; ".join(reasons))[:300],
                                   rejected=len(res.rejected), **base)
            self._emit_page("failed", snap.url, depth, reason=(reasons[0][:40] if reasons else "no valid test cases"))
            return "failed"
        self.llm_failures = 0
        self.info(f"AI answered in {time.monotonic() - t0:.0f}s: {len(res.cases)} test cases kept, {len(res.rejected)} dropped by the quality rules")
        self.seen_chrome.update(element_signature(e) for e in snap.elements if is_repeatable(e))
        self.forms_seen.update(sig for sig, _ in forms)
        self.states_seen.add(state)
        for h in snap.data.get("headings", []):
            self.heading_routes.setdefault(_heading_key(h["text"]), set()).add(fp.route)
        sig = self._form_sig(snap)
        if len(sig) >= 3:
            self.forms_done.append({"sig": sig, "title": snap.title, "url": snap.url, "n_cases": len(res.cases)})
        if same:
            res.page_name = same["page_name"] or res.page_name
            for c in res.cases:
                c.page_name = res.page_name
        else:
            self._unique_ids(res.cases)
        entry = self.by_route.setdefault(fp.route, {"prefix": res.cases[0].id.rsplit("_", 1)[0], "titles": [],
                                                      "next": 1, "page_name": res.page_name})
        entry["titles"] += [c.title for c in res.cases]
        entry["next"] = max([entry["next"]] + [int(c.id.rsplit("_", 1)[1]) + 1 for c in res.cases if c.id.rsplit("_", 1)[1].isdigit()])
        self._keep_host(res.cases, snap.url)
        self.store.save_test_cases(self.run_id, res.cases)
        self.store.upsert_page(
            self.run_id, fp.key, status="generated", title=snap.title, page_name=res.page_name,
            page_summary=res.page_summary, test_case_ids=[c.id for c in res.cases], n_cases=len(res.cases),
            rejected=len(res.rejected), warnings=res.warnings[:5], requires_login=self.requires_login, **base,
        )
        self._emit_page("generated", snap.url, depth, n_cases=len(res.cases))
        return "generated"

    @staticmethod
    def _form_sig(snap: PageSnapshot, exclude: Optional[set] = None) -> frozenset:
        return frozenset((e.get("role") or e.get("tag"), e.get("type") or "", (e.get("name") or e.get("vlabel") or "").lower())
                         for e in snap.elements if e.get("form") and not is_chrome(e) and e["id"] not in (exclude or ()))

    def _similar_form(self, snap: PageSnapshot, exclude: Optional[set] = None) -> Optional[dict]:
        """An earlier page with (almost) the same form, e.g. the OTP / captcha variants of a login page."""
        sig = self._form_sig(snap, exclude)
        if len(sig) < 3:
            return None
        best, best_score = None, 0.0
        for f in self.forms_done:
            score = len(sig & f["sig"]) / len(sig | f["sig"])
            if score >= 0.6 and score > best_score:
                best, best_score = f, score
        if not best:
            return None
        return {"title": best["title"], "url": best["url"], "n_cases": best["n_cases"],
                "new_controls": sorted({n for _, _, n in sig - best["sig"] if n})[:6]}

    def _look(self, bs: BrowserSession) -> Optional[str]:
        """Visual notes from screenshots (best effort - the page is generated from the DOM alone if this fails)."""
        if not self.cfg.use_vision or not hasattr(self.llm, "vision_json"):
            return None
        t0 = time.monotonic()
        try:
            notes = describe_page(self.llm, bs.page)
        except Exception as exc:
            self.info(f"Screenshot step skipped: {getattr(exc, 'short', type(exc).__name__)}")
            return None
        if notes:
            self.info(f"Looked at the screenshots ({time.monotonic() - t0:.0f}s)")
        return notes

    def queue_links(self, snap: PageSnapshot, depth: int, bs: Optional[BrowserSession] = None) -> int:
        if depth + 1 > self.cfg.max_depth:
            return 0
        links = discover_links(snap.data, snap.url, self.cfg.never_click)
        n_direct = len(links)
        is_login_page = any(e.get("role") == "password" for e in snap.elements)
        if bs is not None and self.cfg.click_discovery and not is_login_page:
            try:
                links += discover_by_clicking(
                    bs, snap, max_clicks=self.cfg.max_clicks_per_page,
                    known_urls={l["url"] for l in links}, avoid_path=self.login_route, note=self.info,
                    never_click=self.cfg.never_click)
            except Exception as exc:
                self.info(f"click discovery failed on {snap.url}: {type(exc).__name__}")
        added = 0
        for link in links:
            if self.store.add_frontier(self.run_id, link["url"], depth + 1, parent_url=snap.url):
                added += 1
        self.info(f"links: {n_direct} direct + {len(links) - n_direct} found by clicking -> {added} new page types queued")
        return added

    def _left_site(self, bs: BrowserSession) -> Optional[str]:
        """The host the browser ended on, when that is ANOTHER website (a link that redirects away: a payment
        page, a help centre, a social login). Such a page is not explored: it is not the user's site, it would
        cost a credit, and its links would lead the crawl further away."""
        url = bs.page.url
        return None if same_site_family(url, self.site_url) else (urlsplit(url).netloc or url)

    def _keep_host(self, cases: list, page_url: str) -> None:
        """Tests open their page as {{BASE_URL}}/path, and {{BASE_URL}} is the address the run started at. A page
        on a sub-domain (start: example.com, page: app.example.com/dashboard) would be opened on the wrong host,
        so its tests get the page's full address instead."""
        page, start = urlsplit(page_url), urlsplit(self.cfg.start_url)
        if (page.scheme, page.netloc.lower()) == (start.scheme, start.netloc.lower()):
            return
        origin = f"{page.scheme}://{page.netloc}"
        for c in cases:
            for st in c.steps:
                if st.action == "navigate" and (st.value or "").startswith("{{BASE_URL}}"):
                    st.value = origin + st.value[len("{{BASE_URL}}"):]

    def mark_done(self, url: str) -> None:
        """Register a page in the frontier as done so it is never queued again."""
        self.store.add_frontier(self.run_id, url, 0)
        self.store.finish_frontier(self.run_id, route_template(url), "done")

    # ------------------------------------------------------------- phases
    def pre_login(self, bs: BrowserSession) -> Optional[str]:
        """Public pages first. Returns the URL of the login page (or None)."""
        cfg = self.cfg
        self.info(f"Opening start page {cfg.start_url}")
        self._open(bs, cfg.start_url)
        if not clear_blockers(bs, self.gate, self.handoffs):
            if site_blocks_automation(self.gate):
                raise RuntimeError(BLOCKS_AUTOMATION)
            raise RuntimeError("a human step on the start page was not completed in time")
        snap = self._snapshot(bs)
        self.site_url = snap.url          # "example.com" that lands on "www.example.com/en/": that is the site
        form = find_login_form(snap.elements)
        on_login_page = bool(form and (form.password or _LOGIN_WORDS_RE.search(
            snap.title + " " + " ".join(h["text"] for h in snap.data["headings"]))))

        self.process(snap, depth=0, parent_url=None, bs=bs)
        self.mark_done(snap.url)
        if not cfg.credentials:
            if on_login_page:
                # tell the user why so little was explored, instead of a silent "completed" with one page
                self.info("The start page is a login page and no test account was given: only the pages in front "
                          "of the login can be explored. Add a test account to reach the rest of the site.")
                self.store.update_run(self.run_id, login_wall=True)
            self.queue_links(snap, 0, bs)
            return None
        public = self._public_candidates(snap, bs)      # while we are still on this page
        if on_login_page:
            self.public_pages(bs, public, snap.url)
            return snap.url

        link = next((e for e in snap.elements if e.get("href") and _LOGIN_LINK_RE.search(e.get("name") or "")
                     and not _OTHER_LOGIN_RE.search(e.get("name") or "")
                     and same_site_family(e["href"], self.site_url)), None)
        if not link:
            self.info("No login page found from the start URL - crawling public pages only.")
            self.queue_links(snap, 0, bs)
            return None
        self.info(f"Following login link: {link['href']}")
        bs.goto(link["href"])
        if not clear_blockers(bs, self.gate, self.handoffs):
            if site_blocks_automation(self.gate):
                raise RuntimeError(BLOCKS_AUTOMATION)
            raise RuntimeError("a human step on the login page was not completed in time")
        lsnap = self._snapshot(bs)
        self.process(lsnap, depth=1, parent_url=snap.url, bs=bs)
        self.mark_done(lsnap.url)
        public += [l for l in discover_links(lsnap.data, lsnap.url, self.cfg.never_click) if l["url"] not in {p["url"] for p in public}]
        self.public_pages(bs, public, snap.url)
        return lsnap.url

    def _public_candidates(self, snap: PageSnapshot, bs: BrowserSession) -> list[dict]:
        links = discover_links(snap.data, snap.url, self.cfg.never_click)
        if self.cfg.click_discovery and not any(e.get("role") == "password" for e in snap.elements):
            try:
                links += discover_by_clicking(bs, snap, max_clicks=self.cfg.max_clicks_per_page,
                                              known_urls={l["url"] for l in links}, avoid_path=None, note=self.info,
                                              never_click=self.cfg.never_click)
            except Exception as exc:
                self.info(f"click discovery failed on {snap.url}: {type(exc).__name__}")
        return links

    def public_pages(self, bs: BrowserSession, links: list[dict], parent_url: str) -> None:
        """Pages anyone can open (About, other login variants, ...) - generated BEFORE logging in, one level deep.
        A human is never awaited here: a bot-protection page is skipped, a captcha/OTP form is just a page."""
        done = 0
        for link in links:
            if done >= self.cfg.max_public_pages or self.pages_done() >= self.cfg.max_pages or self.should_stop():
                break
            if not self.store.add_frontier(self.run_id, link["url"], 1, parent_url=parent_url):
                continue   # that page type is already done / queued
            item = self.store.claim_next_frontier(self.run_id)
            if not item:
                break
            try:
                self.info(f"Opening public page {item['url']}")
                bs.goto(item["url"])
                away = self._left_site(bs)
                if away:
                    self._skip_not_page(item, 1, f"leads to another website ({away})")
                    continue
                ct = self._not_a_page(bs)
                if ct:
                    self._skip_not_page(item, 1, f"not a web page ({ct})")
                    continue
                blocker = detect_blocker(bs.page)
                if blocker is not None and blocker.kind == "cloudflare":
                    self.store.finish_frontier(self.run_id, item["route"], "skipped", error="bot protection")
                    self._emit_page("skipped", item["url"], 1, reason="bot-protection page")
                    continue
                snap = self._snapshot(bs)
                status = self.process(snap, depth=1, parent_url=parent_url, bs=bs)
                self.store.finish_frontier(self.run_id, item["route"], "failed" if status == "failed" else "done")
                done += 1
            except Exception as exc:
                if _is_download(exc):
                    self._skip_not_page(item, 1, "a file download, not a page")
                    continue
                self.store.finish_frontier(self.run_id, item["route"], "failed", error=_where(exc)[:300])
                self._emit_page("failed", item["url"], 1, reason=type(exc).__name__)
                self.info(f"Failed {item['url']}: {_where(exc)}")

    def do_login(self, bs: BrowserSession, login_url: str) -> bool:
        self.info("Logging in ...")
        res = login(bs, login_url, self.cfg.credentials, self.gate, state_file=self.cfg.session_file)
        self.handoffs.extend(res.handoffs)
        if not res.success:
            self.info(f"Login failed: {res.reason}")
            return False
        self.info(f"Logged in. Landing page: {res.final_url}")
        self.login_route = _login_path(login_url)
        self.requires_login = True
        return True

    def loop(self, bs: BrowserSession) -> str:
        cfg = self.cfg
        while True:
            if self.should_stop():
                return "stopped_by_user"
            if self.pages_done() >= cfg.max_pages:
                return "max_pages"
            item = self.store.claim_next_frontier(self.run_id)
            if not item:
                return "finished"
            url, depth = item["url"], item["depth"]
            try:
                self.info(f"Opening {url}  (depth {depth})")
                self._open(bs, url)
                away = self._left_site(bs)
                if away:
                    self._skip_not_page(item, depth, f"leads to another website ({away})")
                    continue
                ct = self._not_a_page(bs)
                if ct:
                    self._skip_not_page(item, depth, f"not a web page ({ct})")
                    continue
                if cfg.delay_ms:
                    bs.page.wait_for_timeout(cfg.delay_ms)
                if not clear_blockers(bs, self.gate, self.handoffs):
                    why = "the site blocks automated browsers" if site_blocks_automation(self.gate) else "human step timed out"
                    self.store.finish_frontier(self.run_id, item["route"], "failed", error=why)
                    self._emit_page("blocked", url, depth, reason=why)
                    self.store.upsert_page(self.run_id, f"{item['route']}::blocked", status="blocked", url=url,
                                           route=item["route"], signature="blocked", depth=depth)
                    continue
                snap = self._snapshot(bs)
                if self.requires_login and self.login_route and any(e.get("role") == "password" for e in snap.elements) \
                        and _login_path(snap.url) == self.login_route:
                    self.login_redirects += 1
                    self.store.finish_frontier(self.run_id, item["route"], "skipped", error="redirected to login")
                    self.store.upsert_page(self.run_id, f"{item['route']}::login-redirect", status="skipped", url=url,
                                           route=item["route"], signature="login-redirect", depth=depth)
                    self._emit_page("skipped", url, depth, reason="redirected to login")
                    if self.login_redirects >= MAX_LOGIN_REDIRECTS:
                        return "session_lost"
                    continue
                self.login_redirects = 0
                status = self.process(snap, depth=depth, parent_url=item.get("parent_url"), bs=bs)
                if status != "failed":
                    self.queue_links(snap, depth, bs)
                self.store.finish_frontier(self.run_id, item["route"], "failed" if status == "failed" else "done")
                if self.llm_failures >= MAX_CONSECUTIVE_LLM_FAILURES:
                    return "llm_errors"
            except Exception as exc:  # one bad page must not kill the run
                if _is_download(exc):
                    self._skip_not_page(item, depth, "a file download, not a page")
                    continue
                where = _where(exc)
                self.store.finish_frontier(self.run_id, item["route"], "failed", error=where[:300])
                self.store.upsert_page(self.run_id, f"{item['route']}::error", status="failed", url=url,
                                       route=item["route"], signature="error", depth=depth, error=where[:300])
                self._emit_page("failed", url, depth, reason=type(exc).__name__)
                self.info(f"Failed {url}: {where}")

    # ---------------------------------------------------------------- run
    def run(self) -> CrawlSummary:
        cfg, store = self.cfg, self.store
        store.ensure_indexes()
        resume = bool(self.run_id)
        if resume:
            run = store.get_run(self.run_id)
            if not run:
                raise ValueError(f"unknown run_id {self.run_id}")
            n = store.reset_stale_frontier(self.run_id)
            if cfg.retry_failed:
                self.info(f"Retrying {store.requeue_failed(self.run_id)} pages that failed earlier")
            self.used_prefixes = {d["id"].rsplit("_", 1)[0] for d in store.list_test_cases(self.run_id)}
            self.info(f"Resuming run {self.run_id} ({n} interrupted URLs re-queued)")
            login_url = run.get("login_url")
        else:
            self.run_id = store.create_run(cfg.start_url, {
                "max_pages": cfg.max_pages, "max_depth": cfg.max_depth, "headless": cfg.headless,
                "has_context": bool(cfg.business_context), "has_credentials": bool(cfg.credentials)})
            login_url = None
        store.update_run(self.run_id, status="running")

        reason = "finished"
        try:
            with (cfg.session_class or BrowserSession)(headless=cfg.headless) as bs:
                if not resume:
                    login_url = self.pre_login(bs)
                    if login_url:
                        store.update_run(self.run_id, login_url=login_url)
                if cfg.credentials and login_url:
                    if not self.do_login(bs, login_url):
                        reason = "login_failed"
                    elif not resume:
                        landing = bs.page.url
                        # The page after login is where the logged-in part of the site starts. Often it has the
                        # address of a page already explored as a visitor (the start page, or a login page that
                        # now shows the dashboard): that one is "done", so it has to be put back in the queue,
                        # or the crawl would end here with nothing from behind the login.
                        if same_site_family(landing, self.site_url) and not store.add_frontier(self.run_id, landing, 0):
                            store.requeue_frontier(self.run_id, landing, 0)
                            self.info("The page after login was seen before as a visitor: exploring it again, logged in.")
                if reason != "login_failed":
                    reason = self.loop(bs)
        except Exception as exc:
            reason = f"error: {type(exc).__name__}: {exc}"
            self.info(reason)
        store.update_run(self.run_id, status="completed" if reason in ("finished", "max_pages") else "stopped",
                         stopped_reason=reason)
        return self.summarize(reason)

    def summarize(self, reason: str) -> CrawlSummary:
        store = self.store
        cases = [GeneratedTestCase.model_validate(d) for d in store.list_test_cases(self.run_id)]
        out_dir = DATA_DIR / "runs" / self.run_id
        files = []
        if cases:
            files = [write_csv(cases, out_dir / "test_cases.csv"), write_json(cases, out_dir / "test_cases.json")]
        by_source: dict[str, int] = {}
        for c in cases:
            by_source[c.source] = by_source.get(c.source, 0) + 1
        usage = getattr(self.llm, "usage", None)
        summary = CrawlSummary(
            run_id=self.run_id, stopped_reason=reason, pages=store.page_counts(self.run_id),
            test_cases=len(cases), needs_review=sum(c.needs_review for c in cases), by_source=by_source,
            human_handoffs=self.handoffs, export_dir=str(out_dir), files=files,
            llm_calls=getattr(usage, "calls", 0), tokens=getattr(usage, "prompt_tokens", 0) + getattr(usage, "completion_tokens", 0),
        )
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "summary.json").write_text(json.dumps(summary.__dict__, indent=2, default=str), encoding="utf-8")
        return summary


def crawl(
    cfg: CrawlConfig,
    *,
    llm: Any,
    store: Store,
    gate: Optional[PollingHumanGate] = None,
    generate_fn: Callable = generate_test_cases,
    on_event: Callable[[dict], None] = _print_event,
    should_stop: Callable[[], bool] = lambda: False,
    run_id: Optional[str] = None,
) -> CrawlSummary:
    """Run (or resume, with run_id) a crawl. on_event/should_stop are the hooks the UI will use."""
    return _Crawl(cfg, llm, store, gate, generate_fn, on_event, should_stop, run_id).run()