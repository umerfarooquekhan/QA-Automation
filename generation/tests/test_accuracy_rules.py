"""Generic accuracy rules of the test case generator, on an app page built the way many admin apps are:
labels drawn next to fields (not linked), icon-only row buttons, an autocomplete field, dates in the field's own
placeholder format (here yyyy-dd-mm), a record count, and a tab bar repeated on every record page."""
from __future__ import annotations

import pytest
from playwright.sync_api import sync_playwright

from explorer.page_snapshot import capture_snapshot, element_signature, is_repeatable
from generation.test_case_generator import generate_test_cases

PAGE = """<!doctype html><html><head><title>HR</title></head><body>
<main>
 <h1>Employee List</h1>
 <div class="tabs"><a href="/emp/7/details">Personal Details</a> <a href="/emp/7/contact">Contact Details</a></div>
 <form onsubmit="return false">
  <div class="input-group"><div class="label-wrap"><label class="lbl">Username *</label></div><div><input id="u1"></div></div>
  <div class="input-group"><label class="lbl">Employee Name</label>
    <div class="ac-autocomplete-wrapper"><input placeholder="Type for hints..."></div></div>
  <div class="input-group"><label class="lbl">From Date</label><input placeholder="yyyy-dd-mm"></div>
  <div class="input-group"><label class="lbl">To Date</label><input placeholder="yyyy-dd-mm"></div>
  <div class="input-group"><label class="lbl">Employee Id</label><input value="0491"></div>
  <button type="button">Search</button>
  <button type="button">Add</button>
 </form>
 <span>(9) Records Found</span>
 <table><thead><tr><th>Name</th><th>Actions</th></tr></thead><tbody><tr><td>Odis Adalwin</td><td>
   <button type="button"><i class="bi-pencil-fill"></i></button>
   <button type="button"><i class="bi-trash"></i></button></td></tr></tbody></table>
</main></body></html>"""


@pytest.fixture(scope="module")
def snap():
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.route("http://hr.test/**", lambda r: r.fulfill(body=PAGE, content_type="text/html"))
        page.goto("http://hr.test/emp/list")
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
        self.cases, self.prompts = cases, []

    def chat_json(self, messages, **_kw):
        self.prompts.append(messages[-1]["content"])
        return {"page_name": "employee_list", "page_summary": "list", "test_cases": self.cases}


def nav():
    return {"n": 1, "action": "navigate", "value": "{{PAGE_URL}}"}


def case(title, steps, checks, *, type_="positive", expected="The list is shown.", source="dom_fact"):
    return {"title": title, "type": type_, "priority": "high", "steps": [nav(), *steps], "expected_result": expected,
            "checks": checks, "source": source, "confidence": "high", "needs_review": False}


def run(snap, cases, **kw):
    return generate_test_cases(FakeLLM(cases), snap, **kw)


def test_snapshot_reads_visual_labels_icons_and_suggestion_fields(snap):
    user = el(snap, vlabel="Username")
    assert user["name"] == "" and user["locator"]["label"] is None      # the page does not link the label
    emp = el(snap, vlabel="Employee Name")
    assert emp["attrs"].get("suggest") is True and emp["name"] == "Type for hints..."
    assert el(snap, vlabel="Delete icon")["role"] == "button"
    assert el(snap, vlabel="Edit icon")["role"] == "button"
    assert el(snap, name="Search").get("vlabel") is None               # a named button keeps its own name
    text = snap.to_prompt_text()
    assert "label='Username'" in text and "label='Employee Name'" in text and "suggest" in text


def test_steps_use_the_label_a_user_sees(snap):
    u = el(snap, vlabel="Username")["id"]
    res = run(snap, [case("Search by username", [{"n": 2, "action": "fill", "target": u, "value": "Odis"},
                                                 {"n": 3, "action": "click", "target": el(snap, name="Search")["id"]}],
                          [{"check": "url_unchanged"}])])
    [c] = res.cases
    assert c.steps[1].to_text() == "Enter 'Odis' in the 'Username' field"
    assert "unlabeled" not in " ".join(s.to_text() for s in c.steps)


