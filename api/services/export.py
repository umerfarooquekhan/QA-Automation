"""api/services/export.py - the test cases of a run as a CSV for people: one row per test case, four columns.

Test Case ID | Test Scenario | Test Steps | Expected Result

Everything the agent needs for itself (checks, source, confidence, the page key) stays in the database: the
file is what a QA lead reads. Steps are written for a person: the site's real address instead of {{BASE_URL}},
the test account's username, never the password, and "log in" / preconditions as the first steps. Expected
Result holds the reviewer's corrected text when there is one.
"""
from __future__ import annotations

import csv
import io
import re
from typing import Iterable, Optional
from urllib.parse import urlsplit

from generation.schema import GeneratedTestCase
from generation.test_case_generator import CHANGES_DATA_NOTE

API_CSV_COLUMNS = ["Test Case ID", "Test Scenario", "Test Steps", "Expected Result"]

_NTH_RE = re.compile(r"\bthe (.+?) \(#(\d+) of \d+\)")
_ORDINALS = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"]


def _nth(m: re.Match) -> str:
    k = int(m.group(2))
    return f"the {_ORDINALS[k - 1] if 0 < k <= len(_ORDINALS) else f'number {k}'} {m.group(1)}"


_LOGIN_RE = re.compile(r"\b(logged in|signed in|log in|sign in|authenticated)\b", re.I)


def _origin(url: Optional[str]) -> str:
    parts = urlsplit(url or "")
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""


def human_step(text: str, *, origin: str, username: Optional[str]) -> str:
    """One generated step as a person would write it."""
    t = text.replace("{{BASE_URL}}", origin or "the site")
    t = re.sub(r"^Navigate to\b", "Open", t)
    t = t.replace("'{{USERNAME}}'", f"'{username}'" if username else "the test account's username")
    t = t.replace("{{USERNAME}}", username or "the test account's username")
    t = t.replace("'{{PASSWORD}}'", "the test account's password")
    t = t.replace("{{PASSWORD}}", "the test account's password")   # the password itself is never written out
    t = t.replace("{{UNIQUE}}", "1")
    return _NTH_RE.sub(_nth, t)                  # "the 'View' button (#2 of 4)" -> "the second 'View' button"


def _steps(c: GeneratedTestCase, *, origin: str, username: Optional[str]) -> str:
    first: list[str] = []
    if c.requires_login or any(_LOGIN_RE.search(p) for p in c.preconditions):
        first.append(f"Log in as {username}" if username else "Log in with the test account")
    first += [f"Make sure: {p.rstrip('.')}" for p in c.preconditions
              if p != CHANGES_DATA_NOTE and not _LOGIN_RE.search(p)]
    steps = first + [human_step(s.to_text(), origin=origin, username=username) for s in c.steps]
    return "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))


def cases_csv(docs: Iterable[dict], *, start_url: Optional[str] = None, username: Optional[str] = None) -> str:
    origin = _origin(start_url)
    buf = io.StringIO()
    buf.write("\ufeff")  # utf-8-sig BOM so Excel opens it correctly
    w = csv.writer(buf)
    w.writerow(API_CSV_COLUMNS)
    for d in docs:
        c = GeneratedTestCase.model_validate(d)
        w.writerow([c.id, c.title, _steps(c, origin=origin or _origin(c.page_url), username=username),
                    d.get("approved_expected_result") or c.expected_result])
    return buf.getvalue()
