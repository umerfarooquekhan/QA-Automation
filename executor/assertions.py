"""executor/assertions.py - deterministic checks, and the guard that stops made-up passes.

evaluate()  checks one assertion against a captured PageState. No AI involved.
guard()     decides whether a set of assertions really PROVES a test passed:
              1. every assertion holds on the final page
              2. text assertions are long enough to mean something (no "1", no "OK")
              3. if the test did something (clicked, submitted, ...), at least one assertion must be an
                 OUTCOME: false right before the last action and true after it. A check that was already
                 true before the action ("the cart icon is visible") proves nothing and cannot pass a test.
                 Two exceptions: a text that now appears one more time counts as new, and when the expected
                 result itself says the page stays the same, a page that really did not change counts.
"""
from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import urlsplit

from executor.models import Assertion, AssertionResult
from executor.state import PageState, norm

MIN_TEXT = 3
MAX_ASSERTIONS = 6
ELEMENT_TYPES = {"element_visible", "element_not_visible", "element_text_contains",
                 "element_enabled", "element_disabled", "element_value_equals", "element_type_equals",
                 "element_text_equals", "link_href_contains"}
NEEDS_VALUE = {"url_path_equals", "url_contains", "text_visible", "text_not_visible",
               "element_text_contains", "element_value_equals", "element_type_equals", "element_text_equals",
               "link_href_contains"}

# Expected results that say the page should NOT change (a search with no filter keeps showing every record,
# a cancelled action leaves the page as it was). For these, "nothing changed" is the outcome.
NO_CHANGE_RE = re.compile(
    r"\b(no change|not change|does(n't| not) change|nothing (changes|happens)|unchanged|remains?|stays?|"
    r"still (shows?|displays?|lists?)|same (page|list|results?|records?)|"
    r"all (the )?(records|results|items|entries|rows)\b)", re.I)
# The same, without the two weak words. "The user STAYS on the login page" is about the address, not about
# the content: "an error message is shown and the user stays on the page" expects a change.
_STRONG_NO_CHANGE_RE = re.compile(
    r"\b(no change|not change|does(n't| not) change|nothing (changes|happens)|unchanged|"
    r"(remains?|stays?) (the same|unchanged|as (it )?(is|was)|visible|listed|displayed|in the (list|table)|selected|empty)|"
    r"still (shows?|displays?|lists?)|same (page|list|results?|records?)|"
    r"all (the )?(records|results|items|entries|rows)\b)", re.I)
# The expected result says that something NEW shows up: then "nothing changed" can never be the outcome.
_APPEARS_RE = re.compile(
    r"\b(is|are|gets?|be|becomes?) (shown|displayed|visible|highlighted|added|opened|updated|created|saved)\b|"
    r"\b(appears?|shows up|pops up|opens|message|error|warning|alert|notification|toast|tooltip|validation)\b", re.I)


def expects_no_change(expected: str) -> bool:
    """Does the expected result say that the page stays as it was? Only then may "nothing changed" count as
    the outcome of an action (otherwise a dead button would pass every such test)."""
    expected = expected or ""
    if _STRONG_NO_CHANGE_RE.search(expected):
        return True
    return bool(NO_CHANGE_RE.search(expected)) and not _APPEARS_RE.search(expected)


def _path(url: str) -> str:
    p = urlsplit(url)
    return (p.path or "/") + (f"?{p.query}" if p.query else "")


def find_elements(state: PageState, loc: Optional[dict[str, Any]]) -> list[dict]:
    """Elements of the captured page that match a locator, most stable key first (same order as core/locators)."""
    if not loc:
        return []
    els = state.elements

    def by(pred) -> list[dict]:
        return [e for e in els if pred(e)]

    for key, pred in (
        ("testid", lambda e: e.get("testid") and e.get("testid") == loc.get("testid")),
        ("role", lambda e: (e.get("locator") or {}).get("role") == loc.get("role") and e.get("name") == loc.get("name")),
        ("label", lambda e: (e.get("locator") or {}).get("label") == loc.get("label")),
        ("placeholder", lambda e: (e.get("locator") or {}).get("placeholder") == loc.get("placeholder")),
        ("id", lambda e: (e.get("locator") or {}).get("id") == loc.get("id")),
        ("name_attr", lambda e: (e.get("locator") or {}).get("name_attr") == loc.get("name_attr")),
    ):
        if not loc.get(key) or (key == "role" and not loc.get("name")):
            continue
        found = by(pred)
        if found:
            nth = loc.get("nth")
            if nth is not None and len(found) > 1:
                return [found[nth]] if nth < len(found) else []
            return found
    return []


