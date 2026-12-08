"""api/services/export.py - CSV of a run, same columns as storage/exporter.py plus "Original Expected Result".

"Expected Result" holds the reviewer's corrected text when there is one; "Original Expected Result"
always holds what the agent generated. Row content reuses Phase 1's helpers (steps_text, check_text).
"""
from __future__ import annotations

import csv
import io
from typing import Iterable

from generation.schema import GeneratedTestCase
from storage.exporter import CSV_COLUMNS, check_text

API_CSV_COLUMNS = [*CSV_COLUMNS, "Original Expected Result"]


def cases_csv(docs: Iterable[dict]) -> str:
    buf = io.StringIO()
    buf.write("﻿")  # utf-8-sig BOM so Excel opens it correctly, like Phase 1
    w = csv.writer(buf)
    w.writerow(API_CSV_COLUMNS)
    for d in docs:
        c = GeneratedTestCase.model_validate(d)
        expected = d.get("approved_expected_result") or c.expected_result
        w.writerow([
            c.id, c.title, c.type, c.priority, "\n".join(c.preconditions), c.steps_text(),
            expected, "\n".join(check_text(k) for k in c.checks), c.source, c.confidence,
            "Yes" if c.needs_review else "No", c.page_url or "", c.expected_result,
        ])
    return buf.getvalue()
