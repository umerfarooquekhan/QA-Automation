"""Check of the quality rules (A password gating, B unverifiable outcomes, C navigation merge), the
vision plumbing (fake LLM) and the JSON salvage. No network, no browser, no MongoDB:  python scripts/test_quality_rules.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.llm_client import LLMClient, LLMError, Usage, salvage_list  # noqa: E402
from core.vision import notes_to_text  # noqa: E402
from explorer.page_snapshot import PageSnapshot  # noqa: E402
from generation.prompts import build_user_message  # noqa: E402
from generation.test_case_generator import generate_test_cases  # noqa: E402

failures: list[str] = []


def check(name, ok, extra=""):
    print(f"  {'OK  ' if ok else 'FAIL'} {name} {extra}")
    if not ok:
        failures.append(name)


def el(i, role, name, **kw):
    base = {"id": f"e{i}", "tag": kw.pop("tag", "a"), "role": role, "name": name, "type": kw.pop("type", None),
            "href": kw.pop("href", None), "region": kw.pop("region", "main"), "attrs": kw.pop("attrs", {}),
            "form": None, "testid": None, "locator": {"role": role, "name": name}}
    base.update(kw)
    return base


def snapshot(url, elements, title="Test"):
    data = {"url": url, "title": title, "elements": elements, "headings": [{"level": 1, "text": title}], "forms": [],
            "tables": [], "dialogs": [], "messages": [], "text_excerpt": "",
            "flags": {"iframes": 0, "canvas": 0, "shadow_roots": 0, "elements_truncated": False}}
    s = PageSnapshot.__new__(PageSnapshot)
    s.data = data
    return s


class FakeLLM:
    def __init__(self, cases):
        self.cases, self.seen = cases, []
        self.usage = Usage()

    def chat_json(self, messages, **kw):
        self.seen.append(messages)
        return {"page_name": "demo", "page_summary": "x", "test_cases": self.cases}


def nav(title, target):
    return {"title": title, "type": "navigation", "priority": "high", "steps": [
        {"n": 1, "action": "navigate", "value": "{{PAGE_URL}}"}, {"n": 2, "action": "click", "target": target}],
        "expected_result": "User is navigated.", "checks": [{"check": "url_changed"}], "source": "dom_fact", "confidence": "high"}


try:
    print("A. password claims need a password input")
    els = [el(1, "textbox", "Display name", tag="input", type="text", attrs={"maxlength": "30"}),
           el(2, "button", "Save", tag="button"), el(3, "link", "Forgot password", href="http://x.test/forgot")]
    snap = snapshot("http://x.test/settings", els)
    cases = [
        {"title": "Password field is masked", "type": "ui", "steps": [{"n": 1, "action": "navigate", "value": "{{PAGE_URL}}"}],
         "expected_result": "The password field is masked.", "checks": [{"check": "element_visible", "target": "e1"}],
         "source": "dom_fact", "confidence": "high"},
        nav("Forgot password link opens its page", "e3"),
    ]
    res = generate_test_cases(FakeLLM(cases), snap)
    titles = [c.title for c in res.cases]
    check("'password masked' rejected on a page without password input", "Password field is masked" not in titles, f"-> {titles}")
    check("'Forgot password' link test is NOT rejected", any("Forgot" in t for t in titles))

    print("B. unverifiable outcomes become assumptions")
    form = [
        {"title": "Valid submit", "type": "positive", "steps": [{"n": 1, "action": "navigate", "value": "{{PAGE_URL}}"},
         {"n": 2, "action": "fill", "target": "e1", "value": "John"}, {"n": 3, "action": "click", "target": "e2"}],
         "expected_result": "The form is submitted successfully.", "checks": [{"check": "message_visible"}],
         "source": "dom_fact", "confidence": "high"},
        {"title": "Over max length", "type": "validation", "steps": [{"n": 1, "action": "navigate", "value": "{{PAGE_URL}}"},
         {"n": 2, "action": "fill", "target": "e1", "value": "{{REPEAT:a:31}}"}, {"n": 3, "action": "click", "target": "e2"}],
         "expected_result": "A validation message is shown for the field.", "checks": [{"check": "message_visible"}],
         "source": "dom_fact", "confidence": "high"},
        {"title": "Empty submit", "type": "validation", "steps": [{"n": 1, "action": "navigate", "value": "{{PAGE_URL}}"},
         {"n": 2, "action": "click", "target": "e2"}],
         "expected_result": "The form is not submitted and a validation message is shown.", "checks": [{"check": "message_visible"}],
         "source": "convention", "confidence": "high"},
    ]
    res = generate_test_cases(FakeLLM(form), snap)
    by = {c.title: c for c in res.cases}
    check("'submitted successfully' -> assumed + needs_review", by["Valid submit"].source == "assumed" and by["Valid submit"].needs_review)
    check("over-maxlength 'validation message' -> assumed + needs_review", by["Over max length"].source == "assumed" and by["Over max length"].needs_review)
    check("'not submitted, validation message' stays convention", by["Empty submit"].source == "convention" and not by["Empty submit"].needs_review)

    print("C. navigation tests are merged")
    links = [el(i, "link", n, href=h, region="nav") for i, (n, h) in enumerate([
        ("Users", "http://x.test/users"), ("Orders", "http://x.test/orders"), ("Manage users", "http://x.test/users"),
        ("Reports", "http://x.test/reports"), ("Settings", "http://x.test/settings2")], start=1)]
    snap2 = snapshot("http://x.test/dash", links)
    navs = [nav(f"Click {l['name']}", l["id"]) for l in links]
    res = generate_test_cases(FakeLLM(navs), snap2)
    n_click = [c for c in res.cases if c.type == "navigation"]
    link_case = [c for c in res.cases if c.title.startswith("Links are visible")]
    check("at most 2 click-through navigation tests", len(n_click) == 2, f"-> {[c.title for c in n_click]}")
    check("one link-check test with the rest", len(link_case) == 1)
    if link_case:
        lc = link_case[0]
        hrefs = [k.value for k in lc.checks if k.check == "attribute_equals"]
        check("link-check holds 3 links (Manage users, Reports, Settings) with path hrefs", sorted(hrefs) == ["/reports", "/settings2", "/users"], f"-> {hrefs}")
        check("link-check is runnable (locators filled, one navigate step)", all(k.locator for k in lc.checks) and len(lc.steps) == 1)

    ext = [el(1, "link", "Help", href="https://example.com/help", region="footer"), el(2, "link", "Docs", href="http://x.test/docs"),
           el(3, "link", "Blog", href="http://x.test/blog"), el(4, "link", "News", href="http://x.test/news"), el(5, "link", "Team", href="http://x.test/team")]
    links_only = {"title": "Footer link", "type": "ui", "steps": [{"n": 1, "action": "navigate", "value": "{{PAGE_URL}}"}],
                  "expected_result": "Help link points to its URL.", "source": "dom_fact", "confidence": "high",
                  "checks": [{"check": "element_visible", "target": "e1"}, {"check": "attribute_equals", "target": "e1", "attribute": "href", "value": "https://example.com/help"}]}
    res = generate_test_cases(FakeLLM([nav(f"Click {l['name']}", l["id"]) for l in ext[1:]] + [links_only]), snapshot("http://x.test/home", ext))
    lc2 = [c for c in res.cases if c.title.startswith("Links are visible")]
    vals = sorted(k.value for k in (lc2[0].checks if lc2 else []) if k.check == "attribute_equals")
    check("external link keeps its full URL in the link-check", "https://example.com/help" in vals, f"-> {vals}")
    check("same-site links are compared by path", "/news" in vals and "/team" in vals, f"-> {vals}")

    print("Vision plumbing")
    fake = FakeLLM([nav("Click Users", "e1")])
    res = generate_test_cases(fake, snap2, visual_notes="UNCLEAR / unlabeled: empty box under password")
    check("visual notes reach the prompt", "VISUAL NOTES" in fake.seen[0][1]["content"] and "empty box" in fake.seen[0][1]["content"])
    res = generate_test_cases(fake, snap2)
    check("no notes -> no VISUAL NOTES section", "VISUAL NOTES" not in fake.seen[1][1]["content"])
    txt = notes_to_text({"visible_elements": ["Heading: Sign in"], "unlabeled_or_unclear": ["empty box"]}, {"viewports_total": 3.0, "tiles": 2})
    check("notes text lists unclear items and warns about uncovered page part", "UNCLEAR" in txt and "first 2 screens" in txt, f"-> {txt[:80]}")

    print("JSON salvage")
    cut = '{"page_name":"p","test_cases":[{"title":"a","steps":[]},{"title":"b","steps":[]},{"title":"c","steps":[{"n":1,'
    s = salvage_list(cut, "test_cases")
    check("keeps the complete test cases of a cut-off reply", s and len(s["test_cases"]) == 2 and s["page_name"] == "p")

    print("F. a page with nothing usable still gets a basic load test")
    res = generate_test_cases(FakeLLM([cases[0]]), snap)     # the only case is rejected (password claim)
    check("fallback page-load test added", [c.title for c in res.cases] == ["Page opens and shows its main heading"], f"-> {[c.title for c in res.cases]}")
    check("it checks the heading text, dom_fact", res.cases and res.cases[0].checks[0].check == "text_visible" and res.cases[0].source == "dom_fact")

    print("G/H. labels, duplicates, data-bound and JS-only results")
    rows = [el(1, "link", "Edit", href="http://x.test/u?id=1", dup=[1, 3]), el(2, "link", "Edit", href="http://x.test/u?id=2", dup=[2, 3]),
            el(3, "link", "Edit", href="http://x.test/u?id=3", dup=[3, 3]), el(4, "link", None, href="http://x.test/list#", testid="cart-link"),
            el(5, "link", "Home", href="http://x.test/home"), el(6, "link", "Help", href="http://x.test/help"),
            el(7, "link", "News", href="http://x.test/news"), el(8, "link", "Blog", href="http://x.test/blog")]
    snap3 = snapshot("http://x.test/list", rows)
    c3 = [nav("Open first edit", "e1"), nav("Open Home", "e5"), nav("Open Help", "e6"), nav("Open News", "e7"), nav("Open Blog", "e8"),
          nav("Cart opens cart page", "e4"),
          {"title": "First user row", "type": "ui", "steps": [{"n": 1, "action": "navigate", "value": "{{PAGE_URL}}"}],
           "expected_result": "The first row shows 'Alice Khan'.", "checks": [{"check": "element_visible", "target": "e5"}],
           "source": "dom_fact", "confidence": "high"}]
    res = generate_test_cases(FakeLLM(c3), snap3)
    by = {c.title: c for c in res.cases}
    check("JS-only link navigation -> assumed + needs_review", by["Cart opens cart page"].source == "assumed" and by["Cart opens cart page"].needs_review)
    check("unlabeled control is not shown by its test id as if it were a name",
          "unlabeled" in by["Cart opens cart page"].steps[1].target_label and "'cart-link' link" not in by["Cart opens cart page"].steps[1].target_label,
          f"-> {by['Cart opens cart page'].steps[1].target_label}")
    check("data in table rows -> assumed + needs_review", by["First user row"].source == "assumed" and by["First user row"].needs_review)
    check("repeated 'Edit' links are told apart", "(#1 of 3)" in by["Open first edit"].steps[1].target_label, f"-> {by['Open first edit'].steps[1].target_label}")
    lc = [c for c in res.cases if c.title.startswith("Links are visible")]
    labels = [k.target_label for k in (lc[0].checks if lc else []) if k.check == "attribute_equals"]
    check("link-check has no repeated-row links beyond one representative", sum("Edit" in l for l in labels) <= 1, f"-> {labels}")

    print("H. attribute tests merge")
    inp = [el(1, "textbox", "Name", tag="input", type="text", attrs={"maxlength": "30"}),
           el(2, "spinbutton", "Age", tag="input", type="number", attrs={"min": "18", "max": "99"}), el(3, "button", "Save", tag="button")]
    snap4 = snapshot("http://x.test/s", inp)
    def attr_case(title, tgt, attr, val):
        return {"title": title, "type": "ui", "steps": [{"n": 1, "action": "navigate", "value": "{{PAGE_URL}}"}],
                "expected_result": f"{attr} is {val}", "checks": [{"check": "attribute_equals", "target": tgt, "attribute": attr, "value": val}],
                "source": "dom_fact", "confidence": "high"}
    res = generate_test_cases(FakeLLM([attr_case("name maxlength", "e1", "maxlength", "30"), attr_case("age min", "e2", "min", "18"),
                                       attr_case("age max", "e2", "max", "99")]), snap4)
    check("3 attribute tests became 1", len(res.cases) == 1 and len(res.cases[0].checks) == 3, f"-> {[c.title for c in res.cases]}")

    print("I. similar form -> prompt tells the AI to write only the differences, max 5 cases")
    fake = FakeLLM([attr_case(f"t{i}", "e1", "maxlength", "30") if False else nav(f"Click {i}", "e1") for i in range(1)])
    generate_test_cases(fake, snap4, similar_to={"title": "Sign in", "url": "http://x.test/login", "n_cases": 7, "new_controls": ["i am not a robot"]})
    msg = fake.seen[0][1]["content"]
    check("SIMILAR PAGE section with new controls in prompt", "SIMILAR PAGE ALREADY COVERED" in msg and "i am not a robot" in msg)

    print("E. CSV has a Checks column")
    import csv, tempfile
    from storage.exporter import write_csv
    p = Path(tempfile.mkdtemp()) / "t.csv"
    res = generate_test_cases(FakeLLM([attr_case("name maxlength", "e1", "maxlength", "30")]), snap4)
    write_csv(res.cases, p)
    rows_ = list(csv.reader(open(p, encoding="utf-8-sig")))
    check("Checks column filled", "Checks" in rows_[0] and "maxlength=30" in rows_[1][rows_[0].index("Checks")], f"-> {rows_[1][rows_[0].index('Checks')]!r}")

    print("G. real browser: select label without options, duplicate links get nth")
    from playwright.sync_api import sync_playwright
    from explorer.page_snapshot import capture_snapshot
    html = ('<label>Role <select><option>Admin</option><option>Editor</option><option>Viewer</option></select></label>'
            '<table><tr><td><a href="/e?1">Edit</a></td></tr><tr><td><a href="/e?2">Edit</a></td></tr></table>')
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        pg = b.new_page()
        pg.set_content(html)
        sn = capture_snapshot(pg)
        b.close()
    sel = [e for e in sn.elements if e["tag"] == "select"][0]
    edits = [e for e in sn.elements if e["name"] == "Edit"]
    check("select name is just 'Role'", sel["name"] == "Role", f"-> {sel['name']!r}")
    check("two 'Edit' links: dup + locator nth", [e["locator"].get("nth") for e in edits] == [0, 1] and edits[1]["dup"] == [2, 2])
finally:
    pass

print("\n" + ("ALL OK" if not failures else f"FAILED: {failures}"))
sys.exit(1 if failures else 0)