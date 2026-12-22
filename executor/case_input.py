"""executor/case_input.py - a stored generated test case -> the simple ExecCase the executor works from.

Only the human parts of the case are used (title, preconditions, step sentences, expected result).
The guessed locators and checks of Phase 1 are ignored: the executor finds elements on the live page
and proves the expected result itself.
"""
from __future__ import annotations

import random
import re
from typing import Iterable, Optional
from urllib.parse import urlsplit

from executor.models import ExecCase
from generation.schema import GeneratedTestCase, repeat_parts

_LOGIN_PRE_RE = re.compile(r"\b(logged in|signed in|authenticated)\b", re.I)


def from_case_doc(doc: dict) -> ExecCase:
    c = GeneratedTestCase.model_validate(doc)
    expected = doc.get("approved_expected_result") or c.expected_result
    return ExecCase(
        uid=str(doc["_id"]),
        id=c.id,
        title=c.title,
        start_url=c.page_url or "",
        requires_login=c.requires_login,
        preconditions=[p for p in c.preconditions if not _LOGIN_PRE_RE.search(p)],  # login is handled by the runner
        how=[s.to_text() for s in c.steps],
        expected=expected,
        run_id=doc.get("run_id"),
    )


ACCOUNT_PLACEHOLDERS = ("{{USERNAME}}", "{{PASSWORD}}")


def account_placeholders(texts: Iterable[Optional[str]]) -> set[str]:
    """Which test account placeholders these step texts / values use."""
    joined = "\n".join(t for t in texts if t)
    return {p for p in ACCOUNT_PLACEHOLDERS if p in joined}


def missing_account(texts: Iterable[Optional[str]], username: Optional[str], password: Optional[str]) -> Optional[str]:
    """A test that types the test account can not run without one: the placeholder would become an empty
    field and the test would silently test something else (an empty username instead of a valid one).
    Returns the reason in plain words, or None when the test has what it needs."""
    used = account_placeholders(texts)
    if "{{USERNAME}}" in used and not username:
        return ("this test types the test account ({{USERNAME}}), but the run has no test account: "
                "the field would stay empty")
    if "{{PASSWORD}}" in used and not password:
        return ("this test types the password of the test account ({{PASSWORD}}), but no password was given "
                "for this run: the field would stay empty")
    return None


class Values:
    """Placeholder values for one execution. Secrets stay here; the AI only ever sees the placeholder."""

    def __init__(self, base_url: str, username: Optional[str] = None, password: Optional[str] = None) -> None:
        p = urlsplit(base_url)
        self.base_url = f"{p.scheme}://{p.netloc}"
        self.username = username or ""
        self.password = password or ""

    def resolve(self, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        rp = repeat_parts(value)
        if rp:
            return rp[0] * rp[1]
        while "{{UNIQUE}}" in value:          # new digits on every use: saved records never collide
            value = value.replace("{{UNIQUE}}", f"{random.randint(0, 999999):06d}", 1)
        return (value.replace("{{BASE_URL}}", self.base_url)
                .replace("{{USERNAME}}", self.username)
                .replace("{{PASSWORD}}", self.password))

    def mask(self, value: Optional[str]) -> Optional[str]:
        """Turn real secrets back into placeholders before anything is stored or sent to the AI."""
        if value is None:
            return None
        if self.password and self.password in value:
            value = value.replace(self.password, "{{PASSWORD}}")
        return value

    def secrets(self) -> list[str]:
        return [s for s in (self.password,) if s]