def test_dates_follow_the_fields_own_format(snap):
    f, t = el(snap, vlabel="From Date")["id"], el(snap, vlabel="To Date")["id"]
    search = {"n": 4, "action": "click", "target": el(snap, name="Search")["id"]}
    res = run(snap, [
        case("Search a date range (wrong order)", [{"n": 2, "action": "fill", "target": f, "value": "2026-01-01"},
                                                    {"n": 3, "action": "fill", "target": t, "value": "2026-12-31"}, search],
             [{"check": "url_unchanged"}]),
        case("Search a date range", [{"n": 2, "action": "fill", "target": f, "value": "2026-01-01"},
                                     {"n": 3, "action": "fill", "target": t, "value": "2026-31-12"}, search],
             [{"check": "url_unchanged"}]),
        case("Invalid date format is rejected", [{"n": 2, "action": "fill", "target": f, "value": "2026-31-12"}, search],
             [{"check": "message_visible"}], type_="validation", expected="An invalid date error is shown."),
        case("Impossible date is rejected", [{"n": 2, "action": "fill", "target": f, "value": "2026-45-13"}, search],
             [{"check": "message_visible"}], type_="validation", expected="An invalid date error is shown."),
    ])
    assert sorted(c.title for c in res.cases) == ["Impossible date is rejected", "Invalid date format is rejected", "Search a date range"]
    reasons = {r["title"]: " ".join(r["reasons"]) for r in res.rejected}
    assert "'2026-12-31' is not a real date in the field's format yyyy-dd-mm" in reasons["Search a date range (wrong order)"]
    fixed = next(c for c in res.cases if c.title == "Invalid date format is rejected")
    assert fixed.steps[1].value == "2026-32-13"        # a real date in an invalid-date test becomes an impossible one


def test_suggestion_fields_pick_a_suggestion_instead_of_an_invented_name(snap):
    emp = el(snap, vlabel="Employee Name")["id"]
    res = run(snap, [case("Search by employee name",
                          [{"n": 2, "action": "fill", "target": emp, "value": "John Doe"},
                           {"n": 3, "action": "click", "target": el(snap, name="Search")["id"]}],
                          [{"check": "url_unchanged"}], expected="Only John Doe is listed.")])
    [c] = res.cases
    step = c.steps[1]
    assert step.pick_suggestion and step.value == "Jo"
    assert step.to_text() == "Type 'Jo' in the 'Employee Name' field and choose the first suggestion from the list"
    assert c.needs_review and c.source == "assumed"       # the expected result named an invented person


def test_button_click_never_promises_a_new_url(snap):
    res = run(snap, [case("Add opens the add form", [{"n": 2, "action": "click", "target": el(snap, name="Add")["id"]}],
                          [{"check": "url_changed"}], type_="navigation", expected="The add employee form is shown.")])
    [c] = res.cases
    assert [k.check for k in c.checks] == ["page_changed"]


def test_data_that_changes_is_not_checked_and_bad_cases_are_rejected(snap):
    emp_id = el(snap, vlabel="Employee Id")["id"]
    u = el(snap, vlabel="Username")["id"]
    res = run(snap, [
        case("Page shows the records count", [], [{"check": "text_visible", "value": "(9) Records Found"},
                                                  {"check": "text_visible", "value": "Employee List"}], type_="ui"),
        case("Employee id is prefilled", [], [{"check": "attribute_equals", "target": emp_id, "attribute": "value",
                                               "value": "0491"}], type_="ui"),
        case("Username typed twice", [{"n": 2, "action": "fill", "target": u, "value": "a"},
                                      {"n": 3, "action": "fill", "target": u, "value": "b"}], [{"check": "url_unchanged"}]),
        case("Delete the first row", [{"n": 2, "action": "click", "target": el(snap, vlabel="Delete icon")["id"]}],
             [{"check": "message_visible"}], type_="negative"),
    ])
    assert [c.title for c in res.cases] == ["Page shows the records count"]
    assert [(k.check, k.value) for k in res.cases[0].checks] == [("text_visible", "Employee List")]
    reasons = {r["title"]: " ".join(r["reasons"]) for r in res.rejected}
    assert "no valid checks left" in reasons["Employee id is prefilled"]
    assert "fills the same field twice" in reasons["Username typed twice"]
    assert "destructive" in reasons["Delete the first row"]


def test_look_only_cases_become_one(snap):
    res = run(snap, [
        case("Buttons visible", [], [{"check": "element_visible", "target": el(snap, name="Search")["id"]}], type_="ui"),
        case("Heading shown", [], [{"check": "text_visible", "value": "Employee List"}], type_="ui"),
        case("Add enabled", [], [{"check": "element_enabled", "target": el(snap, name="Add")["id"]}], type_="positive"),
    ])
    [c] = res.cases
    assert c.title == "Page shows its key elements" and len(c.checks) == 3 and c.type == "ui"
    assert "texts shown: 'Employee List'" in c.expected_result


