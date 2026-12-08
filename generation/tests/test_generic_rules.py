"""More generic generator rules, on a record page built like many large apps (React/Vue admin, ERP, CRM):
date pickers whose placeholder is only "From" / "To", a div-based data grid (role=table/row/cell), a version
footer, workflow buttons (Approve / Reject) and a Save that writes over an existing record (/emp/7/...)."""
from __future__ import annotations

import pytest
from playwright.sync_api import sync_playwright

from explorer.page_snapshot import capture_snapshot
from generation.test_case_generator import CHANGES_DATA_NOTE, generate_test_cases

PAGE = """<!doctype html><html><head><title>HR</title></head><body><main>
 <h1>Leave requests</h1>
 <form onsubmit="return false">
  <div class="group"><label class="lbl">Employee Name</label><div class="x-autocomplete"><input placeholder="Type for hints..."></div></div>
  <div class="group"><label class="lbl">Date of Application</label><input placeholder="From"> <input placeholder="To"></div>
  <div class="group"><label class="lbl">Date of Birth</label><input placeholder="yyyy-dd-mm"></div>
  <div class="group"><label class="lbl">Comments</label><textarea></textarea></div>
  <button type="button">Search</button>
  <button type="button">Save</button>
 </form>
 <div role="table"><div role="row"><div role="columnheader">Employee</div><div role="columnheader">Status</div></div>
   <div role="row"><div role="cell">Sara Tencrady</div><div role="cell">Pending Approval</div>
   <div role="cell"><button type="button">Approve</button><button type="button">Reject</button></div></div></div>
 <a href="/payroll/pay-grades">Pay Grades</a>
 <footer><p>OrangeApp OS 5.9</p><p>Leave requests</p></footer>
</main></body></html>"""


@pytest.fixture(scope="module")
def snap():
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.route("http://hr.test/**", lambda r: r.fulfill(body=PAGE, content_type="text/html"))
        page.goto("http://hr.test/emp/7/leave")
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
        return {"page_name": "leave_requests", "page_summary": "x", "test_cases": self.cases}


def case(title, steps, checks, *, type_="positive", expected="The list is shown."):
    return {"title": title, "type": type_, "priority": "high", "expected_result": expected, "source": "dom_fact",
            "confidence": "high", "needs_review": False, "checks": checks,
            "steps": [{"n": 1, "action": "navigate", "value": "{{PAGE_URL}}"}, *steps]}


def run(snap, cases):
    return generate_test_cases(FakeLLM(cases), snap)


def fill(target, value, n=2):
    return {"n": n, "action": "fill", "target": target, "value": value}


def click(target, n=3):
    return {"n": n, "action": "click", "target": target}


def test_date_pickers_with_from_to_placeholders_get_the_pages_date_format(snap):
    frm = el(snap, tag="input", name="From")["id"]
    res = run(snap, [case("From date rejects an invalid date", [fill(frm, "2024-13-01"), click(el(snap, name="Search")["id"])],
                          [{"check": "message_visible"}], type_="validation", expected="An error says the date is invalid.")])
    [c] = res.cases
    assert c.steps[1].value == "2026-32-13"           # 2024-13-01 is 13 January in yyyy-dd-mm: a valid date


def test_validation_about_another_field_still_chooses_a_suggestion(snap):
    emp = el(snap, vlabel="Employee Name")["id"]
    comments = el(snap, tag="textarea")["id"]
    res = run(snap, [
        case("Comments accept long text", [fill(emp, "a"), fill(comments, "x" * 20, 3), click(el(snap, name="Save")["id"], 4)],
             [{"check": "message_visible"}], type_="validation", expected="The Comments field shows a length error."),
        case("Employee Name rejects a name not chosen from the list", [fill(emp, "zzz"), click(el(snap, name="Save")["id"])],
             [{"check": "message_visible"}], type_="validation", expected="Employee Name shows Invalid."),
    ])
    other, own = res.cases
    assert other.steps[1].pick_suggestion and not other.steps[1].skip_suggestion
    assert own.steps[1].skip_suggestion and not own.steps[1].pick_suggestion


def test_suggestions_appear_test_checks_the_list(snap):
    emp = el(snap, vlabel="Employee Name")["id"]
    res = run(snap, [case("Employee Name offers suggestions", [fill(emp, "a")],
                          [{"check": "element_visible", "target": emp}], type_="ui",
                          expected="A list of suggestions appears while typing.")])
    [c] = res.cases
    assert [k.check for k in c.checks] == ["suggestions_visible"] and c.steps[1].skip_suggestion


def test_look_checks_never_depend_on_data_or_versions(snap):
    res = run(snap, [case("Page shows its parts", [], [
        {"check": "text_visible", "value": "Sara Tencrady"}, {"check": "text_visible", "value": "Pending Approval"},
        {"check": "text_visible", "value": "OrangeApp OS 5.9"}, {"check": "text_visible", "value": "Leave requests"},
        {"check": "attribute_equals", "target": el(snap, name="Search")["id"], "attribute": "class", "value": "active"},
    ], type_="ui")])
    [c] = res.cases
    assert [(k.check, k.value) for k in c.checks] == [("text_visible", "Leave requests")]


def test_workflow_buttons_and_saving_over_a_record_need_a_person(snap):
    emp = el(snap, vlabel="Employee Name")["id"]
    res = run(snap, [
        case("Approve a request", [click(el(snap, name="Approve")["id"], 2)], [{"check": "message_visible"}],
             expected="The request is approved."),
        case("Save the record", [fill(emp, "a"), click(el(snap, name="Save")["id"])], [{"check": "message_visible"}],
             expected="A success message is shown."),
        case("Search requests", [fill(emp, "a"), click(el(snap, name="Search")["id"])], [{"check": "url_unchanged"}],
             expected="The list is filtered."),
        case("Open pay grades", [click(el(snap, name="Pay Grades")["id"], 2)], [{"check": "page_changed"}],
             type_="navigation", expected="The pay grades page opens."),
    ])
    by = {c.title: c for c in res.cases}
    for t in ("Approve a request", "Save the record"):
        assert by[t].needs_review and CHANGES_DATA_NOTE in by[t].preconditions, t
    for t in ("Search requests", "Open pay grades"):
        assert CHANGES_DATA_NOTE not in by[t].preconditions, t
