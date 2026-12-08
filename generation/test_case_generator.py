"""generation/test_case_generator.py - snapshot in, validated test cases out.

The LLM writes the test cases; THIS code decides what is acceptable:
  - schema validation, element ids must exist in the snapshot
  - locators/labels are copied from the snapshot (not trusted from the LLM)
  - destructive clicks, hard-coded secrets in positive tests, external navigation -> rejected
  - checks that quote a URL/text not present in the snapshot are dropped
  - trust flags enforced (assumed / low confidence => needs_review; fake business_doc => assumed)
  - ids, page metadata and {{PAGE_URL}} are filled in deterministically
Rejected cases are returned with reasons instead of silently disappearing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional
from urllib.parse import urlsplit

from pydantic import ValidationError

from core.llm_client import LLMClient
from explorer.fingerprint import fingerprint_snapshot, route_template
from explorer.link_discovery import _host
from explorer.page_snapshot import PageSnapshot, element_signature, is_repeatable
from explorer.safety import is_destructive
from generation.prompts import SYSTEM_PROMPT, build_user_message
from generation.schema import (
    ACTIONS_NEED_TARGET, ACTIONS_NEED_VALUE, CHECKS_NEED_TARGET, CHECKS_NEED_VALUE,
    Check, GeneratedTestCase, Step, repeat_parts,
)

MAX_CASES_PER_PAGE = 20
MAX_NAV_CASES = 2          # click-through navigation tests per page; the other links are checked together
MAX_LINKS_IN_LINK_CASE = 12
# an expected result that talks about what the application DOES after a submit is business behaviour
_OUTCOME_RE = re.compile(r"\b(success\w*|submitted|saved|accepted|created|updated|redirect\w*|taken (away )?(to|from)|leaves? the)\b", re.I)
_NEGATIVE_OUTCOME_RE = re.compile(r"\bnot (be )?(submitted|saved|accepted|created|updated)|\brejected\b|\bblocked\b|\bprevented\b", re.I)
_DATA_RE = re.compile(r"\b(row|rows|record|records|entry|entries)\b", re.I)
_PASSWORD_CLAIM_RE = re.compile(r"password\s+(field|input|box)|masked|obscur|type\s*=\s*password", re.I)
_PLACEHOLDER = re.compile(r"^\{\{[A-Z_]+\}\}$")
# a record count or similar data that changes: "(9) Records Found", "12 results"
_COUNT_RE = re.compile(r"\(\s*\d+\s*\)|\b\d+\s+(records?|results?|items?|entries|rows?|employees?|users?)\b", re.I)
_REJECT_RE = re.compile(r"invalid|error|reject|not (be )?(submitted|accepted|performed|saved)|validation|must be|required", re.I)
# a test that expects nothing to be found / the value to be refused
_NO_MATCH_RE = re.compile(r"\bno (matching )?(records?|results?|matches|suggestions?|employees?|data)\b|not found|"
                          r"non[- ]?existing|does(n't| not) exist|\binvalid\b|\brejected\b", re.I)
_SEARCH_RE = re.compile(r"\b(search\w*|filter\w*|look\s?up|find)\b", re.I)
# fields whose value must be unique when a record is saved (an id, a user name, an e-mail)
# "code" is left out on purpose: postal / zip / promo / area / country codes are not unique per record
_UNIQUE_FIELD_RE = re.compile(r"\b(id|user\s?name|login|e-?mail|sku|slug)\b", re.I)
_SAVE_RE = re.compile(r"\b(save|create|add|submit|register|sign\s?up|confirm)\b", re.I)
_UPLOAD_CLAIM_RE = re.compile(r"\b(file|photo|image|picture|video|document|resume|cv|attachment)s?\b[^.]{0,40}?"
                              r"\b(is |are |gets? |been )?(uploaded|attached)\b", re.I)
UNIQUE = "{{UNIQUE}}"
# a field that holds a date even when its placeholder does not say the format ("From", "To", "Start", "Birthday")
_BROWSER_DATE_TYPES = {"date": re.compile(r"^\d{4}-\d{2}-\d{2}$"), "month": re.compile(r"^\d{4}-\d{2}$"),
                       "week": re.compile(r"^\d{4}-W\d{2}$"), "time": re.compile(r"^\d{2}:\d{2}(:\d{2})?$"),
                       "datetime-local": re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")}
_BROWSER_DATE_EXAMPLE = {"date": "2026-01-31", "month": "2026-01", "week": "2026-W05", "time": "09:30",
                         "datetime-local": "2026-01-31T09:30"}
_DATEISH_RE = re.compile(r"\b(date|dob|birth\w*|from|to|start|end|expir\w*|valid\w*|deadline|due|until|since|joined|"
                         r"issued|renewal|commence\w*|check[- ]?(in|out)|departure|arrival)\b", re.I)
# texts that change by themselves: versions, years, dates, times, money, empty-state messages
_VOLATILE_RE = re.compile(r"\bv?\d+\.\d+(\.\d+)*\b|©|\b(19|20)\d{2}\b|\d{1,2}:\d{2}|[$€£¥₹]\s?\d|\d\s?(usd|eur|pkr|inr)\b|"
                          r"\bno \w+( \w+)? (found|available|yet|to show|to display)\b|^\s*no (records?|posts?|results?|data|items?|entries)\b|"
                          r"\bthere (are|is) no\b|\bnothing (found|here|to show)\b|\b(empty|is empty)\b", re.I)
# clicks that change data that already exists or reach people/money; a person decides before these run
_COMMIT_RE = re.compile(r"\b(approve|reject|decline|archive|deactivate|disable|terminate|suspend|block|withdraw|refund|"
                        r"transfer|pay|checkout|check out|place order|purchase|buy|book|publish|post|send|invite|"
                        r"cancel (request|order|booking|leave|subscription)|apply now|apply for|submit (application|request)|"
                        r"open (a |new )?account|request (a )?loan)\b", re.I)
# a form that opens with the user's own data already in it is an edit form: saving it overwrites that data
_OVERWRITE_RE = re.compile(r"\b(save|update|submit|confirm|apply|change)\b", re.I)
_RECORD_URL_RE = re.compile(r"/(\d+|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{24})(/|$)", re.I)
_SUGGEST_CLAIM_RE = re.compile(r"suggest|autocomplete|auto-complete|hints?|dropdown|drop-down|list of (matching )?\w+ (appears|is shown|is displayed)", re.I)
CHANGES_DATA_NOTE = "Changes data on the site: run it on a test environment"
_DATE_TOKEN = {"yyyy": "%Y", "yy": "%y", "mm": "%m", "dd": "%d"}
_DATE_PH_RE = re.compile(r"^\s*(yyyy|yy|mm|dd)([-/. ])(yyyy|yy|mm|dd)\2(yyyy|yy|mm|dd)\s*$", re.I)
_DATE_VALUE_RE = re.compile(r"^\s*\d{1,4}[-/. ]\d{1,4}[-/. ]\d{1,4}\s*$")
_FIELD_KIND = {
    "textbox": "field", "password": "field", "searchbox": "field", "spinbutton": "field",
    "button": "button", "link": "link", "checkbox": "checkbox", "radio": "radio option",
    "combobox": "dropdown", "file": "file input", "tab": "tab", "menuitem": "menu item",
}


@dataclass
class GenerationResult:
    cases: list[GeneratedTestCase] = field(default_factory=list)
    rejected: list[dict[str, Any]] = field(default_factory=list)   # {"title", "reasons"}
    warnings: list[str] = field(default_factory=list)
    page_name: str = ""
    page_summary: str = ""
    page_key: str = ""


def _plain(el: dict) -> str:
    """The words a person reads as the field's name: 'Email address *' -> 'email address'."""
    t = el.get("vlabel") or el.get("name") or (el.get("attrs") or {}).get("placeholder") or ""
    return re.sub(r"[*:]+", " ", t).strip().lower()


