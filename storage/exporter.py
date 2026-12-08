"""storage/exporter.py - write generated test cases to CSV (for people/Excel) and JSON (for Phase 2)."""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Iterable

from generation.schema import GeneratedTestCase

CSV_COLUMNS = [
    "Test Case ID", "Title", "Type", "Priority", "Preconditions", "Steps",
    "Expected Result", "Checks", "Source", "Confidence", "Needs Review", "Page URL",
]


def check_text(k) -> str:
    """One machine check as a short human-readable line (what Phase 2 will verify)."""
    what = k.target_label or ""
    if k.check == "attribute_equals":
        return f"attribute_equals: {what} {k.attribute}={k.value}"
    if k.value:
        return f"{k.check}: {k.value}" if not what else f"{k.check}: {what} {k.value}"
    return f"{k.check}: {what}".rstrip(": ").rstrip()


def write_csv(cases: Iterable[GeneratedTestCase], path: str | Path) -> str:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig so Excel opens it correctly
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(CSV_COLUMNS)
        for c in cases:
            w.writerow([
                c.id, c.title, c.type, c.priority, "\n".join(c.preconditions), c.steps_text(),
                c.expected_result, "\n".join(check_text(k) for k in c.checks), c.source, c.confidence, "Yes" if c.needs_review else "No", c.page_url or "",
            ])
    return str(path)


def write_json(cases: Iterable[GeneratedTestCase], path: str | Path) -> str:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps([c.model_dump() for c in cases], indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return str(path)