def test_a_tab_bar_repeated_on_every_record_page_is_tested_once(snap):
    tab = el(snap, name="Personal Details")
    assert is_repeatable(tab)
    shared = {element_signature(e) for e in snap.elements if is_repeatable(e)}   # as if an earlier page had it
    llm = FakeLLM([case("Personal Details tab opens", [{"n": 2, "action": "click", "target": tab["id"]}],
                        [{"check": "url_contains", "value": "/emp/7/details"}], type_="navigation")])
    res = generate_test_cases(llm, snap, shared_signatures=shared)
    assert [c.title for c in res.cases] == ["Page opens and shows its main heading"]   # the tab test is dropped
    assert "already covered on other pages" in " ".join(res.rejected[0]["reasons"])
    assert "'Personal Details'" in llm.prompts[0] and "[SHARED]" in llm.prompts[0]


def test_search_for_invented_data_is_rejected(snap):
    emp_id = el(snap, vlabel="Employee Id")["id"]
    search = {"n": 3, "action": "click", "target": el(snap, name="Search")["id"]}
    res = run(snap, [
        case("Search by employee id", [{"n": 2, "action": "fill", "target": emp_id, "value": "123445z"}, search],
             [{"check": "url_unchanged"}], expected="The matching employee is listed."),
        case("Search for a name shown in the table", [{"n": 2, "action": "fill", "target": el(snap, vlabel="Username")["id"],
                                                       "value": "Odis"}, search],
             [{"check": "url_unchanged"}], expected="The list is filtered."),
    ])
    assert [c.title for c in res.cases] == ["Search for a name shown in the table"]
    assert "invented data" in " ".join(res.rejected[0]["reasons"])


def test_negative_suggestion_test_chooses_nothing(snap):
    emp = el(snap, vlabel="Employee Name")["id"]
    res = run(snap, [case("Search a non-existing employee",
                          [{"n": 2, "action": "fill", "target": emp, "value": "zzz"},
                           {"n": 3, "action": "click", "target": el(snap, name="Search")["id"]}],
                          [{"check": "message_visible"}], type_="negative", expected="No records are found.")])
    [c] = res.cases
    step = c.steps[1]
    assert step.value == "zzz" and step.skip_suggestion and not step.pick_suggestion
    assert step.to_text() == "Type 'zzz' in the 'Employee Name' field without choosing a suggestion"
    assert c.needs_review and c.source == "assumed"


def test_saved_records_get_unique_values(snap):
    u, emp_id = el(snap, vlabel="Username")["id"], el(snap, vlabel="Employee Id")["id"]
    res = run(snap, [case("Add a user", [{"n": 2, "action": "fill", "target": u, "value": "jdoe"},
                                         {"n": 3, "action": "click", "target": el(snap, name="Add")["id"]}],
                          [{"check": "message_visible"}], expected="The user is saved.")])
    [c] = res.cases
    fills = {s.target: s.value for s in c.steps if s.action == "fill"}
    assert fills[u] == "jdoe{{UNIQUE}}"
    assert fills[emp_id] == "{{UNIQUE}}"                    # the id the form suggested would be taken by another run
    assert [s.action for s in c.steps] == ["navigate", "fill", "fill", "click"]
    assert [s.n for s in c.steps] == [1, 2, 3, 4]


def test_tests_that_need_a_file_upload_are_rejected(snap):
    res = run(snap, [case("Upload a profile photo", [{"n": 2, "action": "click", "target": el(snap, name="Add")["id"]}],
                          [{"check": "message_visible"}], expected="The photo is uploaded and shown.")])
    assert not [c for c in res.cases if c.title == "Upload a profile photo"]
    assert "file" in " ".join(res.rejected[0]["reasons"])


def test_unique_placeholder_gets_new_digits_every_time():
    from executor.case_input import Values
    v = Values("https://x.test")
    a, b = v.resolve("jdoe{{UNIQUE}}"), v.resolve("jdoe{{UNIQUE}}")
    assert a.startswith("jdoe") and len(a) == 10 and a[4:].isdigit()
    assert a != b or v.resolve("{{UNIQUE}}") != v.resolve("{{UNIQUE}}")