def _mentions(el: dict, text: str) -> bool:
    p = _plain(el)
    return bool(p) and p in text.lower()


def _label(el: dict) -> str:
    kind = _FIELD_KIND.get(el.get("role") or "", el.get("tag") or "element")
    if el.get("vlabel"):                     # the label a user sees next to the field / what an icon button means
        dup = f" (#{el['vdup'][0]} of {el['vdup'][1]})" if el.get("vdup") else ""
        return f"the '{el['vlabel']}' {kind}{dup}"
    if not el.get("name"):                   # icon-only / unlabeled control: say so instead of showing a code as its name
        loc = el.get("locator") or {}
        if el.get("testid") or loc.get("id"):
            return f"the unlabeled {kind} (id '{el.get('testid') or loc.get('id')}')"
        if loc.get("name_attr"):
            return f"the unlabeled {kind} (name '{loc['name_attr']}')"
        return f"the unlabeled {kind} (id '{el['id']}')"
    dup = f" (#{el['dup'][0]} of {el['dup'][1]})" if el.get("dup") else ""
    return f"the '{el['name']}' {kind}{dup}"


def _mark_visual_duplicates(elements: list[dict]) -> None:
    """Two fields with the same visual label (e.g. 'From' twice): number them like duplicate names."""
    groups: dict[tuple, list[dict]] = {}
    for e in elements:
        if e.get("vlabel"):
            groups.setdefault((e.get("role") or e.get("tag"), e["vlabel"]), []).append(e)
    for group in groups.values():
        for i, e in enumerate(group):
            e["vdup"] = [i + 1, len(group)] if len(group) > 1 else None


def _date_format(el: dict) -> Optional[tuple[str, str]]:
    """(strptime format, placeholder) of a date field, from its placeholder pattern or type=date."""
    ph = str((el.get("attrs") or {}).get("placeholder") or "")
    m = _DATE_PH_RE.match(ph)
    if m:
        parts = [m.group(1).lower(), m.group(3).lower(), m.group(4).lower()]
        if sorted(parts) in (["dd", "mm", "yyyy"], ["dd", "mm", "yy"]):
            return m.group(2).join(_DATE_TOKEN[p] for p in parts), ph.strip()
    if el.get("type") == "date":
        return "%Y-%m-%d", "yyyy-mm-dd"
    return el.get("_inferred_date")


def _infer_date_fields(elements: list[dict]) -> None:
    """Date pickers often show 'From' / 'To' / nothing as placeholder. When the page has date fields that DO
    show their format, a text field whose label says it is a date ('From', 'Date of Birth', 'Expiry') uses
    the same format."""
    fmts = [f for f in (_date_format(e) for e in elements if not e.get("_inferred_date")) if f]
    if not fmts:
        return
    common = max(set(fmts), key=fmts.count)
    for e in elements:
        if _date_format(e) or e.get("tag") != "input" or (e.get("type") or "text") not in ("text", "search", ""):
            continue
        words = " ".join(filter(None, [e.get("vlabel"), e.get("name"), (e.get("attrs") or {}).get("placeholder")]))
        if _DATEISH_RE.search(words) and not (e.get("attrs") or {}).get("suggest"):
            e["_inferred_date"] = common


def _invalid_date(fmt: str) -> str:
    """A value in the field's format that is not a real date: day 32 and month 13."""
    parts = {"%Y": "2026", "%y": "26", "%m": "13", "%d": "32"}
    out = fmt
    for k, v in parts.items():
        out = out.replace(k, v)
    return out


def _is_date(value: str, fmt: str) -> bool:
    try:
        datetime.strptime(value.strip(), fmt)
        return True
    except ValueError:
        return False


def _compatible(action: str, el: dict) -> bool:
    """Does this action make sense on this element? Guards against the LLM mixing up element ids."""
    tag, typ, role = el.get("tag"), (el.get("type") or ""), el.get("role") or ""
    if action in ("fill", "clear"):
        if tag == "textarea" or role == "textbox":
            return True
        return tag == "input" and typ not in {"checkbox", "radio", "submit", "button", "reset", "image", "file", "range"}
    if action == "select_option":
        return tag == "select" or role == "combobox"
    if action in {"check", "uncheck"}:
        return role in {"checkbox", "radio", "switch"}
    return True


def _attr_actual(el: dict, attribute: str) -> Optional[str]:
    """What the snapshot says an attribute of this element is (None = unknown, cannot verify)."""
    a = (attribute or "").lower()
    attrs, loc = el.get("attrs") or {}, el.get("locator") or {}
    if a == "type":
        return el.get("type")
    if a == "href":
        return el.get("href")
    if a == "id":
        return loc.get("id")
    if a == "name":
        return loc.get("name_attr")
    if a in attrs and attrs[a] is not True:
        return str(attrs[a])
    return None


def _same(a: str, b: str) -> bool:
    return a.strip().rstrip("/").lower() == b.strip().rstrip("/").lower()


_PRIORITY_RANK = {"high": 0, "medium": 1, "low": 2}
_PRESENCE_CHECKS = {"element_visible", "element_enabled", "element_disabled"}
MAX_LOOK_CHECKS = 24


def _is_presence_case(c: GeneratedTestCase) -> bool:
    """'Open the page and look' test: no action, only visible / enabled / disabled / text checks."""
    return (c.type in ("ui", "positive") and len(c.steps) == 1 and c.steps[0].action == "navigate" and bool(c.checks)
            and all((k.check in _PRESENCE_CHECKS and k.target) or (k.check == "text_visible" and k.value)
                    for k in c.checks))


