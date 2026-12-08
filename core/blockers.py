"""core/blockers.py - detect pages where a HUMAN has to act: bot checks, captchas, OTP/2FA.

detect_blocker(page) returns a Blocker or None. Kinds (checked in this order):
  cloudflare : full-page bot-protection interstitial ("Just a moment...")
  captcha    : an embedded reCAPTCHA / hCaptcha / Turnstile widget that is NOT solved yet
               (a filled response token counts as solved; invisible reCAPTCHA is ignored)
  otp        : a code-entry step (one-time-code input, OTP/2FA-labelled input, or 4+ single-digit boxes)

These are heuristics. A real site may need tuning, and false negatives are possible
(then the agent just proceeds and fails visibly); false positives only cost a human pause.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from playwright.sync_api import Page

_MESSAGES = {
    "cloudflare": "A bot-protection check page is showing. Please complete it in the browser window.",
    "captcha": "A captcha must be solved. Please solve it in the browser window.",
    "otp": "A one-time code / 2FA step is required. Enter the code in the browser window and submit it.",
}


@dataclass(frozen=True)
class Blocker:
    kind: str       # "cloudflare" | "captcha" | "otp"
    detail: str
    url: str

    @property
    def message(self) -> str:
        return _MESSAGES.get(self.kind, "Human action required in the browser window.")


_DETECT_JS = r"""
() => {
  const vis = (el) => {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const title = (document.title || '').toLowerCase();
  const text = (document.body ? document.body.innerText : '').slice(0, 3000).toLowerCase();
  const frames = Array.from(document.querySelectorAll('iframe')).filter(vis).map(f => (f.src || '').toLowerCase());

  // 1. full-page bot-protection interstitial
  const fewControls = document.querySelectorAll('input,button,a').length < 8;
  if (title.includes('just a moment') || title.includes('attention required') ||
      document.querySelector('#challenge-form, #cf-challenge-running, #challenge-stage, #cf-please-wait') ||
      (fewControls && /(checking (if the site connection is secure|your browser before accessing))|verify(ing)? you are human|review the security of your connection/.test(text))) {
    return { kind: 'cloudflare', detail: 'bot-protection check page' };
  }

  // 2. embedded captcha that still needs a human
  const widgets = [
    { name: 'reCAPTCHA', frame: 'recaptcha/api2/anchor', answer: 'textarea[name="g-recaptcha-response"], #g-recaptcha-response' },
    { name: 'hCaptcha', frame: 'hcaptcha.com', answer: 'textarea[name="h-captcha-response"], iframe[data-hcaptcha-response]' },
    { name: 'Turnstile', frame: 'challenges.cloudflare.com', answer: 'input[name="cf-turnstile-response"]' },
  ];
  for (const w of widgets) {
    const f = frames.find(s => s.includes(w.frame) && !s.includes('size=invisible'));
    if (!f) continue;
    const ans = document.querySelector(w.answer);
    if (ans && (ans.value || ans.getAttribute('data-hcaptcha-response'))) continue;  // already solved
    return { kind: 'captcha', detail: w.name + ' widget not solved' };
  }

  // 3. OTP / 2FA code entry
  const inputs = Array.from(document.querySelectorAll('input'))
    .filter(i => !['hidden', 'checkbox', 'radio', 'submit', 'button'].includes(i.type) && vis(i));
  const OTP = /(?<![a-z])(otp|one[- ]?time|verification code|security code|2fa|two[- ]factor|mfa|authenticator|passcode|sms code|auth(entication)? code)(?![a-z])/i;
  const otpInput = inputs.find(i => {
    if ((i.getAttribute('autocomplete') || '').toLowerCase() === 'one-time-code') return true;
    const lbl = i.labels && i.labels.length ? Array.from(i.labels).map(l => l.textContent).join(' ') : '';
    return OTP.test([i.name, i.id, i.placeholder, i.getAttribute('aria-label'), lbl].join(' '));
  });
  if (otpInput) return { kind: 'otp', detail: 'code input field' };
  const digitBoxes = inputs.filter(i => i.maxLength === 1 && ['text', 'tel', 'number', ''].includes(i.type));
  if (digitBoxes.length >= 4) return { kind: 'otp', detail: digitBoxes.length + ' single-digit boxes' };
  // a code step that only says so in its text ("Enter the 6-digit code we sent to your phone") and has a short
  // code field, on a page that is not a normal form (few fields, no password)
  const CODE_TEXT = /(enter|type|input) (the |your )?(\d[- ]digit )?(verification |security |confirmation )?code|code (we |that we |was |has been )?(just )?(sent|texted|emailed)|(sent|texted|emailed) (you )?(a|an|the) (\d[- ]digit )?(verification |security |login )?code|check your (phone|email|inbox|messages) for (a|the|your) code|verify (your )?(phone|mobile|number|email|identity)/;
  const codeish = inputs.filter(i => ['text', 'tel', 'number', ''].includes(i.type) &&
    ((i.maxLength > 0 && i.maxLength <= 10) || /numeric|decimal/.test(i.inputMode || '') || i.type === 'tel' || i.type === 'number' ||
     /code|pin|token/i.test([i.name, i.id, i.placeholder].join(' '))));
  const hasPassword = inputs.some(i => i.type === 'password');
  if (CODE_TEXT.test(text) && codeish.length >= 1 && inputs.length <= 4 && !hasPassword) {
    return { kind: 'otp', detail: 'the page asks for a code it sent' };
  }
  return null;
}
"""


def detect_blocker(page: Page) -> Optional[Blocker]:
    """May raise if the page is navigating; callers (the gate) simply retry."""
    res = page.evaluate(_DETECT_JS)
    if not res:
        return None
    return Blocker(kind=res["kind"], detail=res["detail"], url=page.url)