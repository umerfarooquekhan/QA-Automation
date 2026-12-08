import csv
import io

from api.tests.fake_crawler import fake_crawl
from generation.schema import GeneratedTestCase
from storage.exporter import CSV_COLUMNS, write_csv


def _rows(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text.lstrip("﻿"))))


def test_csv_matches_phase1_plus_original_column(client, store, new_run, tmp_path):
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
    assert rows[0] == CSV_COLUMNS + ["Original Expected Result"]

    # Phase 1's own exporter on the same cases: identical first 12 columns, except the edited Expected Result
    write_csv([GeneratedTestCase.model_validate(d) for d in store.list_test_cases(run["id"])], tmp_path / "p1.csv")
    phase1 = _rows((tmp_path / "p1.csv").read_text("utf-8-sig"))
    assert len(rows) == len(phase1) == 8
    exp_i = CSV_COLUMNS.index("Expected Result")
    for ours, theirs in zip(rows[1:], phase1[1:]):
        assert ours[-1] == theirs[exp_i]                               # original always kept
        if ours[0] == "TC_SIGN_IN_001":
            assert ours[exp_i] == "Corrected by reviewer"
            assert ours[:exp_i] + ours[exp_i + 1:-1] == theirs[:exp_i] + theirs[exp_i + 1:]
        else:
            assert ours[:-1] == theirs


def test_csv_404(client):
    assert client.get("/api/runs/0123456789abcdef01234567/export.csv").status_code == 404
