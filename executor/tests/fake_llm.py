"""A fake AI for executor tests (no internet, no DeepSeek).

Agent role: a small rule-based "AI" that follows step sentences like
  "Enter 'x' in the 'Username' field" / "Click the 'Login' button"
by finding the element in the CURRENT PAGE text. If the exact button is gone it picks the form's submit
button (this is what lets the heal test work).
Judge role: the test supplies the reply (so each test controls exactly what the "AI" claims).
Every prompt is kept, so tests can prove that secrets never reach the AI.
"""
from __future__ import annotations

import json
import re
from types import SimpleNamespace
from typing import Callable, Optional

_EL = re.compile(r"^\[(e\d+)\] (\S+) '(.*?)'(.*)$")
_FILL = re.compile(r"Enter '(.*)' in the '(.+?)' field", re.I)
_CLICK = re.compile(r"Click the '(.+?)'", re.I)


def section(prompt: str, start: str, end: Optional[str] = None) -> str:
    s = prompt.split(start, 1)[1]
    return s.split(end, 1)[0] if end and end in s else s


def evidence(prompt: str) -> dict:
    return json.loads(section(prompt, "EVIDENCE (state right before the last action -> final state):\n", "\nFINAL PAGE:"))


def page_elements(prompt: str, header: str) -> list[tuple[str, str, str, str]]:
    out = []
    for line in section(prompt, header).splitlines():
        m = _EL.match(line.strip())
        if m:
            out.append(m.groups())
    return out


class FakeLLM:
    def __init__(self, judge: Optional[Callable[[str], dict]] = None) -> None:
        self.judge_fn = judge or (lambda p: {"verdict": "unclear", "checks": []})
        self.usage = SimpleNamespace(calls=0)
        self.prompts: list[str] = []

    def chat_json(self, messages, **kw):
        self.usage.calls += 1
        prompt = messages[-1]["content"]
        self.prompts.append("\n".join(m["content"] for m in messages))
        if prompt.startswith("TEST CASE\n"):
            return self._agent(prompt)
        return self.judge_fn(prompt)

    def _agent(self, prompt: str) -> dict:
        """Plans every remaining step it can do on this page; stops after a click (it may open another page)."""
        steps = [re.sub(r"^\d+\. ", "", s) for s in section(prompt, "Steps:\n", "\nExpected result:").splitlines() if s.strip()]
        steps = [s for s in steps if not s.lower().startswith("navigate to")]
        done = len([ln for ln in section(prompt, "ACTIONS DONE SO FAR:\n", "\nCURRENT PAGE:").splitlines()
                    if re.match(r"^\d+\. ", ln)])
        els = page_elements(prompt, "CURRENT PAGE:\n")
        actions = []
        for step in steps[done:]:
            m = _FILL.search(step)
            if m:
                value, label = m.groups()
                el = next((e for e in els if e[2] == label or f"placeholder={label}" in e[3]), None)
                actions.append({"action": "fill", "element": el[0] if el else "e999", "value": value})
                continue
            m = _CLICK.search(step)
            if m:
                label = m.group(1)
                el = next((e for e in els if e[2] == label), None)
                if el is None:   # renamed button: take the form's submit-like button
                    el = next((e for e in els if e[1] == "button" and "form=" in e[3]), None)
                actions.append({"action": "click", "element": el[0] if el else "e999"})
                break
            return {"actions": [], "fail": f"do not understand step {step!r}"}
        covered = done + len(actions)
        return {"actions": actions, "finished": covered >= len(steps)}
