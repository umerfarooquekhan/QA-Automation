"""A fake crawl for API tests: writes frontier/pages/cases through the Phase 1 Store methods,
the same calls explorer/crawler.py makes - no browser, no LLM, no internet."""
from __future__ import annotations

from datetime import timedelta
from typing import Optional

from explorer.fingerprint import route_template
from generation.schema import Check, GeneratedTestCase, Step
from storage.store import Store


def make_case(prefix: str, n: int, *, url: str, page_key: str, source: str, type_: str = "positive",
              needs_review: Optional[bool] = None, title: Optional[str] = None) -> GeneratedTestCase:
    return GeneratedTestCase(
        id=f"TC_{prefix}_{n:03d}",
        title=title or f"{prefix.title()} case {n}",
        type=type_,
        priority="medium",
        preconditions=["User is on the page"],
        steps=[Step(n=1, action="navigate", value=url),
               Step(n=2, action="fill", target="e1", value="{{REPEAT:a:31}}", target_label="the 'Name' field"),
               Step(n=3, action="click", target="e2", target_label="the 'Save' button")],
        expected_result=f"Expected result {prefix} {n}",
        checks=[Check(check="url_unchanged"), Check(check="message_visible", target_label="the 'Name' field")],
        source=source,
        confidence="low" if source == "assumed" else "high",
        needs_review=(source == "assumed") if needs_review is None else needs_review,
        page_url=url,
        page_key=page_key,
        page_name=prefix.title(),
    )


def fake_crawl(store: Store, run_id: str, base: str = "http://127.0.0.1:8800",
               *, finished: bool = True, duration_s: Optional[float] = None) -> dict:
    """Pages: / (2 cases), /login.html (3), /app/settings.html (2), /app/orders.html skipped,
    /app/reports.html in progress (no page doc yet), /app/users.html queued."""
    spec = [
        ("HOME", "/", [("dom_fact", "ui"), ("convention", "navigation")]),
        ("SIGN_IN", "/login.html", [("assumed", "positive"), ("convention", "validation"), ("dom_fact", "ui")]),
        ("SETTINGS", "/app/settings.html", [("assumed", "validation"), ("dom_fact", "positive")]),
    ]
    keys = {}
    for depth, (prefix, path, cases) in enumerate(spec):
        url = base + path
        store.add_frontier(run_id, url, depth)
        item = store.claim_next_frontier(run_id)
        key = f"{route_template(url)}::sig{depth}"
        keys[prefix] = key
        store.upsert_page(run_id, key, status="in_progress", url=url, route=item["route"], signature=f"sig{depth}", depth=depth)
        objs = [make_case(prefix, i + 1, url=url, page_key=key, source=s, type_=t) for i, (s, t) in enumerate(cases)]
        store.save_test_cases(run_id, objs)
        store.upsert_page(run_id, key, status="generated", url=url, route=item["route"], signature=f"sig{depth}",
                          depth=depth, title=prefix.title(), page_name=prefix.title(), n_cases=len(objs),
                          warnings=[f"{prefix} warning"], requires_login=depth > 1)
        store.finish_frontier(run_id, item["route"], "done")

    url = base + "/app/orders.html"
    store.add_frontier(run_id, url, 2)
    item = store.claim_next_frontier(run_id)
    store.upsert_page(run_id, f"{item['route']}::login-redirect", status="skipped", url=url, route=item["route"],
                      signature="login-redirect", depth=2, error="redirected to login")
    store.finish_frontier(run_id, item["route"], "skipped")

    if not finished:
        store.add_frontier(run_id, base + "/app/reports.html", 2)
        store.claim_next_frontier(run_id)                        # being opened right now
        store.add_frontier(run_id, base + "/app/users.html", 3)  # waiting in the queue
    else:
        store.update_run(run_id, status="completed", stopped_reason="finished")
        if duration_s is not None:
            run = store.get_run(run_id)
            store.update_run(run_id, started_at=run["created_at"],
                             finished_at=run["created_at"] + timedelta(seconds=duration_s))
    return keys
