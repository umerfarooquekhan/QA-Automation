"""core/llm_client.py - thin DeepSeek wrapper (OpenAI-compatible API).

- chat():      plain text completion
- chat_json(): JSON-mode completion, parsed to Python (one repair retry)
- usage:       running token counts for the whole run
Network retries/backoff are handled by the OpenAI SDK (max_retries).
"""
from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass
from typing import Any, Optional

from openai import OpenAI

from config import DATA_DIR, LLMSettings, load_llm_settings


class LLMError(RuntimeError):
    """Raised when the LLM call fails or returns unusable output. `.short` is a one-line reason for progress output."""

    def __init__(self, message: str, short: str = "") -> None:
        super().__init__(message)
        self.short = short or message[:70]


@dataclass
class Usage:
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    json_retries: int = 0
    salvaged: int = 0

    def add(self, resp_usage: Any) -> None:
        self.calls += 1
        if resp_usage is not None:
            self.prompt_tokens += getattr(resp_usage, "prompt_tokens", 0) or 0
            self.completion_tokens += getattr(resp_usage, "completion_tokens", 0) or 0


_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def parse_json_text(text: str) -> Any:
    """Parse JSON, tolerating ```json fences around it."""
    cleaned = _FENCE_RE.sub("", text.strip()).strip()
    return json.loads(cleaned)


def salvage_list(text: str, key: str) -> Optional[dict]:
    """A reply that was cut off (token limit) or is broken near its end: keep every COMPLETE object of
    the array stored under `key`. Returns {key: [...], "_salvaged": True, ...} or None if nothing usable."""
    text = _FENCE_RE.sub("", text.strip()).strip()
    m = re.search(r'"%s"\s*:\s*\[' % re.escape(key), text)
    if not m:
        return None
    decoder, i, items = json.JSONDecoder(), m.end(), []
    while True:
        while i < len(text) and text[i] in " \t\r\n,":
            i += 1
        if i >= len(text) or text[i] != "{":
            break
        try:
            obj, i = decoder.raw_decode(text, i)
        except ValueError:
            break  # the object that was being written when the reply was cut off
        items.append(obj)
    if not items:
        return None
    out: dict = {key: items, "_salvaged": True}
    head = text[: m.start()]
    for k in ("page_name", "page_summary"):
        mm = re.search(r'"%s"\s*:\s*"((?:[^"\\]|\\.)*)"' % k, head)
        if mm:
            out[k] = mm.group(1)
    return out


_RETRY_NUDGE = (
    "Your previous reply was cut off or was not valid JSON. Reply again with ONE complete JSON object. "
    "Keep it compact: at most 10 test cases, short strings only (for a long input value write "
    "{{REPEAT:a:31}} meaning 'a' repeated 31 times - never type long strings out)."
)


def _log_bad_reply(text: str, finish_reason: Optional[str], model: str, err: Exception) -> str:
    """Keep the raw reply of a failed call so the problem can be inspected later. Returns the file path ('' on failure)."""
    try:
        d = DATA_DIR / "logs" / "llm_failures"
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{time.strftime('%Y%m%d_%H%M%S')}_{int(time.time() * 1000) % 1000:03d}.txt"
        f.write_text(
            f"model={model}\nfinish_reason={finish_reason}\nerror={err}\nlength={len(text)} chars\n\n"
            f"----- HEAD -----\n{text[:3000]}\n\n----- TAIL -----\n{text[-3000:]}\n", encoding="utf-8")
        return str(f)
    except Exception:
        return ""