def _merge_presence_cases(cases: list[GeneratedTestCase], warnings: list[str]) -> list[GeneratedTestCase]:
    """Several 'X is visible' / 'Y is enabled' test cases -> one test case with all those checks."""
    group = [c for c in cases if _is_presence_case(c)]
    if len(group) < 2:
        return cases
    checks, seen = [], set()
    for c in group:
        for k in c.checks:
            key = (k.check, k.target, (k.value or "").lower())
            if key not in seen and len(checks) < MAX_LOOK_CHECKS:
                seen.add(key)
                checks.append(k)
    visible = [k.target_label or k.target for k in checks if k.check == "element_visible"]
    enabled = [k.target_label or k.target for k in checks if k.check == "element_enabled"]
    disabled = [k.target_label or k.target for k in checks if k.check == "element_disabled"]
    texts = [f"'{k.value}'" for k in checks if k.check == "text_visible"]
    parts = []
    if visible:
        parts.append("visible: " + ", ".join(visible))
    if enabled:
        parts.append("enabled: " + ", ".join(enabled))
    if disabled:
        parts.append("disabled: " + ", ".join(disabled))
    if texts:
        parts.append("texts shown: " + ", ".join(texts))
    merged = group[0].model_copy(update={
        "type": "ui",
        "title": "Page shows its key elements" if (texts or disabled) else
                 ("Key page elements are visible and enabled" if enabled else "Key page elements are visible"),
        "checks": checks,
        "expected_result": "The following are " + "; ".join(parts) + ".",
        "priority": min((c.priority for c in group), key=lambda p: _PRIORITY_RANK[p]),
        "source": "dom_fact", "confidence": "high", "needs_review": any(c.needs_review for c in group),
    })
    out, placed = [], False
    for c in cases:
        if c in group:
            if not placed:
                out.append(merged)
                placed = True
            continue
        out.append(c)
    warnings.append(f"merged {len(group)} single-element presence tests into one")
    return out


def _no_real_href(el: dict) -> bool:
    h = (el.get("href") or "").strip().lower()
    return not h or h.endswith("#") or h.startswith("javascript:")


def _flag_unverifiable_outcome(case: GeneratedTestCase, elements: dict[str, dict], warnings: list[str]) -> None:
    """What the application does after a submit (success, redirect, saved) is business behaviour: the page
    cannot prove it, so such a result is an assumption whatever the LLM claimed. Same for over-length input:
    a browser may truncate the text instead of showing an error."""
    if case.source not in ("dom_fact", "convention", "observed"):
        return
    text = case.expected_result
    reason = ""
    if case.type == "navigation" and any(
            s.action == "click" and elements.get(s.target or "") and _no_real_href(elements[s.target]) for s in case.steps):
        reason = "the clicked element has no real link target in the page (JavaScript) - where it leads is unknown"
    elif case.type in ("ui", "positive") and _DATA_RE.search(text) and ("'" in text or '"' in text):
        reason = "depends on the data currently shown in the table"
    elif case.type in ("positive", "validation", "negative") and _OUTCOME_RE.search(text) and not _NEGATIVE_OUTCOME_RE.search(text):
        reason = "result depends on how the application handles the submit"
    else:
        for s in case.steps:
            rp = repeat_parts(s.value) if s.action == "fill" else None
            el = elements.get(s.target or "") if rp else None
            ml = ((el or {}).get("attrs") or {}).get("maxlength")
            if rp and str(ml).isdigit() and rp[1] > int(ml) and re.search(r"validation|error|message|rejected|not submitted", text, re.I):
                reason = "browsers often truncate over-length text instead of showing an error"
    if reason:
        warnings.append(f"{case.title!r}: result is an assumption ({reason}) -> assumed, needs review")
        case.source, case.confidence, case.needs_review = "assumed", "medium", True


def _link_of(case: GeneratedTestCase, elements: dict[str, dict]) -> Optional[dict]:
    """The link element if this is a plain 'open the page, click one link' navigation test."""
    if case.type != "navigation" or len(case.steps) != 2 or case.steps[0].action != "navigate" or case.steps[1].action != "click":
        return None
    el = elements.get(case.steps[1].target or "")
    return el if el and not _no_real_href(el) else None


def _merge_navigation_cases(cases: list[GeneratedTestCase], elements: dict[str, dict], page_url: str,
                            origin: str, warnings: list[str]) -> list[GeneratedTestCase]:
    """One test per destination, at most MAX_NAV_CASES click-through tests per page. The other links are
    verified together in ONE test (visible + href), which is deterministic and does not reload the page."""
    keep, extra = [], []
    seen_dest: set[str] = set()
    n_nav = 0
    def _links_only(c: GeneratedTestCase) -> bool:   # "links are visible / have these hrefs" written by the LLM itself
        return (c.type == "ui" and not c.needs_review and len(c.steps) == 1 and c.steps[0].action == "navigate" and bool(c.checks)
                and all(k.target and elements.get(k.target, {}).get("href")
                        and (k.check == "element_visible" or (k.check == "attribute_equals" and (k.attribute or "").lower() == "href"))
                        for k in c.checks))
    for c in cases:
        el = _link_of(c, elements)
        if el is None:
            keep.append(c)
            continue
        dest = route_template(el["href"])
        if dest in seen_dest or n_nav >= MAX_NAV_CASES:
            extra.append(el)
            continue
        seen_dest.add(dest)
        n_nav += 1
        keep.append(c)
    if not extra:
        return cases
    for c in [c for c in keep if _links_only(c)]:    # the link-check below covers these too
        keep.remove(c)
        extra += [elements[k.target] for k in c.checks if k.target]
    uniq, ids, names = [], set(), set()
    for el in extra:
        if el["id"] in ids or (el.get("dup") and el["name"] in names):   # one representative of repeated row links
            continue
        ids.add(el["id"])
        names.add(el.get("name"))
        uniq.append(el)
    uniq = uniq[:MAX_LINKS_IN_LINK_CASE]
    checks, parts = [], []
    for el in uniq:
        p = urlsplit(el["href"])
        same_site = not p.netloc or _host(p.netloc) == _host(urlsplit(page_url).netloc)
        # same-site links are compared by path (the host differs between dev/staging); other sites keep the full URL
        path = ((p.path or "/") + (f"?{p.query}" if p.query else "")) if same_site else el["href"]
        lab = _label(el)
        checks.append(Check(check="element_visible", target=el["id"], target_label=lab, locator=el["locator"]))
        checks.append(Check(check="attribute_equals", target=el["id"], attribute="href", value=path,
                            target_label=lab, locator=el["locator"]))
        parts.append(f"{lab} -> {path}")
    link_case = GeneratedTestCase(
        title="Links are visible and point to their destinations", type="ui", priority="medium",
        steps=[Step(n=1, action="navigate", value="{{BASE_URL}}" + _page_path(page_url))],
        expected_result="Each link is visible and its target is: " + "; ".join(parts) + ".",
        checks=checks, source="dom_fact", confidence="high", needs_review=False,
    )
    warnings.append(f"{len(extra)} further link click tests replaced by one link-check test")
    return keep + [link_case]


