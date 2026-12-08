"""Patterns of classic server-rendered sites (Java / PHP / .NET portals, banking and back-office apps, older CMS):
labels in the table cell on the left or in bold text above a field, inputs with only a name attribute, a login
box in the sidebar of every page that posts to another address, an edit form that opens filled in, ids generated
on every load, a dropdown without a label, a form with a button named "action", and session ids in links.
None of it is specific to one site: each block is a layout many sites use."""
from __future__ import annotations

import pytest
from playwright.sync_api import sync_playwright

from explorer.fingerprint import route_template, strip_session
from explorer.link_discovery import discover_links
from explorer.page_snapshot import capture_snapshot
from explorer.safety import is_destructive, is_destructive_link
from generation.test_case_generator import CHANGES_DATA_NOTE, _fallback_load_case, generate_test_cases

PAGE = """<!doctype html><html><head><title>Portal | Profile</title></head><body>
<div id="left">
 <h2>Member Services</h2>
 <form name="login" action="/portal/login.do;jsessionid=AB12CD34EF56" method="post">
  <p><b>Username</b></p><div class="in"><input type="text" name="username"></div>
  <p><b>Password</b></p><div class="in"><input type="password" name="password"></div>
  <div class="in"><input type="submit" value="Log In"></div>
 </form>
 <ul>
  <li><a href="/portal/transfer.do;jsessionid=AB12CD34EF56">Transfer Funds</a></li>
  <li><a href="/portal/billpay.do?PHPSESSID=9f8e7d6c5b4a&amp;tab=2">Bill Pay</a></li>
  <li><a href="/portal/logout.do">Log Out</a></li>
  <li><a href="/portal/report.xml">Statement (XML)</a></li>
 </ul>
</div>
<div id="right">
 <h1 class="title">Update Profile</h1>
 <form id="profile" action="/portal/profile.do" method="post">
  <table>
   <tr><td align="right">First Name:</td><td><input name="customer.firstName" value="Maria"></td></tr>
   <tr><td align="right">Last Name:</td><td><input name="customer.lastName" value="Lopez"></td></tr>
   <tr><td align="right">State:</td><td><input name="customer.address.state" value="CA"></td></tr>
   <tr><td align="right">Phone #:</td><td><input id="5f0c2b9e-1d3a-4c55-9a7e-0b1c2d3e4f50" name="customer.phone" value="555-0101"></td></tr>
   <tr><td align="right">Username:</td><td><input name="customer.username" value="mlopez"></td></tr>
   <tr><td></td><td><input type="submit" value="Update Profile"></td></tr>
  </table>
 </form>
 <p><b>Select an account:</b> <select name="accountId"><option>13344</option><option>13355</option></select></p>
 <form id="admin" action="/portal/admin.do" method="post">
  Data mode: <input type="text" name="mode" value="soap">
  <button type="submit" name="action" value="INIT">Initialize</button>
  <button type="submit" name="action" value="CLEAN">Clean</button>
 </form>
 <table><tbody><tr><td><a href="/portal/activity.do?id=13344">13344</a></td><td>$100.00</td></tr>
 <tr><td><a href="/portal/activity.do?id=13355">13355</a></td><td>$50.00</td></tr></tbody></table>
</div>
</body></html>"""


@pytest.fixture(scope="module")
def snap():
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.route("http://portal.test/**", lambda r: r.fulfill(body=PAGE, content_type="text/html"))
        page.goto("http://portal.test/portal/profile.do;jsessionid=AB12CD34EF56")
        s = capture_snapshot(page)
        b.close()
    return s


def el(snap, **match):
    for e in snap.elements:
        if all((e.get(k) if k != "name_attr" else (e.get("locator") or {}).get("name_attr")) == v for k, v in match.items()):
            return e
    raise AssertionError(f"no element {match}")


class FakeLLM:
    def __init__(self, cases):
        self.cases = cases

    def chat_json(self, messages, **_kw):
        self.prompt = messages[-1]["content"]
        return {"page_name": "profile", "page_summary": "x", "test_cases": self.cases}


