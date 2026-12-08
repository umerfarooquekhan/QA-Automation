import pytest

from api.tests.fake_crawler import fake_crawl


@pytest.fixture
def seeded(client, store, new_run):
    run = new_run()
    keys = fake_crawl(store, run["id"])
    return run["id"], keys


def _list(client, run_id, **params):
    r = client.get(f"/api/runs/{run_id}/cases", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_tabs_and_counts(client, seeded):
    run_id, _ = seeded
    data = _list(client, run_id)
    assert data["total"] == 7
    assert data["tab_counts"] == {"all": 7, "plan": 7, "guessed": 2, "removed": 0, "needs_review": 2, "ready": 5, "approved": 0, "rejected": 0}
    assert [c["id"] for c in data["items"]][:2] == ["TC_HOME_001", "TC_HOME_002"]
    nr = _list(client, run_id, tab="needs_review")
    assert {c["id"] for c in nr["items"]} == {"TC_SIGN_IN_001", "TC_SETTINGS_001"}
    assert all(c["review_status"] == "pending" for c in nr["items"])
    assert client.get(f"/api/runs/{run_id}/cases?tab=bogus").status_code == 422


def test_filters_search_and_paging(client, seeded):
    run_id, keys = seeded
    assert _list(client, run_id, source="convention")["total"] == 2
    assert _list(client, run_id, type="validation")["total"] == 2
    page = _list(client, run_id, page=keys["SIGN_IN"])
    assert page["total"] == 3 and page["tab_counts"]["needs_review"] == 1
    assert _list(client, run_id, q="settings case")["total"] == 2
    assert _list(client, run_id, q="tc_home_002")["total"] == 1
    assert _list(client, run_id, q="(.*")["total"] == 0           # regex characters are escaped
    p2 = _list(client, run_id, offset=5, limit=5)
    assert len(p2["items"]) == 2 and p2["total"] == 7


def test_detail_has_steps_checks_and_why(client, seeded):
    run_id, _ = seeded
    uid = next(c["uid"] for c in _list(client, run_id)["items"] if c["id"] == "TC_SETTINGS_001")
    d = client.get(f"/api/cases/{uid}").json()
    assert d["source"] == "assumed" and d["needs_review"] is True
    assert d["steps"][1]["text"] == "Enter 31 characters ('a' repeated 31 times) in the 'Name' field"
    assert [k["check"] for k in d["checks"]] == ["url_unchanged", "message_visible"]
    assert d["why_review"][0].startswith("The expected result is a guess")
    assert "SETTINGS warning" in d["why_review"]
    ready = next(c["uid"] for c in _list(client, run_id, tab="ready")["items"])
    assert client.get(f"/api/cases/{ready}").json()["why_review"] == []
    assert client.get("/api/cases/nope").status_code == 404


def test_review_approve_reject_and_edit(client, seeded):
    run_id, _ = seeded
    uid = _list(client, run_id, tab="needs_review")["items"][0]["uid"]
    original = client.get(f"/api/cases/{uid}").json()["expected_result"]

    d = client.patch(f"/api/cases/{uid}", json={"expected_result": "  Text is cut at 30 characters.  "}).json()
    assert d["expected_result"] == "Text is cut at 30 characters."
    assert d["original_expected_result"] == original and d["edited"] is True
    assert d["review_status"] == "pending"

    d = client.patch(f"/api/cases/{uid}", json={"review_status": "approved"}).json()
    assert d["review_status"] == "approved" and d["reviewed_at"] and d["edited"] is True
    counts = _list(client, run_id)["tab_counts"]
    assert counts["needs_review"] == 1 and counts["approved"] == 1

    d = client.patch(f"/api/cases/{uid}", json={"expected_result": original}).json()
    assert d["edited"] is False and d["expected_result"] == original   # editing back removes the correction

    d = client.patch(f"/api/cases/{uid}", json={"review_status": "rejected"}).json()
    assert _list(client, run_id)["tab_counts"]["rejected"] == 1

    assert client.patch(f"/api/cases/{uid}", json={}).status_code == 422
    assert client.patch(f"/api/cases/{uid}", json={"review_status": "done"}).status_code == 422
    assert client.patch("/api/cases/0123456789abcdef01234567", json={"review_status": "approved"}).status_code == 404


def test_bulk_approve(client, seeded):
    run_id, _ = seeded
    r = client.post(f"/api/runs/{run_id}/cases/bulk-approve", json={"all_ready": True})
    assert r.json() == {"updated": 5}
    assert _list(client, run_id)["tab_counts"] == {"all": 7, "plan": 7, "guessed": 2, "removed": 0, "needs_review": 2, "ready": 0, "approved": 5, "rejected": 0}

    uids = [c["uid"] for c in _list(client, run_id, tab="needs_review")["items"]]
    r = client.post(f"/api/runs/{run_id}/cases/bulk-approve", json={"uids": uids + ["junk"]})
    assert r.json() == {"updated": 2}
    assert client.post(f"/api/runs/{run_id}/cases/bulk-approve", json={}).status_code == 422


def test_cases_of_other_workspace_are_hidden(seeded, make_client, client):
    run_id, _ = seeded
    uid = _list(client, run_id)["items"][0]["uid"]
    other = make_client(workspace="acme")
    assert other.get(f"/api/runs/{run_id}/cases").status_code == 404
    assert other.get(f"/api/cases/{uid}").status_code == 404
    assert other.patch(f"/api/cases/{uid}", json={"review_status": "approved"}).status_code == 404


def test_test_plan_tick_and_untick(client, seeded):
    """TestSprite-style plan: every case is in the plan until it is unticked; nothing has to be approved."""
    run_id, _ = seeded
    run = client.get(f"/api/runs/{run_id}").json()
    assert (run["counters"]["in_plan"], run["counters"]["guessed"]) == (7, 2)
    guessed = [c["uid"] for c in _list(client, run_id, tab="guessed")["items"]]
    assert len(guessed) == 2

    r = client.post(f"/api/runs/{run_id}/cases/plan", json={"uids": guessed[:1] + ["junk"], "included": False})
    assert r.json() == {"updated": 1}
    counts = _list(client, run_id)["tab_counts"]
    assert (counts["plan"], counts["guessed"], counts["removed"]) == (6, 1, 1)
    assert [c["uid"] for c in _list(client, run_id, tab="removed")["items"]] == guessed[:1]

    assert client.post(f"/api/runs/{run_id}/cases/plan", json={"uids": guessed[:1], "included": False}).json() == {"updated": 0}
    assert client.post(f"/api/runs/{run_id}/cases/plan", json={"all": True, "included": True}).json() == {"updated": 1}
    assert _list(client, run_id)["tab_counts"]["plan"] == 7
    assert client.post(f"/api/runs/{run_id}/cases/plan", json={"all": True, "included": False}).json() == {"updated": 7}
    assert client.post(f"/api/runs/{run_id}/cases/plan", json={"included": True}).status_code == 422
    assert client.post(f"/api/runs/{run_id}/cases/plan", json={"uids": guessed}).status_code == 422