def _is_attr_case(c: GeneratedTestCase) -> bool:
    return (c.type == "ui" and len(c.steps) == 1 and c.steps[0].action == "navigate" and bool(c.checks)
            and all(k.check == "attribute_equals" and k.target and (k.attribute or "").lower() not in ("type", "href")
                    for k in c.checks))


def _merge_attribute_cases(cases: list[GeneratedTestCase], warnings: list[str]) -> list[GeneratedTestCase]:
    """Several 'field X has maxlength 30' / 'field Y has min 18' tests -> one test case."""
    group = [c for c in cases if _is_attr_case(c)]
    if len(group) < 2:
        return cases
    checks, seen = [], set()
    for c in group:
        for k in c.checks:
            key = (k.target, k.attribute, k.value)
            if key not in seen:
                seen.add(key)
                checks.append(k)
    merged = group[0].model_copy(update={
        "title": "Input constraints (maxlength / min / max) are set as defined on the page",
        "checks": checks,
        "expected_result": "These attributes are set: " + "; ".join(
            f"{k.target_label or k.target} {k.attribute}={k.value}" for k in checks) + ".",
        "priority": min((c.priority for c in group), key=lambda p: _PRIORITY_RANK[p]),
        "source": "dom_fact", "confidence": "high", "needs_review": False,
    })
    out, placed = [], False
    for c in cases:
        if c in group:
            if not placed:
                out.append(merged)
                placed = True
            continue
        out.append(c)
    warnings.append(f"merged {len(group)} attribute tests into one")
    return out


def _is_data_name(el: dict, cells: set[str]) -> bool:
    """A link / button named by the data it stands for (an account number '17451', a customer in a table)."""
    name = (el.get("name") or "").strip()
    if not name or el.get("role") != "link":
        return False
    if re.fullmatch(r"[#\d][\d\s.,/-]{3,}", name):
        return True
    return name.lower() in cells and not el.get("dup")      # 'Edit' in every row has a dup number: an action


def _fallback_load_case(snapshot: PageSnapshot, page_url: str, snap_text_lc: str,
                        shared_headings: Optional[set[str]] = None) -> Optional[GeneratedTestCase]:
    """Deterministic basic test for a page the LLM gave nothing usable for: it opens and shows its heading.
    The page's OWN heading: one seen on other pages too (a sidebar or menu title) is the layout's; the most
    important level first."""
    all_heads = [h for h in snapshot.data.get("headings", []) if (h.get("text") or "").strip()]
    own = [h for h in all_heads if h["text"] not in (shared_headings or set())]
    heads = sorted(own, key=lambda h: h.get("level") or 9)
    heading = heads[0]["text"].strip() if heads else ""
    if not heading or heading.lower() not in snap_text_lc:
        return None
    return GeneratedTestCase(
        title="Page opens and shows its main heading", type="ui", priority="medium",
        steps=[Step(n=1, action="navigate", value="{{BASE_URL}}" + _page_path(page_url))],
        expected_result=f"The page shows the heading '{heading}'.",
        checks=[Check(check="text_visible", value=heading)], source="dom_fact", confidence="high", needs_review=False,
    )


def _page_path(url: str) -> str:
    p = urlsplit(url)
    out = (p.path or "/") + (f"?{p.query}" if p.query else "")
    if p.fragment.startswith(("/", "!/")):
        out += "#" + p.fragment
    return out


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    return s[:30] or "page"


def _normalize_navigate(value: Optional[str], page_url: str, origin: str) -> Optional[str]:
    """Return a {{BASE_URL}}-relative value, or None if the navigation is not allowed."""
    if not value:
        return None
    v = value.strip()
    if v == "{{PAGE_URL}}":
        return "{{BASE_URL}}" + _page_path(page_url)
    if v.startswith("{{BASE_URL}}"):
        return v
    if v.startswith(origin):
        return "{{BASE_URL}}" + (v[len(origin):] or "/")
    if v.startswith("/"):
        return "{{BASE_URL}}" + v
    return None  # external or unknown


def _check_fill_value(case: GeneratedTestCase, i: int, s: Step, el: dict, snap_text_lc: str,
                      errors: list[str], warnings: list[str]) -> None:
    """Values typed into date fields and suggestion (autocomplete) fields must make sense for that field."""
    text = f"{case.title} {case.expected_result}"
    about_this_field = _mentions(el, text)
    if (el.get("type") or "") in _BROWSER_DATE_TYPES and s.value and not _PLACEHOLDER.match(s.value):
        if not _BROWSER_DATE_TYPES[el["type"]].match(s.value):
            errors.append(f"step {i}: a browser {el['type']} field only takes a real value like "
                          f"{_BROWSER_DATE_EXAMPLE[el['type']]}; {s.value!r} cannot be typed into it")
        return
    df = _date_format(el)
    if df and _DATE_VALUE_RE.match(s.value or ""):
        fmt, ph = df
        expects_reject = case.type in ("validation", "negative") and bool(_REJECT_RE.search(text))
        valid = _is_date(s.value, fmt)
        if not valid and not expects_reject:
            errors.append(f"step {i}: {s.value!r} is not a real date in the field's format {ph}")
        only_date = sum(1 for x in case.steps if x.action == "fill" and _DATE_VALUE_RE.match(x.value or "")) == 1
        subject = about_this_field or (only_date and re.search(r"\bdates?\b", text, re.I))
        if valid and expects_reject and subject and not re.search(r"empty|required|missing", text, re.I):
            bad = _invalid_date(fmt)
            warnings.append(f"{case.title!r}: {s.value!r} is a real date in the format {ph}; the invalid-date test types {bad!r}")
            s.value = bad
    no_match = bool(_NO_MATCH_RE.search(text)) or bool(_SUGGEST_CLAIM_RE.search(case.expected_result))
    if (el.get("attrs") or {}).get("suggest") and (no_match or (case.type in ("negative", "validation") and about_this_field)):
        # typing something that matches nothing: choosing "the first suggestion" would be a contradiction
        s.pick_suggestion, s.skip_suggestion = False, True
        if case.source != "assumed":
            case.source, case.needs_review = "assumed", True
            warnings.append(f"{case.title!r}: how the app treats text not chosen from the suggestions is business "
                            "behaviour -> assumed")
        return
    if (el.get("attrs") or {}).get("suggest"):
        s.pick_suggestion = True
        original = s.value or ""
        if len(original) > 3 and original.lower() not in snap_text_lc:
            s.value = original[:2]
            warnings.append(f"{case.title!r}: suggestion field gets {s.value!r} + first suggestion instead of the invented {original!r}")
            if original.lower() in case.expected_result.lower():
                case.source, case.confidence, case.needs_review = "assumed", "medium", True
        return
    value = (s.value or "").strip()
    if (not df and case.type == "positive" and _SEARCH_RE.search(text) and len(value) >= 2
            and "{{" not in value and value.lower() not in snap_text_lc):
        errors.append(f"step {i}: searches for {value!r}, which is not shown anywhere on the page: invented data "
                      "(search for a value visible on the page, or write a 'no results' test)")


