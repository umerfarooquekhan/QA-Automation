"""Step 3 check: python scripts/test_step3.py  (run from the project root)

Part A (no database): route templates + page fingerprints.
Part B (needs MongoDB running): run/frontier/page tracking, then cleans up after itself.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from explorer.fingerprint import dom_signature, fingerprint_snapshot, route_template  # noqa: E402


def _snap(url, headings, link_names, extra_buttons=()):
    elements = [{"role": "textbox", "tag": "input", "type": "text", "name": "Search", "region": "main"}]
    elements += [{"role": "link", "tag": "a", "type": None, "name": n, "region": "main"} for n in link_names]
    elements += [{"role": "button", "tag": "button", "type": None, "name": b, "region": "main"} for b in extra_buttons]
    elements.append({"role": "link", "tag": "a", "type": None, "name": "Home", "region": "nav"})
    return {
        "url": url,
        "elements": elements,
        "tables": [{"headers": ["Name", "Role"], "rows": 3}],
        "dialogs": [],
        "headings": [{"level": 1, "text": h} for h in headings],
    }


def part_a() -> None:
    print("Part A - fingerprints")
    cases = [
        ("https://app.io/users/1", "https://app.io/users/2", True),
        ("https://app.io/users/550e8400-e29b-41d4-a716-446655440000", "https://app.io/users/123e4567-e89b-12d3-a456-426614174000", True),
        ("https://app.io/orders/65a1b2c3d4e5f6a7b8c9d0e1", "https://app.io/orders/65a1b2c3d4e5f6a7b8c9d0ff", True),
        ("https://app.io/blog/my-first-post-12", "https://app.io/blog/another-post-99", True),
        ("https://app.io/list?page=1&utm_source=x", "https://app.io/list?page=2", True),
        ("https://app.io/users/", "https://app.io/users", True),
        ("https://APP.io:443/Users", "https://app.io/users", True),
        ("https://app.io/#/reports/5", "https://app.io/#/reports/9", True),
        ("https://app.io/docs#install", "https://app.io/docs", True),
        ("https://app.io/users/1", "https://app.io/orders/1", False),
        ("https://app.io/#/reports/5", "https://app.io/#/billing", False),
        ("https://app.io/list?tab=a", "https://app.io/list?sort=a", False),
    ]
    for a, b, same in cases:
        ok = (route_template(a) == route_template(b)) == same
        print(f"  {'OK ' if ok else 'FAIL'} {'same' if same else 'diff'}: {route_template(a)}  |  {route_template(b)}")
        assert ok, (a, b)

    s1 = _snap("https://app.io/users/1", ["User Alice"], ["Edit Alice", "Orders of Alice"])
    s2 = _snap("https://app.io/users/2", ["User Bob"], ["Edit Bob"])
    s3 = _snap("https://app.io/users/3", ["User Cara"], [], extra_buttons=["Delete user"])
    k1, k2, k3 = (fingerprint_snapshot(s).key for s in (s1, s2, s3))
    print(f"  detail pages Alice vs Bob same key : {k1 == k2}   ({k1})")
    print(f"  page with extra control differs    : {k1 != k3}   ({k3})")
    assert k1 == k2 and k1 != k3
    assert dom_signature(s1) == dom_signature(s2)
    print("Part A OK\n")


def part_b() -> None:
    print("Part B - MongoDB tracking")
    from storage.store import Store

    store = Store()
    try:
        store.ping()
    except Exception as exc:
        print(f"  MongoDB not reachable: {exc}")
        print("  Start MongoDB (Community Server service / Atlas URI in .env) and run again.")
        return
    run_tracking_tests(store)


def run_tracking_tests(store) -> None:
    store.ensure_indexes()
    run_id = store.create_run("https://app.io/login", {"max_pages": 30})
    try:
        assert store.add_frontier(run_id, "https://app.io/login", 0) is True
        assert store.add_frontier(run_id, "https://app.io/users/1", 1, "https://app.io/login") is True
        assert store.add_frontier(run_id, "https://app.io/users/2", 1, "https://app.io/login") is False, "same route must dedupe"
        assert store.frontier_counts(run_id) == {"pending": 2}

        first = store.claim_next_frontier(run_id)
        assert first["depth"] == 0 and first["url"].endswith("/login"), "shallowest first"
        assert store.reset_stale_frontier(run_id) == 1, "crash resume puts in_progress back to pending"
        assert store.claim_next_frontier(run_id)["depth"] == 0
        store.finish_frontier(run_id, first["route"], "done")

        key = "app.io/login::abc123def456"
        assert store.is_generated(run_id, key) is False
        store.upsert_page(run_id, key, status="in_progress", url="https://app.io/login", route="app.io/login", signature="abc123def456")
        assert store.is_generated(run_id, key) is False
        store.upsert_page(run_id, key, status="generated", url="https://app.io/login", route="app.io/login",
                          signature="abc123def456", title="Login", test_case_ids=["TC_LOGIN_001", "TC_LOGIN_002"])
        assert store.is_generated(run_id, key) is True
        assert len(store.list_pages(run_id)) == 1, "upsert must not duplicate"
        assert store.get_page(run_id, key)["test_case_ids"] == ["TC_LOGIN_001", "TC_LOGIN_002"]
        print("  frontier :", store.frontier_counts(run_id))
        print("  pages    :", store.page_counts(run_id))
        print("Part B OK")
    finally:
        store.delete_run(run_id)  # leave no test data behind


if __name__ == "__main__":
    part_a()
    part_b()