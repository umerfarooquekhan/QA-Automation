"""Structural rules on a shop-style page (a different kind of site than the HR pages of the other tests):
a product grid, a floating chat button, sort / filter / search, and a sign-up form with a browser date field.
The fake AI answers with the mistakes models typically make; the rules must catch them from the page's
structure, not from words of one site."""
from __future__ import annotations

import pytest
from playwright.sync_api import sync_playwright

from explorer.page_snapshot import capture_snapshot, is_chrome, is_repeatable
from generation.test_case_generator import generate_test_cases

CARD = """<a class="card" href="/product/{id}"><img alt="" src="data:,"><h5 class="card-title">{name}</h5>
          <span class="price">${price}</span></a>"""
PAGE = """<!doctype html><html><head><title>Shop</title>
<style>.chat{position:fixed;right:16px;bottom:16px}</style></head><body>
<header><a href="/">Shop</a> <a href="/auth/login">Sign in</a></header>
<main>
 <h1>All products</h1>
 <label for="sort">Sort</label><select id="sort"><option>Name (A - Z)</option><option>Price (High - Low)</option></select>
 <label><input type="checkbox" id="eco"> Show only eco-friendly products</label>
 <input aria-label="Search" placeholder="Search"> <button type="button">Search</button>
 <div class="grid">""" + "".join(CARD.format(id=f"01ABCDEFGHJKMNPQRSTVWXYZ0{i}", name=n, price=p)
                                for i, (n, p) in enumerate([("Combination Pliers", "14.15"), ("Claw Hammer", "12.01"),
                                                            ("Thor Hammer", "11.14"), ("Wood Saw", "12.18")])) + """</div>
 <p>There are no products found.</p>
 <h2>Create an account</h2>
 <form onsubmit="return false">
  <label for="dob">Date of Birth *</label><input id="dob" type="date" required>
  <label for="pc">Postal code</label><input id="pc" required>
  <label for="em">Email address *</label><input id="em" type="email" required>
  <button type="submit">Register</button>
 </form>
</main>
<div class="chat"><button type="button">Open chat</button></div>
</body></html>"""


@pytest.fixture(scope="module")
def snap():
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.route("http://shop.test/**", lambda r: r.fulfill(body=PAGE, content_type="text/html"))
        page.goto("http://shop.test/")
        s = capture_snapshot(page)
        b.close()
    return s


def el(snap, **match):
    for e in snap.elements:
        if all(e.get(k) == v for k, v in match.items()):
            return e
    raise AssertionError(f"no element {match}")


class FakeLLM:
    def __init__(self, cases):
        self.cases = cases

    def chat_json(self, messages, **_kw):
        return {"page_name": "home", "page_summary": "x", "test_cases": self.cases}


def case(title, steps, checks, *, type_="positive", expected="The list is shown."):
    return {"title": title, "type": type_, "priority": "high", "expected_result": expected, "source": "dom_fact",
            "confidence": "high", "needs_review": False, "checks": checks,
            "steps": [{"n": 1, "action": "navigate", "value": "{{PAGE_URL}}"}, *steps]}


def run(snap, cases):
    return generate_test_cases(FakeLLM(cases), snap)


def test_page_structure_is_read(snap):
    chat = el(snap, name="Open chat")
    assert chat["region"] == "floating" and is_chrome(chat) and is_repeatable(chat)
    card = el(snap, href="http://shop.test/product/01ABCDEFGHJKMNPQRSTVWXYZ00")
    assert card["attrs"].get("item")
    assert not el(snap, name="Register")["attrs"].get("item")             # a form is not a list of items
    cells = snap.data["cells"]
    assert "Combination Pliers" in cells and "$14.15" in cells


def test_look_only_test_skips_items_and_volatile_text(snap):
    card = el(snap, href="http://shop.test/product/01ABCDEFGHJKMNPQRSTVWXYZ00")["id"]
    res = run(snap, [case("Home shows its parts", [], [
        {"check": "element_visible", "target": el(snap, tag="select")["id"]},
        {"check": "element_visible", "target": card},
        {"check": "text_visible", "value": "Claw Hammer"},
        {"check": "text_visible", "value": "There are no products found."},
        {"check": "text_visible", "value": "All products"},
    ], type_="ui")])
    [c] = res.cases
    assert [(k.check, k.value) for k in c.checks] == [("element_visible", None), ("text_visible", "All products")]