def _id_like(el: dict) -> bool:
    words = _plain(el) or re.sub(r"[._\[\]-]+", " ", (el.get("locator") or {}).get("name_attr") or "")
    return bool(_UNIQUE_FIELD_RE.search(words)) and el.get("role") != "password" \
        and not (el.get("attrs") or {}).get("readonly") and not (el.get("attrs") or {}).get("disabled") \
        and el.get("tag") in ("input", "textarea")


def _with_unique(value: str, el: dict) -> Optional[str]:
    """'jdoe' -> 'jdoe{{UNIQUE}}', 'a@b.com' -> 'a{{UNIQUE}}@b.com'; None if the field is too short for it."""
    try:
        maxlen = int((el.get("attrs") or {}).get("maxlength") or 0)
    except (TypeError, ValueError):
        maxlen = 0
    room = (maxlen - 6) if maxlen else 40          # {{UNIQUE}} becomes 6 digits
    if maxlen and room < 0:
        return None
    if "@" in value:
        local, _, domain = value.partition("@")
        return local[:max(0, room - len(domain) - 1)] + UNIQUE + "@" + domain
    return value[:room] + UNIQUE


def _make_saved_values_unique(case: GeneratedTestCase, elements: dict[str, dict], warnings: list[str]) -> None:
    """A test that saves a record must not reuse an id / user name / e-mail: tests run in parallel and again
    every run, so a fixed value (or the id the form suggests when it opens) is "already taken" the next time.
    Such values get {{UNIQUE}}, which the runner turns into new digits on every run."""
    clicks = [s for s in case.steps if s.action == "click"]
    last = elements.get(clicks[-1].target or "") if clicks else None
    if not last or not _SAVE_RE.search(_label(last) or "") or not any(s.action == "fill" for s in case.steps):
        return
    filled = {s.target for s in case.steps if s.action == "fill"}
    changed = []
    for s in case.steps:
        el = elements.get(s.target or "")
        if s.action != "fill" or not el or not _id_like(el) or not s.value or "{{" in s.value:
            continue
        if case.type in ("negative", "validation") and _mentions(el, case.title + " " + case.expected_result):
            continue                                   # the test is about THIS field's value: keep it as written
        new = _with_unique(s.value, el)
        if new:
            s.value = new
            changed.append(_label(el))
    # a field the form fills in by itself (a suggested next id) is taken as soon as another test saves
    form = last.get("form")
    for el in elements.values():
        if el.get("id") in filled or not _id_like(el) or not (el.get("attrs") or {}).get("value"):
            continue
        if form and el.get("form") != form:
            continue
        new = _with_unique("", el)
        if not new:
            continue
        step = Step(action="fill", target=el["id"], value=new, target_label=_label(el), locator=el["locator"])
        case.steps.insert(case.steps.index(clicks[-1]), step)
        changed.append(_label(el))
    if changed:
        for n, st in enumerate(case.steps, start=1):
            st.n = n
        warnings.append(f"{case.title!r}: unique value for {', '.join(changed)} (so repeated or parallel runs do not collide)")


def _fix_button_click_checks(case: GeneratedTestCase, checks: list[Check], elements: dict[str, dict],
                             warnings: list[str]) -> list[Check]:
    """After clicking a button (no real href) nobody knows whether a new page opens or a form/dialog appears
    on the same page: url_changed / url_contains become page_changed."""
    clicks = [s for s in case.steps if s.action == "click"]
    last = elements.get(clicks[-1].target or "") if clicks else None
    if not last or not _no_real_href(last) or last.get("role") == "password":
        return checks
    out: list[Check] = []
    changed = False
    for k in checks:
        if k.check in ("url_changed", "url_contains"):
            changed = True
            continue
        out.append(k)
    if changed:
        out.append(Check(check="page_changed"))
        warnings.append(f"{case.title!r}: the clicked button has no link target - url check replaced by page_changed")
    return out


def _is_data_text(value: str, cells: set[str]) -> bool:
    """A text a look-only test must not expect: what a table/grid currently holds, or text that changes by
    itself (a version, a date, a price, "No Records Found")."""
    v = value.strip().lower()
    if not v:
        return False
    if _VOLATILE_RE.search(v):
        return True
    return any(v == c or (len(v) >= 4 and v in c) for c in cells)


_ACTIONS = ("fill", "clear", "click", "select_option", "check", "uncheck", "press")
_TEXT_FIELD_ROLES = ("textbox", "password", "searchbox", "spinbutton")
_EMPTY_CLAIM_RE = re.compile(r"\b(empty|blank|missing|without|leave|left|no value|required|cleared?)\b", re.I)


def _form_fields(form: Any, elements: dict[str, dict]) -> list[dict]:
    return [e for e in elements.values() if form and e.get("form") == form and e.get("role") in _TEXT_FIELD_ROLES
            and e.get("tag") in ("input", "textarea") and not (e.get("attrs") or {}).get("readonly")
            and not (e.get("attrs") or {}).get("disabled")]


def _edit_form(submit: dict, elements: dict[str, dict]) -> bool:
    """The form the button belongs to opened with values already in it (a profile, a settings or edit form)."""
    fields = _form_fields(submit.get("form"), elements)
    return sum(1 for f in fields if (f.get("attrs") or {}).get("value")) >= 2