def case(title, steps, checks, *, type_="positive", expected="The profile is shown."):
    return {"title": title, "type": type_, "priority": "high", "expected_result": expected, "source": "dom_fact",
            "confidence": "high", "needs_review": False, "checks": checks,
            "steps": [{"n": 1, "action": "navigate", "value": "{{BASE_URL}}/portal/profile.do"}, *steps]}


def fill(target, value):
    return {"action": "fill", "target": target, "value": value}


def click(target):
    return {"action": "click", "target": target}


# ------------------------------------------------------------------ what the snapshot sees

def test_labels_from_the_cell_on_the_left_and_bold_text_above(snap):
    assert el(snap, name_attr="customer.firstName")["vlabel"] == "First Name"
    assert el(snap, name_attr="customer.phone")["vlabel"] == "Phone #"
    assert el(snap, name_attr="username")["vlabel"] == "Username"
    assert el(snap, name_attr="password")["vlabel"] == "Password"
    assert el(snap, name_attr="mode")["vlabel"] == "Data mode"


def test_a_dropdown_is_not_named_after_its_options(snap):
    sel = el(snap, tag="select")
    assert sel["name"] != "13344 13355" and "13344" not in (sel["name"] or "")
    assert sel["vlabel"] == "Select an account"


def test_generated_ids_are_never_used_to_find_a_field(snap):
    phone = el(snap, name_attr="customer.phone")
    assert phone["locator"]["id"] is None and "5f0c2b9e" not in phone["locator"]["css"]


def test_a_button_named_action_does_not_break_the_form(snap):
    forms = {f["id"]: f for f in snap.data["forms"]}
    assert forms["admin"]["action"] == "http://portal.test/portal/admin.do"
    assert forms["admin"]["method"] == "post"
    snap.to_prompt_text()                               # used to fail: action was the button, not an address


def test_session_ids_are_taken_out_of_the_page_links_and_forms(snap):
    assert snap.url == "http://portal.test/portal/profile.do"
    hrefs = [e["href"] for e in snap.elements if e.get("href")]
    assert not any("jsessionid" in h.lower() or "phpsessid" in h.lower() for h in hrefs)
    assert "http://portal.test/portal/billpay.do?tab=2" in hrefs
    assert all("jsessionid" not in (f["action"] or "") for f in snap.data["forms"])


def test_links_to_money_pages_are_opened_logout_and_files_are_not(snap):
    urls = {l["url"] for l in discover_links(snap.data, snap.url)}
    assert "http://portal.test/portal/transfer.do" in urls and "http://portal.test/portal/billpay.do?tab=2" in urls
    assert not any("logout" in u or u.endswith(".xml") for u in urls)
    # a BUTTON that moves money is still never clicked
    assert is_destructive("Transfer Funds") and not is_destructive_link("Transfer Funds") and is_destructive_link("Log Out")


def test_strip_session_variants():
    assert strip_session("https://a.test/app/x.jsp;jsessionid=ABC123?q=1") == "https://a.test/app/x.jsp?q=1"
    assert strip_session("https://a.test/x.php?PHPSESSID=abc&id=4") == "https://a.test/x.php?id=4"
    assert strip_session("https://a.test/(S(lit3py55t21z5v55vlm25s55))/Default.aspx") == "https://a.test/Default.aspx"
    assert strip_session("https://a.test/search?q=session&sid=5") == "https://a.test/search?q=session&sid=5"
    assert route_template("https://a.test/a.htm;jsessionid=X1") == route_template("https://a.test/a.htm")


# ------------------------------------------------------------------ what the generator writes

def test_unique_values_only_for_user_name_and_email_fields(snap):
    # judged by the field's own name, never by the words of our label ("the unlabeled field (id ...)")
    from generation.test_case_generator import _id_like
    assert _id_like(el(snap, name_attr="customer.username"))
    for n in ("customer.firstName", "customer.address.state", "customer.phone"):
        assert not _id_like(el(snap, name_attr=n)), n
    unlabeled = {"tag": "input", "role": "textbox", "name": "", "attrs": {}, "locator": {"name_attr": "customer.address.zip"}}
    assert not _id_like(unlabeled)


