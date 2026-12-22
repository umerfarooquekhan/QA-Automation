"""executor/state.py - a frozen picture of the page that assertions are evaluated against.

Assertions are checked on these captured states (not on the AI's description of the page), so a
check can be evaluated the same way on the state before an action and after it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from playwright.sync_api import BrowserContext, Page

from explorer.page_snapshot import PageSnapshot, capture_snapshot
from explorer.safety import never_click_reason

_WS = re.compile(r"\s+")
MAX_TEXT = 200_000

# Short texts in non-interactive elements (a cart badge "1", a counter, a status label) together with a
# stable way to find that element again. They let a check say "the badge shows 1" instead of the
# meaningless "a 1 is somewhere on the page".
_TEXTS_JS = r"""
() => {
  const ATTRS = ['data-testid', 'data-test', 'data-qa', 'data-cy', 'data-test-id'];
  const vis = (el) => { const cs = getComputedStyle(el); if (cs.display === 'none' || cs.visibility === 'hidden') return false;
                        const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const out = [];
  for (const el of document.body ? document.body.querySelectorAll('*') : []) {
    if (out.length >= 300) break;
    if (el.children.length > 0 || ['SCRIPT', 'STYLE', 'OPTION'].includes(el.tagName)) continue;
    const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
    if (!t || t.length > 40 || !vis(el)) continue;
    let testid = null; for (const a of ATTRS) { if (el.getAttribute(a)) { testid = el.getAttribute(a); break; } }
    const id = el.id || null;
    const cls = (el.getAttribute('class') || '').trim().split(/\s+/).filter(c => c && !/\d{3,}/.test(c))[0] || null;
    if (!testid && !id && !cls) continue;
    out.push({ text: t, tag: el.tagName.toLowerCase(), testid, id, css: cls ? el.tagName.toLowerCase() + '.' + cls : null });
  }
  return out;
}
"""


# New tabs and downloads do not show on the page itself, so they are recorded per browser context
# (ExecSession.start calls track) and copied into every PageState captured afterwards.
_EVENTS: dict[int, dict[str, list]] = {}


def track(context: BrowserContext, never_click: tuple[str, ...] | list[str] = ()) -> None:
    """Record what does not show on the page itself (new tabs, downloads, browser dialogs) and answer dialogs.

    A dialog (alert / confirm / prompt) is answered the way a user doing the test would: OK. Before, every
    dialog was cancelled, so no test with a "Are you sure?" step could ever pass, and the app looked broken.
    The one exception is a dialog that asks to delete, pay, log out or names a never-click word: Cancel."""
    ev: dict[str, list] = {"pages": [], "downloads": [], "dialogs": []}
    _EVENTS[id(context)] = ev

    def on_dialog(d) -> None:
        try:
            kind, message = d.type, (d.message or "")[:300]
        except Exception:
            kind, message = "dialog", ""
        refuse = kind in ("confirm", "prompt") and never_click_reason(message, list(never_click)) is not None
        ev["dialogs"].append(f"{kind} {message!r} -> {'Cancel (safety rule)' if refuse else 'OK'}")
        try:
            d.dismiss() if refuse else d.accept()
        except Exception:
            pass
    context.on("page", lambda p: ev["pages"].append(p))
    context.on("close", lambda _c: _EVENTS.pop(id(context), None))

    def on_download(d) -> None:
        try:
            ev["downloads"].append(d.suggested_filename or d.url)
        except Exception:
            ev["downloads"].append("download")

    def watch(p: Page) -> None:
        p.on("download", on_download)
        p.on("dialog", on_dialog)

    context.on("page", watch)
    for p in context.pages:
        watch(p)


def _events(page: Page) -> tuple[list[str], list[str], list[str]]:
    ev = _EVENTS.get(id(page.context))
    if not ev:
        return [], [], []
    tabs = []
    for p in ev["pages"]:
        if p is page:
            continue
        try:
            tabs.append(p.url)
        except Exception:
            tabs.append("")
    return tabs, list(ev["downloads"]), list(ev.get("dialogs") or [])


def norm(s: str | None) -> str:
    return _WS.sub(" ", (s or "")).strip().casefold()


@dataclass
class PageState:
    url: str
    title: str
    text: str                          # full visible text (innerText), whitespace-collapsed
    lines: list[str]                   # visible text lines, de-duplicated, in order
    messages: list[str]
    elements: list[dict[str, Any]]
    snapshot: PageSnapshot | None = field(default=None, repr=False)
    texts: list[dict[str, Any]] = field(default_factory=list)   # short text elements, ids t1..tn
    new_tabs: list[str] = field(default_factory=list)           # URLs of tabs opened since the test started
    downloads: list[str] = field(default_factory=list)          # file names downloaded since the test started
    dialogs: list[str] = field(default_factory=list)            # browser dialogs since the test started, with the answer

    @property
    def text_norm(self) -> str:
        return norm(self.text)


def capture_state(page: Page) -> PageState:
    snap = capture_snapshot(page)
    try:
        raw = page.evaluate("() => document.body ? document.body.innerText : ''") or ""
    except Exception:
        raw = snap.data.get("text_excerpt", "")
    raw = raw[:MAX_TEXT]
    seen, lines = set(), []
    for ln in raw.splitlines():
        t = _WS.sub(" ", ln).strip()
        if t and t not in seen:
            seen.add(t)
            lines.append(t)
    try:
        texts = page.evaluate(_TEXTS_JS) or []
    except Exception:
        texts = []
    for i, t in enumerate(texts, 1):
        t["id"] = f"t{i}"
        t["locator"] = {k: t[k] for k in ("testid", "id", "css") if t.get(k)}
    tabs, downloads, dialogs = _events(page)
    return PageState(url=snap.url, title=snap.title, text=_WS.sub(" ", raw).strip(), lines=lines,
                     messages=list(snap.data.get("messages") or []), elements=snap.elements, snapshot=snap,
                     texts=texts, new_tabs=tabs, downloads=downloads, dialogs=dialogs)


def text_key(t: dict) -> str:
    return f"{t.get('testid') or ''}|{t.get('id') or ''}|{t.get('css') or ''}|{t.get('text')}"


def describe_text_el(t: dict) -> str:
    where = (f"[data-test={t['testid']}]" if t.get("testid") else f"#{t['id']}" if t.get("id") else t.get("css") or t.get("tag"))
    return f"{t.get('tag')} {where}"


def _el_key(e: dict) -> str:
    return f"{e.get('role') or e.get('tag')} {e.get('name')!r}"


def _counts(els: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for e in els:
        out[_el_key(e)] = out.get(_el_key(e), 0) + 1
    return out


def diff(before: PageState, after: PageState, *, max_lines: int = 40) -> dict[str, Any]:
    """What changed - the only facts the judge may build assertions from."""
    b_lines, a_lines = set(before.lines), set(after.lines)
    b_cnt, a_cnt = _counts(before.elements), _counts(after.elements)
    new_els = [f"[{e['id']}] {_el_key(e)}" for e in after.elements if a_cnt[_el_key(e)] > b_cnt.get(_el_key(e), 0)]
    gone_els = [f"{k} (x{b_cnt[k] - a_cnt.get(k, 0)})" for k in b_cnt if b_cnt[k] > a_cnt.get(k, 0)]
    return {
        "url_before": before.url,
        "url_after": after.url,
        "title_before": before.title,
        "title_after": after.title,
        "new_text": [ln[:200] for ln in after.lines if ln not in b_lines][:max_lines],
        "gone_text": [ln[:200] for ln in before.lines if ln not in a_lines][:max_lines],
        "messages_after": after.messages[:10],
        "new_elements": new_els[:max_lines],
        "gone_elements": gone_els[:max_lines],
        "new_short_texts": [f"[{t['id']}] {describe_text_el(t)} text={t['text']!r}" for t in after.texts
                            if text_key(t) not in {text_key(b) for b in before.texts}][:max_lines],
        "final_visible_text": [ln[:160] for ln in after.lines[:150]],
        "new_tabs_opened": after.new_tabs[len(before.new_tabs):][:5],
        "files_downloaded": after.downloads[len(before.downloads):][:5],
        "dialogs_shown": after.dialogs[len(before.dialogs):][:5],
    }