def _clear_emptied_fields(case: GeneratedTestCase, elements: dict[str, dict], warnings: list[str]) -> None:
    """"Leave First Name empty" on a form that opens already filled in (an edit / profile form): not typing in the
    field leaves the old value there, so the form is accepted. The field the test names is cleared first. With no
    field named and none typed ("submit the empty form"), every pre-filled field is cleared."""
    if case.type not in ("negative", "validation"):
        return
    clicks = [i for i, s in enumerate(case.steps) if s.action == "click"]
    if not clicks:
        return
    at = clicks[-1]
    submit = elements.get(case.steps[at].target or "") or {}
    fields = _form_fields(submit.get("form"), elements)
    if not fields or not any((f.get("attrs") or {}).get("value") for f in fields):
        return
    text = f"{case.title} {case.expected_result}"
    if not _EMPTY_CLAIM_RE.search(text):
        return
    touched = {s.target for s in case.steps if s.action in ("fill", "clear")}
    none_typed = not any(s.action == "fill" for s in case.steps)
    free = [f for f in fields if f["id"] not in touched and f.get("role") != "password"]
    named = [f for f in free if _mentions(f, text)]
    clear = named or ([f for f in free if (f.get("attrs") or {}).get("value")] if none_typed else [])
    if not clear:
        return
    case.steps[at:at] = [Step(action="clear", target=f["id"]) for f in clear]
    warnings.append(f"{case.title!r}: the form opens filled in - cleared {', '.join(_label(f) for f in clear)} first")


def _posts_elsewhere(submit: dict, page_url: str) -> bool:
    """The form is sent to another address (classic server-side form): after a refusal the browser shows the
    answer at that address, so 'the address does not change' is not a sign of a refusal there."""
    action = submit.get("form_action")
    if not action:
        return False
    def path(u: str) -> str:
        r = route_template(u).split("#")[0].split("?")[0]
        return "/" + r.split("/", 1)[1] if "/" in r else "/"
    return bool(page_url) and path(page_url) != path(action)
_NO_CHANGE_CLAIM_RE = re.compile(r"\b(page|list|results?|everything) (remains?|stays?) (unchanged|the same)\b|\bnothing (else )?changes\b", re.I)


def _outcome_checks(case: GeneratedTestCase, checks: list[Check], elements: dict[str, dict], snap_text_lc: str,
                    warnings: list[str]) -> list[Check]:
    """Site-independent rules from the page itself, not from words:
    - a test that DOES something proves it with what changes: a check that is already true on the page before
      the action (the button is visible, the text is there) proves nothing and is dropped;
    - one of several look-alike items (product cards, posts, results) is data: a look-only test does not check
      it, and opening one is proven by "another page opens", not by that item's id in the address;
    - changing a sort / filter / option is expected to change what is shown."""
    actions = [s for s in case.steps if s.action in _ACTIONS]
    out: list[Check] = []
    for c in checks:
        el = elements.get(c.target or "") if c.target else None
        attrs = (el or {}).get("attrs") or {}
        if not actions and el and attrs.get("item") and c.check in ("element_visible", "element_enabled", "element_text_contains"):
            warnings.append(f"{case.title!r}: dropped {c.check} on {_label(el)} (one of several look-alike items: data)")
            continue
        if actions and el and (
                (c.check == "element_visible") or (c.check == "element_enabled" and not attrs.get("disabled"))
                or (c.check == "element_disabled" and attrs.get("disabled"))):
            warnings.append(f"{case.title!r}: dropped {c.check} on {_label(el)} (already true before the action)")
            continue
        if actions and c.check == "text_visible" and (c.value or "").lower() in snap_text_lc \
                and not any((s.value or "").lower() == (c.value or "").lower() for s in case.steps if s.action == "fill"):
            warnings.append(f"{case.title!r}: dropped text_visible {c.value!r} (already on the page before the action)")
            continue
        out.append(c)
    last = actions[-1] if actions else None
    last_el = elements.get(last.target or "") if last else None
    if last and last.action == "click" and last_el and ((last_el.get("attrs") or {}).get("item")):
        swapped = [c for c in out if c.check == "url_contains"]
        if swapped:
            out = [c for c in out if c.check != "url_contains"] + [Check(check="page_changed")]
            warnings.append(f"{case.title!r}: opening one item of a list is proven by 'another page opens', not by its id")
    if last and last.action in ("select_option", "check", "uncheck") and case.type == "positive":
        if _NO_CHANGE_CLAIM_RE.search(case.expected_result):
            case.source, case.needs_review = "assumed", True
            warnings.append(f"{case.title!r}: says nothing changes after changing {_label(last_el or {})}: a person confirms")
        elif not any(c.check not in ("url_unchanged",) for c in out):
            out.append(Check(check="page_changed"))
    if last and last.action in ("click", "press") and last_el and _posts_elsewhere(last_el, case_page_url(case)) \
            and any(c.check == "url_unchanged" for c in out):
        out = [c for c in out if c.check != "url_unchanged"]
        warnings.append(f"{case.title!r}: the form is sent to another address, so the address may change even when it is refused")
    if actions and checks and not out:
        out = [Check(check="message_visible" if _REJECT_RE.search(case.expected_result) else "page_changed")]
    return out


def case_page_url(case: GeneratedTestCase) -> str:
    nav = next((s.value for s in case.steps if s.action == "navigate" and s.value), "")
    return (nav or "").replace("{{BASE_URL}}", "http://base")


def _flag_data_changes(case: GeneratedTestCase, elements: dict[str, dict], page_url: str, warnings: list[str]) -> None:
    """Approving, rejecting, paying, posting, cancelling a request, or saving over an existing record changes
    real data: such a test stays in the plan but a person decides before it runs."""
    text = f"{case.title} {case.expected_result}"
    if case.type in ("validation", "negative") and _REJECT_RE.search(text):
        return                                              # the app refuses it: nothing changes
    why = None
    for s in case.steps:
        el = elements.get(s.target or "") if s.action == "click" else None
        if not el or el.get("href") or (el.get("role") or el.get("tag")) not in ("button", "input", "menuitem"):
            continue                                        # links only open pages ("Pay Grades", "Posts")
        name = " ".join(filter(None, [el.get("name"), el.get("vlabel")]))
        if _COMMIT_RE.search(name) or (re.search(r"\bcancel\b", name, re.I) and not el.get("form")):
            why = f"clicks {name!r}"
        elif _SAVE_RE.search(name) and _RECORD_URL_RE.search(urlsplit(page_url).path) and any(x.action == "fill" for x in case.steps):
            why = "saves changes over an existing record"
        elif _OVERWRITE_RE.search(name) and _edit_form(el, elements) and any(x.action == "fill" for x in case.steps):
            why = "saves over data the form opened with"
    if not why:
        return
    case.needs_review = True
    if CHANGES_DATA_NOTE not in case.preconditions:
        case.preconditions.append(CHANGES_DATA_NOTE)
    warnings.append(f"{case.title!r}: {why}, which changes data on the site -> a person decides before it runs")