def test_edit_form_overwrite_is_flagged(snap):
    res = generate_test_cases(FakeLLM([case("Update the profile", [fill(el(snap, name_attr="customer.firstName")["id"], "Ann"),
                                                                    click(el(snap, name="Update Profile")["id"])],
                                            [{"check": "message_visible"}], expected="A confirmation is shown.")]), snap)
    [c] = res.cases
    assert c.needs_review and CHANGES_DATA_NOTE in c.preconditions


def test_leave_field_empty_on_a_filled_in_form_clears_it_first(snap):
    first = el(snap, name_attr="customer.firstName")["id"]
    upd = el(snap, name="Update Profile")["id"]
    res = generate_test_cases(FakeLLM([
        case("Leave First Name empty", [click(upd)], [{"check": "message_visible"}], type_="validation",
             expected="The form is not submitted and First Name shows a required message."),
        case("Submit the form with all fields empty", [click(upd)], [{"check": "message_visible"}], type_="validation",
             expected="Required messages are shown."),
    ]), snap)
    one, all_ = res.cases
    assert [s.action for s in one.steps] == ["navigate", "clear", "click"] and one.steps[1].target == first
    assert one.steps[1].to_text() == "Clear the 'First Name' field"
    cleared = {s.target for s in all_.steps if s.action == "clear"}
    assert len(cleared) == 5 and all_.steps[-1].action == "click"


def test_a_refused_login_posted_to_another_address_is_not_checked_by_the_address(snap):
    user, pw, btn = el(snap, name_attr="username")["id"], el(snap, name_attr="password")["id"], el(snap, name="Log In")["id"]
    res = generate_test_cases(FakeLLM([
        case("Login with a wrong password", [fill(user, "{{USERNAME}}"), fill(pw, "wrong-pass-1"), click(btn)],
             [{"check": "message_visible"}, {"check": "url_unchanged"}], type_="negative",
             expected="Login is rejected and an error message is shown."),
    ]), snap)
    [c] = res.cases
    assert [k.check for k in c.checks] == ["message_visible"]
    # the form that posts to its own page keeps the check
    first, upd = el(snap, name_attr="customer.firstName")["id"], el(snap, name="Update Profile")["id"]
    res2 = generate_test_cases(FakeLLM([case("First name too long", [fill(first, "x" * 300), click(upd)],
                                             [{"check": "message_visible"}, {"check": "url_unchanged"}], type_="validation",
                                             expected="An error says First Name is too long.")]), snap)
    assert "url_unchanged" in [k.check for k in res2.cases[0].checks]


def test_a_form_already_tested_elsewhere_is_marked_shared(snap):
    login_ids = {el(snap, name_attr=n)["id"] for n in ("username", "password")} | {el(snap, name="Log In")["id"]}
    llm = FakeLLM([case("Login works", [fill(el(snap, name_attr="username")["id"], "{{USERNAME}}"),
                                        fill(el(snap, name_attr="password")["id"], "{{PASSWORD}}"),
                                        click(el(snap, name="Log In")["id"])],
                        [{"check": "page_changed"}], expected="The user is logged in.")])
    res = generate_test_cases(llm, snap, shared_element_ids=login_ids)
    assert not res.cases or res.cases[0].title != "Login works"
    assert "[SHARED]" in llm.prompt


def test_clicking_a_data_link_says_any_row_will_do(snap):
    link = el(snap, name="13344")["id"]
    res = generate_test_cases(FakeLLM([case("Open an account", [click(link)], [{"check": "page_changed"}],
                                            type_="navigation", expected="The account activity page opens.")]), snap)
    [c] = res.cases
    assert "any row" in c.steps[1].target_label


def test_page_heading_is_the_pages_own_not_the_sidebar_title(snap):
    basic = _fallback_load_case(snap, snap.url, snap.to_prompt_text(max_chars=200000).lower(),
                                shared_headings={"Member Services"})
    assert basic and basic.checks[0].value == "Update Profile"
