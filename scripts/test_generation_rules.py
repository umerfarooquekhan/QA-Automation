"""Quality-rule check for the test case generator. No DeepSeek, no internet, no MongoDB needed.

    python scripts/test_generation_rules.py

A fake LLM returns good AND deliberately bad test cases for a local page; we check that the generator
keeps the good ones and rejects/repairs the bad ones (the problems found in a real review of generated cases).
"""
import http.server
import sys
import tempfile
import threading
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.browser import BrowserSession  # noqa: E402
from explorer.click_discovery import pick_candidates  # noqa: E402
from explorer.page_snapshot import capture_snapshot, element_signature, is_chrome  # noqa: E402
from generation.test_case_generator import generate_test_cases  # noqa: E402

PAGE = """<!doctype html><html><head><title>Items</title></head><body style="margin:0">
<div style="height:60px"><button id="menu">Open Menu</button>
<a id="cart" data-test="cart-link" href="#" onclick="return false" style="display:inline-block;width:30px;height:30px;background:#ccc"></a></div>
<main><h1>Items</h1>
<a id="item" href="/item.html?id=4">Backpack</a>
<a id="plain" href="#" onclick="return false">Details link</a>
<select aria-label="Sort"><option>A to Z</option><option>Z to A</option></select>
<input type="password" placeholder="Secret" aria-label="Secret"></main>
<footer><a id="tw" href="https://twitter.com/acme">X</a><a id="fb" href="https://facebook.com/acme">Facebook</a></footer>
</body></html>"""


class _H(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def case(title, steps, checks, type="negative", **kw):
    d = {"title": title, "type": type, "priority": "medium", "preconditions": [],
         "steps": [{"n": 1, "action": "navigate", "value": "{{PAGE_URL}}"}, *steps],
         "expected_result": "x", "checks": checks, "source": "dom_fact", "confidence": "high", "needs_review": False}
    d.update(kw)
    return d


def main() -> None:
    root = Path(tempfile.mkdtemp(prefix="rules_"))
    (root / "items.html").write_text(PAGE, encoding="utf-8")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(_H, directory=str(root)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/items.html"
    failures = []

    def check(name, cond, extra=""):
        print(f"  {'OK  ' if cond else 'FAIL'} {name} {extra}")
        if not cond:
            failures.append(name)

    try:
        with BrowserSession(headless=True) as bs:
            bs.goto(url)
            snap = capture_snapshot(bs.page)
        ids = {e["name"] or e["testid"]: e["id"] for e in snap.elements}
        el = {e["id"]: e for e in snap.elements}
        MENU, CART, ITEM, PLAIN, SORT, PW, TW, FB = (
            ids["Open Menu"], ids["cart-link"], ids["Backpack"], ids["Details link"], ids["Sort"], ids["Secret"], ids["X"], ids["Facebook"])

        print("Page chrome detection")
        check("menu button + cart (no <header> tag, top of page) count as header", el[MENU]["region"] == "header" and el[CART]["region"] == "header")
        check("footer links are footer", el[TW]["region"] == "footer")
        check("page content is not chrome", not is_chrome(el[ITEM]) and not is_chrome(el[SORT]))
        cands = {c["id"] for c in pick_candidates(snap.data, snap.url, 12)}
        check("click discovery now considers the header menu button", MENU in cands and CART in cands)

        cases = [
            case("Backpack link opens item page", [{"action": "click", "target": ITEM}],
                 [{"check": "url_contains", "value": "/item.html"}], type="navigation"),
            case("Details link leaves the page", [{"action": "click", "target": PLAIN}],
                 [{"check": "url_changed"}, {"check": "url_contains", "value": "/items.html"}], type="navigation"),
            case("Click X link", [{"action": "click", "target": TW}], [{"check": "url_changed"}], type="navigation"),
            case("X link href", [], [{"check": "attribute_equals", "target": TW, "attribute": "href", "value": "https://twitter.com/acme"}], type="ui"),
            case("Facebook link wrong href", [], [{"check": "attribute_equals", "target": FB, "attribute": "href", "value": "https://facebook.com/WRONG"}], type="ui"),
            case("Password masked", [], [{"check": "attribute_equals", "target": PW, "attribute": "type", "value": "password"}], type="ui"),
            case("Password masked (again)", [], [{"check": "attribute_equals", "target": PW, "attribute": "type", "value": "password"}], type="ui"),
            case("Sort is visible", [], [{"check": "element_visible", "target": SORT}], type="ui"),
            case("Secret field is visible", [], [{"check": "element_visible", "target": PW}], type="ui"),
            case("Cart is visible", [], [{"check": "element_visible", "target": CART}], type="ui"),
        ]

        class FakeLLM:
            def chat_json(self, messages, **kw):
                self.last_prompt = messages[1]["content"]
                return {"page_name": "items", "page_summary": "Items", "test_cases": cases}

        llm = FakeLLM()
        print("\nRun 1: first page of a crawl (nothing shared yet)")
        r = generate_test_cases(llm, snap)
        titles = {c.title: c for c in r.cases}
        rej = {x["title"]: "; ".join(x["reasons"]) for x in r.rejected}
        check("link to a real destination keeps url_contains", any(k.check == "url_contains" for k in titles["Backpack link opens item page"].checks))
        check("url_contains with the page's OWN url is dropped, url_changed stays",
              [k.check for k in titles["Details link leaves the page"].checks] == ["url_changed"])
        check("clicking an external link is rejected", "another website" in rej.get("Click X link", ""), f"-> {rej.get('Click X link')}")
        check("correct href check is kept", "X link href" in titles)
        check("wrong href value is dropped (and the test rejected: nothing left to check)", "Facebook link wrong href" in rej, f"-> {rej.get('Facebook link wrong href')}")
        check("identical test is rejected", "same steps and checks" in rej.get("Password masked (again)", ""))
        merged = [c for c in r.cases if c.title.startswith("Key page elements")]
        check("3 single-element presence tests became ONE", len(merged) == 1 and len(merged[0].checks) == 3, f"-> {[c.title for c in r.cases]}")
        check("password-masked test stays separate", "Password masked" in titles)
        check("no [SHARED] marker in the first page's prompt", "[SHARED]" not in llm.last_prompt)

        print("\nRun 2: a later page - header/footer controls were covered on earlier pages")
        shared = {element_signature(e) for e in snap.elements if is_chrome(e)}
        r2 = generate_test_cases(llm, snap, shared_signatures=shared)
        rej2 = {x["title"]: "; ".join(x["reasons"]) for x in r2.rejected}
        check("prompt marks header/footer controls as [SHARED]", llm.last_prompt.count("[SHARED]") == 4, f"-> {llm.last_prompt.count('[SHARED]')} markers")
        check("test that only covers shared chrome is rejected", "already covered" in rej2.get("X link href", "") and "already covered" in rej2.get("Cart is visible", ""))
        m2 = [c for c in r2.cases if c.title.startswith("Key page elements")]
        check("remaining presence tests merged without the cart", len(m2) == 1 and len(m2[0].checks) == 2, f"-> {[len(c.checks) for c in m2]}")
        check("page-specific tests unaffected", "Backpack link opens item page" in {c.title for c in r2.cases})
    finally:
        srv.shutdown()
    print("\nALL OK" if not failures else f"\nFAILED: {failures}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()