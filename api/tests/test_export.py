import csv
import io

from api.services.export import API_CSV_COLUMNS, cases_csv
from api.tests.fake_crawler import fake_crawl


def _rows(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))


def test_csv_is_four_columns_one_row_per_case(client, store, new_run):
    run = new_run()
    fake_crawl(store, run["id"])
    cases = client.get(f"/api/runs/{run['id']}/cases").json()["items"]
    edited = next(c for c in cases if c["id"] == "TC_SIGN_IN_001")
    client.patch(f"/api/cases/{edited['uid']}", json={"expected_result": "Corrected by reviewer"})

    r = client.get(f"/api/runs/{run['id']}/export.csv")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert f"test_cases_{run['id']}.csv" in r.headers["content-disposition"]
    assert r.content.startswith(b"\xef\xbb\xbf")                     # BOM for Excel
    rows = _rows(r.content.decode("utf-8"))
    assert rows[0] == ["Test Case ID", "Test Scenario", "Test Steps", "Expected Result"]
    assert len(rows) == len(cases) + 1 and all(len(row) == 4 for row in rows)
    by_id = {row[0]: row for row in rows[1:]}
    assert by_id["TC_SIGN_IN_001"][3] == "Corrected by reviewer"
    body = r.content.decode("utf-8")
    assert "{{" not in body                                          # no placeholders for a person to decode
    for row in rows[1:]:
        assert row[2].startswith("1. ")                              # numbered steps


def test_steps_are_written_for_a_person_and_never_hold_the_password():
    doc = {"id": "TC_LOGIN_001", "title": "Login with valid credentials", "type": "positive",
           "steps": [{"n": 1, "action": "navigate", "value": "{{BASE_URL}}/auth/login"},
                     {"n": 2, "action": "fill", "target_label": "the 'Email' field", "value": "{{USERNAME}}"},
                     {"n": 3, "action": "fill", "target_label": "the 'Password' field", "value": "{{PASSWORD}}"},
                     {"n": 4, "action": "click", "target_label": "the 'Login' button"}],
           "expected_result": "The user is logged in."}
    rows = _rows(cases_csv([doc], start_url="https://shop.test/home", username="qa@shop.test"))
    assert rows[0] == API_CSV_COLUMNS
    assert rows[1][2] == ("1. Open https://shop.test/auth/login\n"
                          "2. Enter 'qa@shop.test' in the 'Email' field\n"
                          "3. Enter the test account's password in the 'Password' field\n"
                          "4. Click the 'Login' button")


def test_logged_in_cases_start_by_logging_in():
    doc = {"id": "TC_CART_001", "title": "Add to cart", "type": "positive", "requires_login": True,
           "preconditions": ["User is logged in", "Changes data on the site: run it on a test environment"],
           "steps": [{"n": 1, "action": "click", "target_label": "the 'Add to cart' button"}],
           "expected_result": "The cart shows 1."}
    rows = _rows(cases_csv([doc], start_url="https://shop.test/", username="standard_user"))
    assert rows[1][2] == "1. Log in as standard_user\n2. Click the 'Add to cart' button"
    doc["steps"][0]["target_label"] = "the 'Add to cart' button (#2 of 6)"
    rows = _rows(cases_csv([doc], start_url="https://shop.test/", username="standard_user"))
    assert rows[1][2].endswith("2. Click the second 'Add to cart' button")


def test_csv_404(client):
    assert client.get("/api/runs/0123456789abcdef01234567/export.csv").status_code == 404
