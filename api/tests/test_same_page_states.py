"""A second state of an address already tested (after a search, an opened tab) is not a new page: the same page
name, numbering that continues, and the AI is told which tests exist already."""
from explorer.crawler import CrawlConfig, _Crawl
from explorer.page_snapshot import PageSnapshot
from generation.schema import Check, GeneratedTestCase, Step
from generation.test_case_generator import GenerationResult


def _snap(text: str) -> PageSnapshot:
    el = {"id": "e1", "tag": "button", "role": "button", "name": text, "type": None, "href": None, "attrs": {},
          "locator": {"role": "button", "name": text}, "form": None}
    return PageSnapshot({"url": "https://app.test/leave/list", "title": "Leave", "lang": "en", "headings": [{"level": 1, "text": text}],
                         "forms": [], "elements": [el], "tables": [], "dialogs": [], "messages": [], "cells": [],
                         "text_excerpt": text, "text_length": len(text),
                         "flags": {"iframes": 0, "canvas": 0, "shadow_roots": 0, "elements_truncated": False}})


def test_second_state_of_a_page_continues_it(store):
    seen = []

    def gen(llm, snap, **kw):
        seen.append(kw)
        prefix = kw.get("id_prefix") or "TC_LEAVE_LIST"
        start = kw.get("start_index", 1)
        title = "Search" if not kw.get("id_prefix") else "Approve"
        cases = [GeneratedTestCase(id=f"{prefix}_{start + i:03d}", title=f"{title} {i}", type="positive", expected_result="x",
                                   steps=[Step(n=1, action="navigate", value="{{PAGE_URL}}")], checks=[Check(check="url_unchanged")],
                                   page_name="leave_list" if not kw.get("id_prefix") else "leave_list_after_search")
                 for i in range(2)]
        return GenerationResult(cases=cases, page_name=cases[0].page_name, page_key=snap.url + str(len(seen)))

    c = _Crawl(CrawlConfig(start_url="https://app.test/"), None, store, None, gen, lambda e: None, lambda: False, None)
    c.run_id = store.create_run("https://app.test/", {})
    assert c.process(_snap("Leave list"), depth=0, parent_url=None) == "generated"
    assert c.process(_snap("Leave list with results and Approve buttons"), depth=1, parent_url=None) == "generated"
    assert seen[1]["existing_titles"] == ["Search 0", "Search 1"] and seen[1]["start_index"] == 3
    docs = sorted(store.cases.find({"run_id": c.run_id}), key=lambda d: d["id"])
    assert [d["id"] for d in docs] == ["TC_LEAVE_LIST_001", "TC_LEAVE_LIST_002", "TC_LEAVE_LIST_003", "TC_LEAVE_LIST_004"]
    assert {d["page_name"] for d in docs} == {"leave_list"}