class LLMClient:
    def __init__(self, settings: Optional[LLMSettings] = None) -> None:
        self.settings = settings or load_llm_settings()
        if not self.settings.api_key:
            raise LLMError("DEEPSEEK_API_KEY is empty. Set it in .env")
        self._client = OpenAI(
            api_key=self.settings.api_key,
            base_url=self.settings.base_url,
            timeout=self.settings.timeout_s,
            max_retries=self.settings.max_retries,
        )
        self.usage = Usage()
        self.last_finish_reason: Optional[str] = None

    def chat(
        self,
        messages: list[dict],
        *,
        model: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: Optional[int] = None,
        json_mode: bool = False,
        thinking: Optional[bool] = None,
    ) -> str:
        kwargs: dict[str, Any] = {
            "model": model or self.settings.main_model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens:
            kwargs["max_tokens"] = max_tokens
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        # DeepSeek V4 thinks by default; make the mode explicit on every call.
        use_thinking = self.settings.thinking if thinking is None else thinking
        kwargs["extra_body"] = {"thinking": {"type": "enabled" if use_thinking else "disabled"}}
        try:
            resp = self._client.chat.completions.create(**kwargs)
        except Exception as exc:  # SDK already retried transient errors
            raise LLMError(f"LLM request failed: {exc}") from exc
        self.usage.add(resp.usage)
        self.last_finish_reason = resp.choices[0].finish_reason
        return (resp.choices[0].message.content or "").strip()

    def vision_json(
        self,
        system: str,
        user_text: str,
        images: list[bytes],
        *,
        model: Optional[str] = None,
        max_tokens: int = 1500,
        mime: str = "image/jpeg",
    ) -> Any:
        """One call with screenshots (only the vision model accepts images). Returns parsed JSON."""
        content: list[dict] = [{"type": "text", "text": user_text}]
        for img in images:
            content.append({"type": "image_url",
                            "image_url": {"url": f"data:{mime};base64,{base64.b64encode(img).decode()}"}})
        kwargs: dict[str, Any] = {
            "model": model or self.settings.vision_model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
            "temperature": 0.0, "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
            "extra_body": {"thinking": {"type": "disabled"}},
        }
        try:
            resp = self._client.chat.completions.create(**kwargs)
        except Exception as exc:
            raise LLMError(f"vision request failed: {exc}", short="vision call failed") from exc
        self.usage.add(resp.usage)
        self.last_finish_reason = resp.choices[0].finish_reason
        text = (resp.choices[0].message.content or "").strip()
        try:
            return parse_json_text(text)
        except (json.JSONDecodeError, ValueError) as exc:
            raise LLMError(f"vision reply was not valid JSON: {exc}", short="vision reply not JSON") from exc

    def chat_json(
        self,
        messages: list[dict],
        *,
        model: Optional[str] = None,
        temperature: float = 0.0,
        max_tokens: Optional[int] = None,
        thinking: Optional[bool] = None,
        salvage_key: Optional[str] = None,
    ) -> Any:
        # DeepSeek JSON mode requires the word "json" in the prompt.
        if not any("json" in str(m.get("content", "")).lower() for m in messages):
            messages = [{"role": "system", "content": "Respond with valid JSON only."}, *messages]

        last_err: Optional[Exception] = None
        last_text, last_finish = "", None
        for attempt in range(2):
            if attempt == 1:
                # a retry that repeats the identical request (temperature 0) just fails the same way:
                # change the sampling and ask for a compact answer
                temperature = max(temperature, 0.4)
                messages = [*messages, {"role": "user", "content": _RETRY_NUDGE}]
            text = self.chat(
                messages,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                json_mode=True,
                thinking=thinking,
            )
            last_text, last_finish = text, self.last_finish_reason
            try:
                return parse_json_text(text)
            except (json.JSONDecodeError, ValueError) as exc:
                last_err = exc
                saved = salvage_list(text, salvage_key) if salvage_key else None
                if saved:
                    self.usage.salvaged += 1
                    return saved
                if attempt == 0:
                    self.usage.json_retries += 1
        path = _log_bad_reply(last_text, last_finish, model or self.settings.main_model, last_err or ValueError("?"))
        raise LLMError(
            f"LLM did not return valid JSON (finish_reason={last_finish}, {len(last_text)} chars): {last_err}"
            + (f" - raw reply saved to {path}" if path else ""),
            short=f"invalid JSON from AI (finish_reason={last_finish})",
        )