def test_checks_already_true_before_the_action_are_not_proof(snap):
    card = el(snap, href="http://shop.test/product/01ABCDEFGHJKMNPQRSTVWXYZ00")["id"]
    res = run(snap, [
        case("Filter eco products", [{"n": 2, "action": "check", "target": el(snap, type="checkbox")["id"]}],
             [{"check": "url_unchanged"}, {"check": "element_visible", "target": card}],
             expected="Only eco-friendly products are shown."),
        case("Sort by price", [{"n": 2, "action": "select_option", "target": el(snap, tag="select")["id"], "value": "Price (High - Low)"}],
             [{"check": "url_unchanged"}], expected="The most expensive product comes first."),
        case("Sort by name", [{"n": 2, "action": "select_option", "target": el(snap, tag="select")["id"], "value": "Name (A - Z)"}],
             [{"check": "url_unchanged"}], expected="The dropdown shows Name (A - Z) and the page remains unchanged."),
        case("Search a product", [{"n": 2, "action": "fill", "target": el(snap, name="Search", tag="input")["id"], "value": "Pliers"},
                                  {"n": 3, "action": "click", "target": el(snap, name="Search", tag="button")["id"]}],
             [{"check": "url_unchanged"}, {"check": "text_visible", "value": "Claw Hammer"}], expected="Only pliers are listed."),
    ])
    by = {c.title: c for c in res.cases}
    assert [k.check for k in by["Filter eco products"].checks] == ["url_unchanged", "page_changed"]
    assert [k.check for k in by["Sort by price"].checks] == ["url_unchanged", "page_changed"]
    assert by["Sort by name"].needs_review and by["Sort by name"].source == "assumed"
    assert "text_visible" not in [k.check for k in by["Search a product"].checks]


def test_opening_an_item_is_proven_by_a_new_page_not_its_id(snap):
    card = el(snap, href="http://shop.test/product/01ABCDEFGHJKMNPQRSTVWXYZ00")["id"]
    res = run(snap, [case("Open a product", [{"n": 2, "action": "click", "target": card}],
                          [{"check": "url_contains", "value": "/product/01ABCDEFGHJKMNPQRSTVWXYZ00"}],
                          type_="navigation", expected="The product page opens.")])
    [c] = res.cases
    assert [k.check for k in c.checks] == ["page_changed"]


def test_form_rules_are_about_the_field_under_test(snap):
    dob, pc, em = el(snap, type="date")["id"], el(snap, name="Postal code")["id"], el(snap, type="email")["id"]
    reg = el(snap, name="Register")["id"]
    steps = lambda d, e: [{"n": 2, "action": "fill", "target": dob, "value": d},       # noqa: E731
                          {"n": 3, "action": "fill", "target": pc, "value": "12345"},
                          {"n": 4, "action": "fill", "target": em, "value": e}, {"n": 5, "action": "click", "target": reg}]
    res = run(snap, [
        case("Invalid email format", steps("1990-01-01", "not-an-email"), [{"check": "message_visible"}],
             type_="validation", expected="An error is shown for the Email address field."),
        case("Invalid date format", steps("01-01-1990", "a@b.com"), [{"check": "message_visible"}],
             type_="validation", expected="An error is shown for the Date of Birth field."),
        case("Register with valid data", steps("1990-01-01", "jane@example.com"), [{"check": "message_visible"}],
             expected="The account is created."),
    ])
    by = {c.title: c for c in res.cases}
    email_case = by["Invalid email format"]
    assert [s.value for s in email_case.steps[1:4]] == ["1990-01-01", "12345", "not-an-email"]   # nothing else touched
    assert "Invalid date format" not in by                             # a browser date field cannot take 01-01-1990
    assert "browser date field" in " ".join(r for x in res.rejected for r in x["reasons"])
    ok = by["Register with valid data"]
    assert ok.steps[2].value == "12345" and "{{UNIQUE}}" in ok.steps[3].value   # postal code is not unique; email is