def find_texts(state: PageState, loc: Optional[dict[str, Any]]) -> list[dict]:
    """Short-text elements (badge, counter) matching a stable locator: test id, then id, then tag.class."""
    if not loc:
        return []
    for key in ("testid", "id", "css"):
        if loc.get(key):
            found = [t for t in state.texts if t.get(key) == loc[key]]
            if found:
                return found
    return []


def _el_value(e: dict) -> str:
    a = e.get("attrs") or {}
    if "selected" in a:
        return str(a.get("selected") or "")
    if "checked" in a:
        return "checked" if a.get("checked") else "unchecked"
    return str(a.get("value") or "")


def evaluate(a: Assertion, state: PageState, *, start_url: str = "") -> tuple[bool, str]:
    """(passed, what was actually there)."""
    t = a.type
    if t == "url_path_equals":
        return _path(state.url) == (a.value or ""), _path(state.url)
    if t == "url_contains":
        return (a.value or "") in state.url, state.url
    if t == "url_unchanged":
        return _path(state.url) == _path(start_url), _path(state.url)
    if t in ("text_visible", "text_not_visible"):
        present = norm(a.value) in state.text_norm if a.value else False
        if t == "text_visible":
            return present, "found on the page" if present else "not on the page"
        return not present, "still on the page" if present else "not on the page"

    if t == "new_tab_opened":
        hit = [u for u in state.new_tabs if not a.value or a.value in u]
        return bool(hit), (hit[0] if hit else f"{len(state.new_tabs)} new tab(s)" + (f": {state.new_tabs[0]}" if state.new_tabs else ""))
    if t == "file_downloaded":
        hit = [f for f in state.downloads if not a.value or norm(a.value) in norm(f)]
        return bool(hit), (hit[0] if hit else "no file was downloaded")

    if t == "dialog_shown":
        hit = [d for d in state.dialogs if not a.value or norm(a.value) in norm(d)]
        return bool(hit), (hit[0] if hit else "no dialog was shown" if not state.dialogs else state.dialogs[-1])

    if t == "element_text_equals":
        texts = find_texts(state, a.locator)
        if not texts:
            return False, "element not found on the page"
        ok = any(norm(x.get("text")) == norm(a.value) for x in texts)
        return ok, repr(texts[0].get("text"))

    found = find_elements(state, a.locator)
    if t == "element_visible":
        return bool(found), "visible" if found else "not found on the page"
    if t == "element_not_visible":
        return not found, "visible" if found else "not found on the page"
    if not found:
        return False, "element not found on the page"
    e = found[0]
    if t == "element_text_contains":
        return norm(a.value) in norm(e.get("name")), repr(e.get("name") or "")
    disabled = bool((e.get("attrs") or {}).get("disabled"))
    if t == "element_enabled":
        return not disabled, "disabled" if disabled else "enabled"
    if t == "element_disabled":
        return disabled, "disabled" if disabled else "enabled"
    if t == "element_value_equals":
        v = _el_value(e)
        return norm(v) == norm(a.value), repr(v)
    if t == "element_type_equals":
        v = str(e.get("type") or e.get("tag") or "")
        return norm(v) == norm(a.value), repr(v)
    if t == "link_href_contains":
        v = str(e.get("href") or "")
        return bool(v) and (a.value or "") in v, repr(v)
    return False, f"unknown check {t}"


def run_all(assertions: list[Assertion], state: PageState, *, start_url: str) -> list[AssertionResult]:
    out = []
    for a in assertions:
        ok, actual = evaluate(a, state, start_url=start_url)
        out.append(AssertionResult(assertion=a, passed=ok, actual=actual))
    return out


def well_formed(a: Assertion) -> Optional[str]:
    if a.type in NEEDS_VALUE and not (a.value or "").strip():
        return f"{a.type} has no value"
    if a.type in ("text_visible", "text_not_visible", "element_text_contains") and len((a.value or "").strip()) < MIN_TEXT:
        return f"text {a.value!r} is too short to prove anything"
    if a.type in ELEMENT_TYPES and not a.locator:
        return f"{a.type} has no element"
    if a.type == "element_text_equals" and not any((a.locator or {}).get(k) for k in ("testid", "id", "css")):
        return "element_text_equals needs an element with a test id, id or class"
    return None


