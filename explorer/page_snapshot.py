"""explorer/page_snapshot.py - turn the live page into a compact, LLM-friendly snapshot.

capture_snapshot(page) runs one JS function in the page and returns a PageSnapshot:
  - .data            full structured dict (saved as JSON; used later for locators/links)
  - .to_prompt_text  compact text for the LLM (token-budgeted)

What is captured (visible elements only):
  headings, forms, interactive elements (links, buttons, inputs, selects, ...) with
  validation attributes (required/maxlength/pattern/...), candidate locators,
  tables (headers + row count), dialogs, alert/validation messages, visible text,
  and flags (iframes, canvas, shadow roots) that tell us where DOM-only analysis is weak.
Open shadow roots are walked; iframe contents and closed shadow roots are not.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import urlparse

from playwright.sync_api import Page

MAX_INTERACTIVE = 300
CHROME_REGIONS = {"nav", "header", "footer", "aside", "floating"}   # floating: fixed/sticky widgets (chat, help, cookies)


def element_signature(e: dict) -> str:
    """Stable identity of a control across pages (role | input type | label), used to spot shared page chrome."""
    loc = e.get("locator") or {}
    base = e.get("name") or e.get("vlabel") or e.get("testid") or loc.get("id") or loc.get("name_attr") or ""
    base = re.sub(r"\d+", "#", base.lower()).strip()[:60]
    return f"{e.get('role') or e.get('tag')}|{e.get('type') or ''}|{base}"


def is_chrome(e: dict) -> bool:
    """Header / nav / footer / sidebar control (the part of a page that repeats on every page)."""
    return e.get("region") in CHROME_REGIONS


def is_repeatable(e: dict) -> bool:
    """Controls that repeat across pages: page chrome, plus links and tabs (a tab bar or sub-menu drawn inside the
    page body, e.g. the same 'Details | Contacts | Job' tabs on every employee page)."""
    return is_chrome(e) or (e.get("role") in ("link", "tab") and bool(e.get("href")))

_SNAPSHOT_JS = r"""
(maxInteractive) => {
  const txt = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const SEL = 'a,button,input:not([type=hidden]),select,textarea,summary,[contenteditable=""],[contenteditable="true"],' +
    '[role=button],[role=link],[role=tab],[role=menuitem],[role=checkbox],[role=switch],[role=radio],[role=combobox],[role=textbox],[role=option]';
  const TESTID_ATTRS = ['data-testid', 'data-test', 'data-qa', 'data-cy', 'data-test-id'];

  const all = [];
  let shadowRoots = 0;
  const walk = (root) => {
    for (const el of root.querySelectorAll('*')) {
      all.push(el);
      if (el.shadowRoot) { shadowRoots++; walk(el.shadowRoot); }
    }
  };
  walk(document);

  const isVisible = (el) => {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0) return false;
    const r = el.getBoundingClientRect();
    return !(r.width === 0 && r.height === 0);
  };

  // text of a <label>, without the text of controls nested in it (a <select> inside a label would add all its options)
  const labelText = (l) => { const c = l.cloneNode(true); c.querySelectorAll('select,option,textarea,input,button').forEach(n => n.remove()); return c.textContent; };

  const nameOf = (el) => {
    const aria = el.getAttribute('aria-label');
    if (aria && txt(aria)) return txt(aria);
    const lb = el.getAttribute('aria-labelledby');
    if (lb) {
      const root = el.getRootNode();
      const t = lb.split(/\s+/).map(id => {
        const n = (root.getElementById ? root.getElementById(id) : null) || document.getElementById(id);
        return n ? n.textContent : '';
      }).join(' ');
      if (txt(t)) return txt(t);
    }
    if (el.labels && el.labels.length) {
      const t = txt(Array.from(el.labels).map(labelText).join(' '));
      if (t) return t;
    }
    const tag = el.tagName.toLowerCase();
    if (tag === 'input' && ['submit', 'button', 'reset'].includes(el.type)) return txt(el.value);
    if (tag === 'img') return txt(el.alt);
    // a dropdown's text is the list of its options ("CHECKING SAVINGS"), not its name
    if (tag === 'select' || tag === 'input' || tag === 'textarea')
      return txt(el.getAttribute('title') || el.getAttribute('placeholder') || '');
    const t = txt(el.innerText || el.textContent);
    if (t) return t.slice(0, 80);
    return txt(el.getAttribute('title') || el.getAttribute('placeholder') || el.getAttribute('alt') || '');
  };

  // Many apps draw the label next to the field without linking it (<label> without for=, or a styled <div>).
  // Find the one label in the field's own small container. Used for test case wording only, never for locators.
  const FIELD_SEL = 'input:not([type=hidden]),select,textarea,[contenteditable=""],[contenteditable="true"],[role=combobox],[role=textbox]';
  const groupLabel = (el) => {
    let cur = el.parentElement;
    for (let d = 0; cur && d < 4 && cur !== document.body; d++, cur = cur.parentElement) {
      if (cur.querySelectorAll(FIELD_SEL).length > 1) return '';   // container of several fields: no single label
      const lab = Array.from(cur.querySelectorAll('label,legend,[class*="label" i]'))
        .find(l => !l.contains(el) && !l.querySelector(FIELD_SEL) && txt(labelText(l)) && txt(labelText(l)).length <= 50);
      if (lab) return txt(labelText(lab)).replace(/\s*\*$/, '');   // "Username *" -> "Username"
    }
    return '';
  };
  // Older and table-based forms put the label in the cell on the left (<td>Payee Name:</td><td><input>) or in a
  // line of text just above / before the field. The nearest text before the field, if no other field is between.
  const cleanLabel = (t) => txt(t).replace(/[\s:*]+$/, '').replace(/^[\s*]+/, '');
  const precedingText = (el) => {
    let cur = el;
    for (let d = 0; cur && d < 4 && cur !== document.body; d++) {
      for (let s = cur.previousSibling, k = 0; s && k < 6; s = s.previousSibling, k++) {
        if (s.nodeType === 3) { const t = cleanLabel(s.textContent); if (t) return t.length <= 50 ? t : ''; continue; }
        if (s.nodeType !== 1) continue;
        if (s.matches(FIELD_SEL) || s.querySelector(FIELD_SEL) || s.matches('button,a,[role=button]')) return '';
        if (!isVisible(s)) continue;
        const t = cleanLabel(s.innerText);
        if (t) return t.length <= 50 ? t : '';
      }
      cur = cur.parentElement;
      if (!cur || cur.matches('form,fieldset,table,body')) break;
    }
    return '';
  };
  // Icon-only buttons: what the icon means, from class names / title of the button and its icon.
  const ICONS = [[/trash|delete|remove|bin\b/, 'Delete'], [/pencil|edit/, 'Edit'], [/\bplus\b|add/, 'Add'],
    [/\beye\b|view|preview/, 'View'], [/search|magnif/, 'Search'], [/close|times|\bx\b|cancel/, 'Close'],
    [/download/, 'Download'], [/upload/, 'Upload'], [/print/, 'Print'], [/copy|duplicate/, 'Copy'],
    [/filter|funnel/, 'Filter'], [/settings|gear|cog/, 'Settings'], [/bars|hamburger|menu/, 'Menu'],
    [/user|person|profile|avatar/, 'Profile'], [/bell|notif/, 'Notifications'], [/help|question/, 'Help'],
    [/arrow-left|chevron-left|prev/, 'Previous'], [/arrow-right|chevron-right|next/, 'Next'],
    [/caret|chevron|arrow-down|dropdown/, 'Expand']];
  const iconHint = (el) => {
    const bits = [el.className && el.className.baseVal !== undefined ? el.className.baseVal : el.className,
      el.getAttribute('title'), el.getAttribute('data-icon'), el.getAttribute('name')];
    el.querySelectorAll('i,svg,span,use,img').forEach(n => {
      bits.push(n.getAttribute('class'), n.getAttribute('data-icon'), n.getAttribute('href'), n.getAttribute('xlink:href'), n.getAttribute('alt'));
    });
    const hay = bits.filter(Boolean).join(' ').toLowerCase();
    for (const [re, word] of ICONS) if (re.test(hay)) return word + ' icon';
    return '';
  };
  const visualLabel = (el, name, role) => {
    const isField = el.matches(FIELD_SEL);
    if (isField) {
      const hasRealLabel = el.getAttribute('aria-label') || el.getAttribute('aria-labelledby') || (el.labels && el.labels.length);
      if (hasRealLabel) return '';
      return groupLabel(el) || (name ? '' : precedingText(el));
    }
    if (!name && (role === 'button' || role === 'link' || role === 'menuitem' || role === 'tab')) return iconHint(el);
    return '';
  };
  const isSuggest = (el) => el.matches('input,[role=combobox],[role=textbox]') && !!(
    el.getAttribute('aria-autocomplete') || el.getAttribute('list') ||
    (el.getAttribute('role') === 'combobox' && el.tagName === 'INPUT') ||
    el.closest('[class*="autocomplete" i],[class*="typeahead" i],[class*="suggest" i],[class*="combobox" i]'));

  const roleOf = (el) => {
    const r = el.getAttribute('role');
    if (r) return r;
    const tag = el.tagName.toLowerCase();
    if (tag === 'a') return 'link';
    if (tag === 'button' || tag === 'summary') return 'button';
    if (tag === 'select') return 'combobox';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'input') {
      const t = (el.type || 'text').toLowerCase();
      if (t === 'checkbox') return 'checkbox';
      if (t === 'radio') return 'radio';
      if (['submit', 'button', 'reset', 'image'].includes(t)) return 'button';
      if (t === 'range') return 'slider';
      if (t === 'number') return 'spinbutton';
      if (t === 'search') return 'searchbox';
      if (t === 'password') return 'password';   // no ARIA role: locate by label/placeholder/testid
      if (t === 'file') return 'file';
      return 'textbox';
    }
    if (el.isContentEditable) return 'textbox';
    return null;
  };

  const regionOf = (el) => {
    const r = el.closest('nav,[role=navigation],header,footer,aside,main,dialog,[role=dialog],[role=alertdialog]');
    if (!r) return null;
    const role = r.getAttribute('role');
    if (role === 'navigation') return 'nav';
    if (role) return role;
    return r.tagName.toLowerCase();
  };

  // a control inside a fixed / sticky box that is not a dialog: chat bubble, help button, cookie bar, feedback tab
  const isFloating = (el) => {
    for (let cur = el, d = 0; cur && cur !== document.body && d < 12; cur = cur.parentElement, d++) {
      const pos = getComputedStyle(cur).position;
      if (pos === 'fixed' || pos === 'sticky') return true;
    }
    return false;
  };
  const regionOrTop = (el) => {
    const r = regionOf(el);
    if (r && r !== 'main') return r;
    if (isFloating(el)) return 'floating';
    return r || (((el.getBoundingClientRect().top + window.scrollY) < 90) ? 'header' : null);
  };
  // one of several look-alike items (product cards, posts, search results, table rows): its words are data
  const sigOf = (n) => n.tagName + '.' + (typeof n.className === 'string' ? n.className.trim().split(/\s+/).sort().join('.') : '');
  const itemOf = (el) => {
    for (let cur = el, d = 0; cur && cur.parentElement && cur !== document.body && d < 7; cur = cur.parentElement, d++) {
      if (['MAIN', 'FORM', 'BODY', 'HTML'].includes(cur.tagName)) return null;
      const sig = sigOf(cur);
      const same = Array.from(cur.parentElement.children).filter(c => sigOf(c) === sig && c.innerText && c.innerText.trim());
      if (same.length >= 3) return cur;
    }
    return null;
  };

  // generated ids (uuid, react :r1:, ember123, mat-input-4, long numbers): different on the next page load
  const volatileId = (id) => !!id && (/^[0-9a-f]{8}-[0-9a-f]{4}-/i.test(id) || /^:.*:$|^«.*»$/.test(id) ||
    /^(ember|ext-gen|yui_|ui-id-|mat-[a-z-]+-|react-select-|headlessui-|radix-|downshift-|cdk-|mui-|rc_|uid-?|gwt-uid-)\d/i.test(id) ||
    /\d{5,}/.test(id) || /^[0-9a-f]{16,}$/i.test(id));
  const stableId = (el) => (el.id && !volatileId(el.id)) ? el.id : null;
  const cssPath = (el) => {
    if (stableId(el) && document.querySelectorAll('#' + CSS.escape(el.id)).length === 1) return '#' + CSS.escape(el.id);
    const parts = [];
    let cur = el;
    for (let d = 0; cur && cur.nodeType === 1 && d < 5; d++) {
      let part = cur.tagName.toLowerCase();
      if (stableId(cur)) { parts.unshift(part + '#' + CSS.escape(cur.id)); break; }
      const nm = cur.getAttribute('name');
      if (nm && d === 0) {
        part += '[name="' + nm.replace(/"/g, '\\"') + '"]';
      } else if (cur.parentElement) {
        const sib = Array.from(cur.parentElement.children).filter(c => c.tagName === cur.tagName);
        if (sib.length > 1) part += ':nth-of-type(' + (sib.indexOf(cur) + 1) + ')';
      }
      parts.unshift(part);
      cur = cur.parentElement;
    }
    return parts.join(' > ');
  };

  // ---- interactive elements ----
  const elRefs = [];
  const elements = [];
  let truncated = false;
  for (const el of all) {
    if (!el.matches(SEL) || !isVisible(el)) continue;
    if (elements.length >= maxInteractive) { truncated = true; break; }
    const tag = el.tagName.toLowerCase();
    const type = tag === 'input' ? (el.type || 'text').toLowerCase() : null;
    const role = roleOf(el);
    const name = nameOf(el);
    let testid = null;
    for (const a of TESTID_ATTRS) { if (el.getAttribute(a)) { testid = el.getAttribute(a); break; } }
    const attrs = {};
    for (const a of ['required', 'disabled', 'readonly', 'multiple']) { if (el[a] === true) attrs[a] = true; }
    for (const a of ['maxlength', 'minlength', 'pattern', 'min', 'max', 'step', 'autocomplete', 'placeholder', 'accept']) {
      const v = el.getAttribute(a);
      if (v !== null && v !== '') attrs[a] = v;
    }
    if (el.getAttribute('aria-invalid')) attrs.aria_invalid = el.getAttribute('aria-invalid');
    if (isSuggest(el)) attrs.suggest = true;
    if (el.getAttribute('aria-expanded')) attrs.aria_expanded = el.getAttribute('aria-expanded');
    if (type === 'checkbox' || type === 'radio') attrs.checked = !!el.checked;
    if (['text', 'email', 'search', 'tel', 'url', 'number'].includes(type) && el.value) attrs.value = el.value.slice(0, 40);
    const item = regionOrTop(el) && regionOrTop(el) !== 'main' ? null : itemOf(el);
    if (item && !el.closest('form')) attrs.item = true;
    if (tag === 'select') {
      attrs.options = Array.from(el.options).slice(0, 25).map(o => txt(o.text));
      attrs.selected = el.selectedOptions.length ? txt(el.selectedOptions[0].text) : null;
    }
    const rec = {
      id: 'e' + (elements.length + 1),
      tag, type, role, name,
      vlabel: visualLabel(el, name, role) || null,
      vtext: ((el.innerText || el.value || '') + '').replace(/\s+/g, ' ').trim().slice(0, 60) || null,   // text a person SEES on it (null: icon only)
      href: (tag === 'a' && el.getAttribute('href')) ? el.href : null,
      attrs,
      region: regionOrTop(el),
      testid,
      locator: {
        testid,
        role: (role && role !== 'password' && role !== 'file' && !(tag === 'a' && !el.hasAttribute('href'))) ? role : null,
        name: name || null,
        label: (el.labels && el.labels.length) ? txt(labelText(el.labels[0])) : null,
        placeholder: el.getAttribute('placeholder') || null,
        id: stableId(el),
        name_attr: el.getAttribute('name') || null,
        css: cssPath(el),
      },
      form: null,
    };
    elRefs.push(el);
    elements.push(rec);
  }

  // ---- forms ----
  const forms = [];
  const formEls = all.filter(e => e.tagName === 'FORM' && isVisible(e));
  formEls.forEach((f, i) => {
    const fields = [];
    elements.forEach((rec, k) => { if (elRefs[k].form === f) { rec.form = i + 1; fields.push(rec.id); } });
    const act = f.getAttribute('action');
    let action = null;
    try { action = new URL(act === null ? location.href : act, location.href).href; } catch (e) { action = null; }
    forms.push({
      index: i + 1, id: f.getAttribute('id') || null, name: f.getAttribute('name') || null,
      action, method: (f.getAttribute('method') || 'get').toLowerCase(), fields,
    });
  });

  // ---- headings ----
  const headings = all.filter(e => /^H[1-4]$/.test(e.tagName) || e.getAttribute('role') === 'heading')
    .filter(isVisible).slice(0, 30)
    .map(h => ({ level: /^H[1-4]$/.test(h.tagName) ? Number(h.tagName[1]) : Number(h.getAttribute('aria-level') || 2), text: txt(h.innerText).slice(0, 100) }))
    .filter(h => h.text);

  // ---- tables ----
  const tables = all.filter(e => e.tagName === 'TABLE' && isVisible(e)).slice(0, 10).map(t => ({
    caption: t.caption ? txt(t.caption.innerText).slice(0, 80) : null,
    headers: Array.from(t.querySelectorAll('th')).slice(0, 15).map(th => txt(th.innerText).slice(0, 40)).filter(Boolean),
    rows: t.querySelectorAll('tbody tr').length || Math.max(0, t.querySelectorAll('tr').length - 1),
  }));

  // ---- data cells: what the tables / grids currently hold (names, ids, dates). Data, not the page's UI:
  // checks must not depend on it. <table> and ARIA grids (div-based tables of most app frameworks).
  const cells = [];
  const cellEls = all.filter(e => e.matches('tbody td, [role=row] [role=cell], [role=row] [role=gridcell]') && isVisible(e));
  for (const c of cellEls) {
    const t = txt(c.innerText).slice(0, 80);
    if (t && !cells.includes(t)) cells.push(t);
    if (cells.length >= 150) break;
  }
  // the lines of repeated items (cards, posts, results) are data too
  const items = new Set();
  for (const el of all) {
    if (items.size >= 40 || !el.matches('a,button,img,h2,h3,h4,h5') || !isVisible(el) || el.closest('form,nav,header,footer,aside')) continue;
    const it = itemOf(el);
    if (it) items.add(it);
  }
  for (const it of items) {
    for (const line of (it.innerText || '').split('\n')) {
      const t = txt(line).slice(0, 80);
      if (t && !cells.includes(t) && cells.length < 300) cells.push(t);
    }
  }

  // ---- dialogs ----
  const dialogs = all.filter(e => (e.matches('dialog[open],[role=dialog],[role=alertdialog],[aria-modal="true"]')) && isVisible(e))
    .slice(0, 5).map(d => ({ name: nameOf(d).slice(0, 80), text: txt(d.innerText).slice(0, 200) }));

  // ---- alerts / validation messages ----
  const ALERT_SEL = '[role=alert],[role=status],[aria-live=assertive],[aria-live=polite],' +
    '.error,.alert,.invalid-feedback,.error-message,[class*="error" i],[class*="alert" i],[class*="toast" i]';
  const seen = new Set();
  const messages = [];
  for (const e of all) {
    if (messages.length >= 10) break;
    if (!e.matches(ALERT_SEL) || !isVisible(e)) continue;
    if (e.matches('input,select,textarea,form,body,html,main')) continue;
    const t = txt(e.innerText);
    if (!t || t.length > 200 || seen.has(t)) continue;
    seen.add(t);
    messages.push(t);
  }

  const body = document.body;
  const text = body ? txt(body.innerText) : '';
  return {
    url: location.href,
    title: document.title,
    lang: document.documentElement.lang || null,
    headings, forms, elements, tables, dialogs, messages, cells,
    text_excerpt: text.slice(0, 3000),
    text_length: text.length,
    flags: {
      iframes: document.querySelectorAll('iframe').length,
      canvas: document.querySelectorAll('canvas').length,
      shadow_roots: shadowRoots,
      elements_truncated: truncated,
      total_dom_nodes: all.length,
    },
  };
}
"""


@dataclass
class PageSnapshot:
    data: dict[str, Any]

    @property
    def url(self) -> str:
        return self.data["url"]

    @property
    def title(self) -> str:
        return self.data["title"]

    @property
    def elements(self) -> list[dict]:
        return self.data["elements"]

    def to_dict(self) -> dict[str, Any]:
        return self.data

    def to_prompt_text(self, max_chars: int = 14000, shared: Optional[set[str]] = None,
                       shared_ids: Optional[set[str]] = None) -> str:
        """Compact text view for the LLM. Elements are cut first if over budget.

        shared: element signatures already covered on earlier pages; matching header/footer/nav
        controls are tagged [SHARED] so the LLM does not write the same tests again.
        """
        d = self.data
        origin = urlparse(d["url"]).netloc

        def short_href(href: str | None) -> str:
            if not href:
                return ""
            p = urlparse(href)
            if p.netloc == origin:
                return (p.path or "/") + (f"?{p.query}" if p.query else "")
            return href

        head: list[str] = [f"PAGE: {d['title']!r}  URL: {d['url']}"]
        if d["headings"]:
            head.append("HEADINGS: " + " | ".join(f"h{h['level']} {h['text']}" for h in d["headings"]))
        for f in d["forms"]:
            head.append(
                f"FORM #{f['index']}: id={f['id']} method={f['method']} action={short_href(f['action'])} "
                f"fields={','.join(f['fields'])}"
            )

        el_lines: list[str] = []
        for e in d["elements"]:
            parts = [f"[{e['id']}] {e['role'] or e['tag']} {e['name']!r}"]
            if e.get("vlabel") and e.get("vlabel") != e.get("name"):
                parts.append(f"label={e['vlabel']!r}")
            if e["tag"] == "input" and e["type"]:
                parts.append(f"type={e['type']}")
            for k, v in e["attrs"].items():
                if v is True:
                    parts.append(k)
                elif k == "options":
                    parts.append("options=" + "/".join(v[:12]) + ("/..." if len(v) > 12 else ""))
                else:
                    parts.append(f"{k}={v}")
            if e["href"]:
                parts.append("->" + short_href(e["href"]))
            if e.get("dup"):
                parts.append(f"(#{e['dup'][0]} of {e['dup'][1]} with this name)")
            if e["region"]:
                parts.append(f"region={e['region']}")
            if e["form"]:
                parts.append(f"form={e['form']}")
            if e["testid"]:
                parts.append(f"testid={e['testid']}")
            if (shared and is_repeatable(e) and element_signature(e) in shared) or (shared_ids and e["id"] in shared_ids):
                parts.append("[SHARED]")
            el_lines.append(" ".join(parts))

        tail: list[str] = []
        for t in d["tables"]:
            tail.append(f"TABLE: headers={t['headers']} rows={t['rows']}")
        for dlg in d["dialogs"]:
            tail.append(f"DIALOG: {dlg['name']!r} text={dlg['text']!r}")
        if d["messages"]:
            tail.append("VISIBLE MESSAGES: " + " | ".join(d["messages"]))
        fl = d["flags"]
        tail.append(
            f"FLAGS: iframes={fl['iframes']} canvas={fl['canvas']} shadow_roots={fl['shadow_roots']} "
            f"elements_truncated={fl['elements_truncated']}"
        )

        fixed = "\n".join(head + tail)
        budget = max_chars - len(fixed) - 200
        kept: list[str] = []
        used = 0
        for line in el_lines:
            if used + len(line) + 1 > budget:
                kept.append(f"... {len(el_lines) - len(kept)} more elements omitted (token budget)")
                break
            kept.append(line)
            used += len(line) + 1

        out = "\n".join(head) + "\nELEMENTS:\n" + "\n".join(kept) + "\n" + "\n".join(tail)
        room = max_chars - len(out) - 30
        if room > 200 and d["text_excerpt"]:
            out += "\nVISIBLE TEXT: " + d["text_excerpt"][:room]
        return out


def capture_snapshot(page: Page, *, max_interactive: int = MAX_INTERACTIVE) -> PageSnapshot:
    data = page.evaluate(_SNAPSHOT_JS, max_interactive)
    _strip_sessions(data)
    _mark_duplicates(data["elements"])
    return PageSnapshot(data=data)


def _mark_duplicates(elements: list[dict]) -> None:
    """Several controls with the same role and name (e.g. an 'Edit' link in every table row): give each its
    position, so locators and test case labels can tell them apart. locator['nth'] is 0-based."""
    groups: dict[tuple, list[dict]] = {}
    for e in elements:
        if e.get("name"):
            groups.setdefault((e.get("role") or e.get("tag"), e["name"]), []).append(e)
    for group in groups.values():
        if len(group) > 1:
            for i, e in enumerate(group):
                e["dup"] = [i + 1, len(group)]
                e["locator"]["nth"] = i


def _strip_sessions(data: dict) -> None:
    """Addresses without the session id the server wrote into them: the page, its links and its forms."""
    from explorer.fingerprint import strip_session
    data["url"] = strip_session(data.get("url")) or data.get("url")
    for e in data.get("elements", []):
        if e.get("href"):
            e["href"] = strip_session(e["href"])
    for f in data.get("forms", []):
        if f.get("action"):
            f["action"] = strip_session(f["action"])