def _suggestion_check(case: GeneratedTestCase, checks: list[Check], elements: dict[str, dict], warnings: list[str]) -> list[Check]:
    """"Suggestions appear while typing": the field being visible proves nothing (it was visible before typing).
    The check is that the suggestion list is open."""
    if not case.steps or not _SUGGEST_CLAIM_RE.search(case.expected_result):
        return checks
    last = case.steps[-1]
    el = elements.get(last.target or "")
    if last.action != "fill" or not el or not (el.get("attrs") or {}).get("suggest"):
        return checks
    last.pick_suggestion, last.skip_suggestion = False, True
    warnings.append(f"{case.title!r}: checks that the suggestion list opens, not that the field is visible")
    return [Check(check="suggestions_visible", target=el["id"], target_label=_label(el), locator=el["locator"])]


def _validate_and_enrich(
    case: GeneratedTestCase,
    elements: dict[str, dict],
    snap_text_lc: str,
    dest_hrefs: list[str],
    page_url: str,
    origin: str,
    business_context: str,
    warnings: list[str],
    shared_ids: set[str],
    has_password: bool = True,
    data_cells: Optional[set[str]] = None,
) -> list[str]:
    """Mutates `case` (enrichment/normalisation). Returns blocking errors (empty = accepted)."""
    errors: list[str] = []
    data_cells = data_cells or set()

    if not case.steps:
        return ["no steps"]
    if not case.expected_result.strip():
        errors.append("empty expected_result")
    _clear_emptied_fields(case, elements, warnings)

    for i, s in enumerate(case.steps, start=1):
        s.n = i
        if s.action in ACTIONS_NEED_TARGET:
            el = elements.get(s.target or "")
            if not el:
                errors.append(f"step {i}: unknown target {s.target!r}")
                continue
            s.target_label, s.locator = _label(el), el["locator"]
            if s.action == "click" and _is_data_name(el, data_cells):
                # an account number, an order id, a person's name: another user / tomorrow has other rows
                s.target_label = f"{s.target_label} (a value from the list: any row of the same kind will do)"
            if not _compatible(s.action, el):
                errors.append(f"step {i}: cannot {s.action} on {s.target_label} ({el.get('role') or el.get('tag')})")
            if s.action == "click" and is_destructive(" ".join(filter(None, [el.get("name"), el.get("vlabel")]))):
                errors.append(f"step {i}: clicks destructive element {el.get('name') or el.get('vlabel')!r}")
            if s.action == "click" and el.get("href") and _host(urlsplit(el["href"]).netloc) != _host(urlsplit(page_url).netloc):
                errors.append(f"step {i}: clicks a link to another website (check its href with attribute_equals instead)")
            if s.action == "fill" and (el.get("role") == "file" or el.get("type") == "file"):
                errors.append(f"step {i}: needs a file from the computer, which an automatic run cannot choose")
            if s.action == "fill" and s.value and not _PLACEHOLDER.match(s.value):
                _check_fill_value(case, i, s, el, snap_text_lc, errors, warnings)
            if s.action == "fill" and el.get("role") == "password" and case.type == "positive":
                if not _PLACEHOLDER.match(s.value or ""):
                    errors.append(f"step {i}: positive test types a literal password (use the PASSWORD placeholder)")
        elif s.action == "press" and s.target:
            el = elements.get(s.target)
            if el:
                s.target_label, s.locator = _label(el), el["locator"]
        if s.action in ACTIONS_NEED_VALUE and not (s.value or "").strip():
            errors.append(f"step {i}: {s.action} needs a value")
        if s.action == "fill" and s.value and not _PLACEHOLDER.match(s.value):
            rp = repeat_parts(s.value)
            if rp and rp[1] > 5000:
                errors.append(f"step {i}: {{{{REPEAT}}}} length {rp[1]} is too large")
            elif not rp and len(s.value) > 60:
                if len(set(s.value)) == 1:      # 'aaaa...a' typed out -> compact form
                    s.value = "{{REPEAT:%s:%d}}" % (s.value[0], len(s.value))
                else:
                    errors.append(f"step {i}: literal value is {len(s.value)} characters long (use the REPEAT placeholder)")
        if s.action == "navigate":
            norm = _normalize_navigate(s.value, page_url, origin)
            if norm is None:
                errors.append(f"step {i}: navigation outside the site ({s.value!r})")
            else:
                s.value = norm

    _flag_data_changes(case, elements, page_url, warnings)
    if _UPLOAD_CLAIM_RE.search(case.title + ". " + case.expected_result):
        errors.append("expects a file to be uploaded, which an automatic run cannot choose")
    if not errors:
        _make_saved_values_unique(case, elements, warnings)
    if case.steps[0].action != "navigate":
        errors.append("first step must be navigate")
    filled = [s.target for s in case.steps if s.action == "fill" and s.target]
    if len(filled) != len(set(filled)):
        errors.append("fills the same field twice")
    if not has_password and _PASSWORD_CLAIM_RE.search(case.title + " " + case.expected_result):
        errors.append("claims something about a password field but this page has no password input")

    kept = []
    for c in case.checks:
        el = elements.get(c.target or "") if c.target else None
        if c.check in CHECKS_NEED_TARGET and not el:
            warnings.append(f"{case.title!r}: dropped check {c.check} (unknown target {c.target!r})")
            continue
        if c.check in CHECKS_NEED_VALUE and not (c.value or "").strip():
            warnings.append(f"{case.title!r}: dropped check {c.check} (no value)")
            continue
        if c.check == "attribute_equals" and not c.attribute:
            warnings.append(f"{case.title!r}: dropped attribute_equals (no attribute)")
            continue
        if c.check == "url_contains" and not any(c.value in h for h in dest_hrefs):
            warnings.append(f"{case.title!r}: dropped url_contains {c.value!r} (not the destination of any link on the page)")
            continue
        if c.check == "attribute_equals" and el:
            actual = _attr_actual(el, c.attribute or "")
            if actual is None:
                warnings.append(f"{case.title!r}: dropped attribute_equals {c.attribute}={c.value!r} (the page does not show this attribute)")
                continue
            if not _same(actual, c.value or ""):
                warnings.append(f"{case.title!r}: dropped attribute_equals {c.attribute}={c.value!r} (page says {actual!r})")
                continue
        if c.check == "text_visible" and (c.value or "").lower() not in snap_text_lc:
            warnings.append(f"{case.title!r}: dropped text_visible {c.value!r} (not seen on page)")
            continue
        if c.check == "text_visible" and _COUNT_RE.search(c.value or ""):
            warnings.append(f"{case.title!r}: dropped text_visible {c.value!r} (a count of records changes with the data)")
            continue
        if c.check == "text_visible" and not filled and _is_data_text(c.value or "", data_cells):
            warnings.append(f"{case.title!r}: dropped text_visible {c.value!r} (it is data or changes by itself, not part of the page)")
            continue
        if c.check == "attribute_equals" and (c.attribute or "").lower() == "value" and c.target not in filled:
            warnings.append(f"{case.title!r}: dropped value={c.value!r} (what a field contains when the page opens is data)")
            continue
        if el:
            c.target_label, c.locator = _label(el), el["locator"]
        kept.append(c)
    kept = _suggestion_check(case, kept, elements, warnings)
    kept = _outcome_checks(case, kept, elements, snap_text_lc, warnings)
    case.checks = _fix_button_click_checks(case, kept, elements, warnings)
    if not case.checks:
        errors.append("no valid checks left")
    targets = {s.target for s in case.steps if s.target} | {k.target for k in case.checks if k.target}
    if shared_ids and targets and targets <= shared_ids:
        errors.append("only tests page elements (header/footer/menu) already covered on other pages")

    # trust flags
    if case.source == "business_doc" and not business_context.strip():
        case.source = "assumed"
        warnings.append(f"{case.title!r}: claimed business_doc without context -> assumed")
    _flag_unverifiable_outcome(case, elements, warnings)
    if case.source == "assumed" and case.confidence == "high":
        case.confidence = "medium"
    if case.source == "assumed" or case.confidence == "low":
        case.needs_review = True
    return errors


