"""core/vision.py - look at the page the way a user does (screenshots) and write short 'visual notes'.

The notes are an ADDITION to the DOM snapshot, never a replacement:
  DOM        -> exact facts (labels, maxlength, required, href), the whole page, element ids/locators
  screenshot -> what is really visible: unlabeled controls, icon-only buttons, pop-ups covering content

Steps: dismiss cookie/consent banner -> scroll top to bottom taking tiles (sticky/fixed elements hidden
after the first tile so they do not repeat) -> ONE vision call -> compact text for the generation prompt.
Every step is best-effort: if anything fails the page is simply generated from the DOM alone.
"""
from __future__ import annotations

import json
from typing import Any, Optional

from playwright.sync_api import Page

MAX_TILES = 6
MAX_NOTES_CHARS = 2500

_CONSENT_JS = r"""
() => {
  const consentWord = /cookie|consent|gdpr|privacy/i;
  const accept = /^\s*(accept( all)?( cookies)?|allow( all)?( cookies)?|i agree|agree|got it|accept & continue)\s*$/i;
  const vis = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'; };
  const boxes = Array.from(document.querySelectorAll('div,section,aside,form,dialog,[role=dialog],[aria-modal=true]'))
    .filter(el => vis(el) && ['fixed', 'sticky', 'absolute'].includes(getComputedStyle(el).position) &&
      consentWord.test((el.id || '') + ' ' + (el.className && el.className.toString() || '') + ' ' +
        (el.getAttribute('aria-label') || '') + ' ' + (el.innerText || '').slice(0, 300)));
  for (const box of boxes) {
    const btn = Array.from(box.querySelectorAll('button,a,[role=button],input[type=button],input[type=submit]'))
      .find(b => vis(b) && accept.test((b.innerText || b.value || b.getAttribute('aria-label') || '')));
    if (btn) { const label = (btn.innerText || btn.value || '').trim(); btn.click(); return label; }
  }
  return null;
}
"""

_HIDE_FIXED_JS = r"""
() => { for (const el of document.querySelectorAll('body *')) {
    const p = getComputedStyle(el).position;
    if ((p === 'fixed' || p === 'sticky') && !el.hasAttribute('data-qa-hid')) {
      el.setAttribute('data-qa-hid', el.style.visibility || '-'); el.style.visibility = 'hidden'; } } }
"""

_SHOW_FIXED_JS = r"""
() => { for (const el of document.querySelectorAll('[data-qa-hid]')) {
    const v = el.getAttribute('data-qa-hid'); el.style.visibility = v === '-' ? '' : v; el.removeAttribute('data-qa-hid'); } }
"""

SYSTEM = (
    "You are a QA engineer looking at screenshots of ONE web page, top to bottom (tile 1 = top). "
    "Describe ONLY what is visibly there. Never guess behaviour, never invent text. Reply with one JSON object:\n"
    '{"visible_elements": ["short items: headings, form fields with labels, buttons, links, tables, cards"],'
    ' "unlabeled_or_unclear": ["controls whose purpose or label you cannot tell"],'
    ' "icon_only_controls": ["buttons/links that are only an icon, and what the icon looks like"],'
    ' "overlays_or_popups": ["banners, dialogs, chat widgets and what they cover"],'
    ' "cut_off_or_covered": ["content you could not read because it is cut off or covered"]}\n'
    "Keep every list short (max 15 items, each under 120 characters)."
)


def dismiss_consent(page: Page) -> Optional[str]:
    """Click the 'Accept' button of a cookie/consent banner. Returns its label, or None if there was none."""
    try:
        label = page.evaluate(_CONSENT_JS)
        if label:
            page.wait_for_timeout(600)
        return label or None
    except Exception:
        return None


def capture_tiles(page: Page, max_tiles: int = MAX_TILES) -> tuple[list[bytes], dict]:
    """Scroll through the page and take JPEG tiles. Returns (tiles, {"viewports_total", "tiles"})."""
    tiles: list[bytes] = []
    vh = page.evaluate("window.innerHeight") or 800
    total = page.evaluate("document.documentElement.scrollHeight") or vh
    step, y = max(int(vh * 0.85), 200), 0
    try:
        for i in range(max_tiles):
            page.evaluate(f"window.scrollTo(0, {y})")
            page.wait_for_timeout(450)           # lazy content / animations
            tiles.append(page.screenshot(type="jpeg", quality=70))
            if i == 0:
                page.evaluate(_HIDE_FIXED_JS)    # sticky header/chat widget must not repeat on every tile
            y += step
            total = page.evaluate("document.documentElement.scrollHeight") or total
            if y >= total - 20:
                break
    finally:
        try:
            page.evaluate(_SHOW_FIXED_JS)
            page.evaluate("window.scrollTo(0, 0)")
        except Exception:
            pass
    return tiles, {"viewports_total": round(total / vh, 1), "tiles": len(tiles)}


def notes_to_text(notes: dict, meta: dict) -> str:
    lines = []
    if meta.get("viewports_total", 0) > meta.get("tiles", 0) * 0.85 + 0.5:
        lines.append(f"(screenshots cover the first {meta['tiles']} screens of about {meta['viewports_total']}; "
                     "the rest of the page was not photographed - the DOM snapshot above still lists all of it)")
    for key, title in (("visible_elements", "Visible"), ("unlabeled_or_unclear", "UNCLEAR / unlabeled"),
                       ("icon_only_controls", "Icon-only controls"), ("overlays_or_popups", "Overlays / pop-ups"),
                       ("cut_off_or_covered", "Cut off / covered")):
        items = [str(x)[:120] for x in (notes.get(key) or [])][:15]
        if items:
            lines.append(f"{title}: " + " | ".join(items))
    return "\n".join(lines)[:MAX_NOTES_CHARS]


def describe_page(llm: Any, page: Page, *, model: Optional[str] = None, max_tiles: int = MAX_TILES) -> Optional[str]:
    """Visual notes as prompt text, or None if the LLM client has no vision or anything fails."""
    fn = getattr(llm, "vision_json", None)
    if fn is None:
        return None
    tiles, meta = capture_tiles(page, max_tiles)
    if not tiles:
        return None
    notes = fn(SYSTEM, "Describe these screenshots now. Return the JSON object.", tiles, model=model)
    if not isinstance(notes, dict):
        return None
    return notes_to_text(notes, meta) or None