def _count(a: Assertion, state: PageState) -> int:
    return state.text_norm.count(norm(a.value)) if a.value else 0


def _changed(a: Assertion, before: PageState, final: PageState, start_url: str) -> bool:
    """The check is an OUTCOME of the action: false before it and true after it. For text, a second copy
    also counts: a field error "Required" next to an existing "* Required" note is new text."""
    if a.type == "url_unchanged" or not evaluate(a, final, start_url=start_url)[0]:
        return False
    if not evaluate(a, before, start_url=start_url)[0]:
        return True
    return a.type == "text_visible" and _count(a, final) > _count(a, before)


def page_unchanged(before: PageState, final: PageState) -> bool:
    """Same address, no text appeared or disappeared, no new message, no new tab, download or dialog."""
    return (_path(before.url) == _path(final.url) and set(before.lines) == set(final.lines)
            and set(final.messages) <= set(before.messages)
            and len(final.new_tabs) == len(before.new_tabs) and len(final.downloads) == len(before.downloads)
            and len(final.dialogs) == len(before.dialogs))


# Words in an expected result that make something DISAPPEARING part of the outcome: then a "not visible" check is
# the outcome itself and is never set aside.
GONE_RE = re.compile(r"\b(disappear\w*|remov\w*|hidden|hides?|no longer|clos(e|es|ed)|gone|vanish\w*|dismiss\w*|"
                     r"not (be )?(shown|visible|displayed)|cleared)\b", re.I)
_ABSENCE = {"element_not_visible", "text_not_visible"}
# A property of the field the test typed into (masked password, a max length, enabled) holds before and after
# typing: for a test that only types, such a check on that same field is the proof itself.
_FIELD_PROPERTY = {"element_type_equals", "element_enabled", "element_disabled"}


def guard(assertions: list[Assertion], *, final: PageState, before_trigger: Optional[PageState],
          start_url: str, did_actions: bool, expects_no_change: bool = False,
          expected: str = "", typed_into: Optional[list[dict]] = None,
          only_typed: bool = False) -> tuple[bool, list[str], list[AssertionResult]]:
    """True only if the assertions PROVE the outcome. Returns (proven, problems, results on the final page).

    expected / typed_into / only_typed are optional context (the expected result, the locators of the fields the
    test typed into, and whether typing was its only action). Without them the rules are as strict as before."""
    problems: list[str] = []
    if not assertions:
        return False, ["no check was proposed"], []
    if len(assertions) > MAX_ASSERTIONS:
        assertions = assertions[:MAX_ASSERTIONS]
    for a in assertions:
        msg = well_formed(a)
        if msg:
            problems.append(msg)
    results = run_all(assertions, final, start_url=start_url)

    def changed(a: Assertion) -> bool:
        return did_actions and before_trigger is not None and _changed(a, before_trigger, final, start_url)

    # An extra "X is not visible" check that is untrue on the final page while the other checks are true AND changed
    # because of the action: the AI described one detail wrongly (e.g. "the 'Add to cart' button is gone" on a page
    # with six of them). Set it aside instead of failing a proven outcome - unless disappearing IS the outcome.
    if expected and not GONE_RE.search(expected):
        keep = [r for r in results if r.passed or r.assertion.type not in _ABSENCE]
        if len(keep) < len(results) and keep and all(r.passed for r in keep) \
                and any(changed(r.assertion) for r in keep):
            assertions = [r.assertion for r in keep]
            results = keep

    for r in results:
        if not r.passed:
            problems.append(f"'{r.assertion.describe()}' is not true on the page ({r.actual})")
    if did_actions and before_trigger is not None:
        outcome = [a for a in assertions if _changed(a, before_trigger, final, start_url)]
        if not outcome and expects_no_change and page_unchanged(before_trigger, final):
            outcome = ["the expected result says the page stays the same, and nothing on it changed"]
        if not outcome and only_typed and typed_into:
            outcome = [a for a in assertions if a.type in _FIELD_PROPERTY and a.locator in typed_into]
        if not outcome:
            problems.append("none of the checks changed because of the action: they were already true before it, "
                            "so they do not prove the expected result")
    return (not problems), problems, results