def generate_test_cases(
    llm: LLMClient,
    snapshot: PageSnapshot,
    *,
    requires_login: bool = False,
    business_context: str = "",
    existing_titles: Optional[list[str]] = None,
    id_prefix: Optional[str] = None,
    start_index: int = 1,
    model: Optional[str] = None,
    max_snapshot_chars: int = 14000,
    shared_signatures: Optional[set[str]] = None,
    visual_notes: Optional[str] = None,
    similar_to: Optional[dict] = None,
    shared_element_ids: Optional[set[str]] = None,
    shared_headings: Optional[set[str]] = None,
) -> GenerationResult:
    existing = list(existing_titles or [])
    fp = fingerprint_snapshot(snapshot)
    result = GenerationResult(page_key=fp.key)

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": build_user_message(
                snapshot.to_prompt_text(max_chars=max_snapshot_chars, shared=shared_signatures, shared_ids=shared_element_ids),
                requires_login=requires_login,
                business_context=business_context,
                existing_titles=existing,
                visual_notes=visual_notes or "",
                similar_to=similar_to,
            ),
        },
    ]
    data = llm.chat_json(messages, model=model, temperature=0.2, max_tokens=12000, salvage_key="test_cases")
    raw_cases = data.get("test_cases") if isinstance(data, dict) else data
    if not isinstance(raw_cases, list):
        result.warnings.append("LLM returned no 'test_cases' list")
        return result
    if isinstance(data, dict) and data.get("_salvaged"):
        result.warnings.append(f"AI reply was cut off; kept the {len(raw_cases)} complete test cases it contained")
    if isinstance(data, dict):
        result.page_name = _slug(str(data.get("page_name", "")))
        result.page_summary = str(data.get("page_summary", ""))[:300]

    _mark_visual_duplicates(snapshot.elements)
    _infer_date_fields(snapshot.elements)
    elements = {e["id"]: e for e in snapshot.elements}
    form_actions = {f.get("index"): f.get("action") for f in snapshot.data.get("forms", [])}
    for e in snapshot.elements:
        if e.get("form") and form_actions.get(e["form"]):
            e["form_action"] = form_actions[e["form"]]
    data_cells = {str(c).strip().lower() for c in (snapshot.data.get("cells") or []) if str(c).strip()}
    snap_text_lc = snapshot.to_prompt_text(max_chars=200000).lower()
    page_route = route_template(snapshot.url)
    dest_hrefs = [e["href"] for e in snapshot.elements if e.get("href") and route_template(e["href"]) != page_route]
    shared_ids = {
        e["id"] for e in snapshot.elements
        if shared_signatures and is_repeatable(e) and element_signature(e) in shared_signatures
    } | set(shared_element_ids or ())
    has_password = any(e.get("role") == "password" or e.get("type") == "password" for e in snapshot.elements)
    seen_sigs: set = set()
    origin = "{0.scheme}://{0.netloc}".format(urlsplit(snapshot.url))
    seen_titles = {t.strip().lower() for t in existing}

    accepted: list[GeneratedTestCase] = []
    for raw in raw_cases:
        title = str(raw.get("title", "(untitled)")) if isinstance(raw, dict) else "(invalid)"
        try:
            case = GeneratedTestCase.model_validate(raw)
        except ValidationError as exc:
            result.rejected.append({"title": title, "reasons": [f"schema: {e['loc']} {e['msg']}" for e in exc.errors()[:3]]})
            continue
        if case.title.strip().lower() in seen_titles:
            result.rejected.append({"title": case.title, "reasons": ["duplicate title"]})
            continue
        errors = _validate_and_enrich(
            case, elements, snap_text_lc, dest_hrefs, snapshot.url, origin, business_context, result.warnings, shared_ids, has_password,
            data_cells=data_cells,
        )
        if not errors:
            sig = (
                tuple((s.action, s.target, s.value) for s in case.steps),
                tuple((k.check, k.target, k.value, k.attribute) for k in case.checks),
            )
            if sig in seen_sigs:
                errors.append("same steps and checks as another test case")
            else:
                seen_sigs.add(sig)
        if errors:
            result.rejected.append({"title": case.title, "reasons": errors})
            continue
        seen_titles.add(case.title.strip().lower())
        accepted.append(case)

    accepted = _merge_presence_cases(accepted, result.warnings)
    accepted = _merge_navigation_cases(accepted, elements, snapshot.url, origin, result.warnings)
    accepted = _merge_attribute_cases(accepted, result.warnings)
    if not accepted:
        basic = _fallback_load_case(snapshot, snapshot.url, snap_text_lc, shared_headings)
        if basic:
            accepted = [basic]
            result.warnings.append("no usable AI test case for this page: added a basic page-load test")
    if similar_to and len(accepted) > 5:
        result.warnings.append(f"page looks like '{similar_to['title']}': kept first 5 of {len(accepted)} test cases")
        accepted = accepted[:5]
    if len(accepted) > MAX_CASES_PER_PAGE:
        result.warnings.append(f"kept first {MAX_CASES_PER_PAGE} of {len(accepted)} test cases")
        accepted = accepted[:MAX_CASES_PER_PAGE]

    prefix = id_prefix or f"TC_{(result.page_name or _slug(fp.route.split('/')[-1])).upper()}"
    for i, case in enumerate(accepted, start=start_index):
        case.id = f"{prefix}_{i:03d}"
        case.page_url, case.page_key, case.page_name = snapshot.url, fp.key, result.page_name or None
        case.requires_login = requires_login
        if requires_login and not any("logged in" in p.lower() for p in case.preconditions):
            case.preconditions.insert(0, "User is logged in")
    result.cases = accepted
    return result