"""api/services/report_pdf.py - the run report as a printable A4 PDF.

render_html(report)  one self-contained HTML page (screenshots inlined), styled for print
render_pdf(report)   that page printed to PDF by Chromium (Playwright), with page numbers

Page 1 is the summary (outcome, where to fix, how a pass is decided). Then results by page, then every test
that did not pass with its expected result, what happened, the fix, before/after screenshots, checks and
steps. Passed tests close the report as a compact list with their proof.
"""
from __future__ import annotations

import base64
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Any, Optional

MAX_IMAGE_BYTES = 600_000
OUT = {
    "passed": ("Passed", "#16794a", "✓"),
    "failed": ("Failed", "#c2410c", "✕"),
    "not_confirmed": ("Not confirmed", "#b7791f", "?"),
    "not_run": ("Could not run", "#77756e", "–"),
}
CAUSE = {
    "app": ("Fix in the app", "The app did something different from the expected result."),
    "test": ("Fix the test", "The test asked for data or a result the app does not have."),
    "setup": ("Fix the setup", "A sign-in, a password step or a person's step stopped the test."),
    "unclear": ("A person should look", "The evidence does not show it clearly either way."),
}


def _e(v: Any) -> str:
    return escape(str(v if v is not None else ""))


def _img(path: Optional[str], alt: str) -> str:
    if not path:
        return ""
    p = Path(path)
    try:
        if not p.is_file() or p.stat().st_size > MAX_IMAGE_BYTES:
            return ""
        data = base64.b64encode(p.read_bytes()).decode()
    except OSError:
        return ""
    mime = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
    return f'<img src="data:{mime};base64,{data}" alt="{_e(alt)}">'


def _when(v: Any) -> str:
    return v.strftime("%d %b %Y, %H:%M UTC") if isinstance(v, datetime) else "-"


def _dur(s: Optional[float]) -> str:
    if s is None:
        return "-"
    s = int(s)
    return f"{s // 60} min {s % 60:02d} s" if s >= 60 else f"{s} s"


CSS = """
@page { size: A4; margin: 16mm 14mm 18mm; }
* { box-sizing: border-box; }
body { margin: 0; font: 10.5pt/1.5 Inter, "Segoe UI", system-ui, sans-serif; color: #111110; }
h1, h2, h3 { font-family: "Space Grotesk", Inter, "Segoe UI", sans-serif; letter-spacing: -0.01em; margin: 0; }
.band { background: #0b0b0a; color: #fff; border-radius: 14px; padding: 18px 22px; display: flex; justify-content: space-between; align-items: center; }
.brand { display: flex; align-items: center; gap: 10px; font-weight: 700; font-size: 14pt; }
.band small { color: #c9c7c0; font-size: 9.5pt; }
.hero { margin: 22px 0 10px; display: flex; justify-content: space-between; align-items: flex-end; gap: 20px; }
.hero h1 { font-size: 30pt; line-height: 1.05; }
.hero p { margin: 6px 0 0; color: #3d3c38; font-size: 11pt; max-width: 120mm; }
.rate { font: 700 34pt "Space Grotesk", Inter, sans-serif; line-height: 1; text-align: right; }
.rate span { display: block; font: 500 9pt Inter, sans-serif; color: #5d5b55; }
.bar { display: flex; height: 12px; border-radius: 99px; overflow: hidden; gap: 2px; margin: 14px 0; background: #efeeea; }
.grid4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }
.grid3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
.grid2 { display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px; }
.box { border: 1px solid #e4e3de; border-radius: 10px; padding: 10px 12px; }
.mark { display: inline-flex; width: 18px; height: 18px; border-radius: 5px; color: #fff; font-weight: 700; font-size: 9pt; align-items: center; justify-content: center; margin-right: 6px; }
.num { font: 700 17pt "Space Grotesk", Inter, sans-serif; }
.label { font-weight: 600; }
.muted { color: #5d5b55; }
.small { font-size: 9pt; }
.meta { margin-top: 12px; border-top: 1px solid #e4e3de; padding-top: 10px; display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px 14px; font-size: 9pt; }
.sec { margin-top: 22px; }
.sec > h2 { font-size: 15pt; margin-bottom: 8px; }
.how { background: #0b0b0a; color: #fff; border-radius: 12px; padding: 14px 16px; }
.how b { color: #3ddc84; }
.how .muted { color: #d6d4cd; }
table { width: 100%; border-collapse: collapse; font-size: 9.5pt; }
th { text-align: left; font-size: 8pt; text-transform: uppercase; letter-spacing: .05em; color: #5d5b55; padding: 6px 6px; border-bottom: 1px solid #e4e3de; }
td { padding: 6px 6px; border-bottom: 1px solid #f0efea; vertical-align: top; }
.mini { display: flex; height: 7px; border-radius: 99px; overflow: hidden; gap: 1px; background: #efeeea; width: 100%; margin-top: 4px; }
.test { break-inside: avoid; border: 1px solid #e4e3de; border-radius: 12px; padding: 14px 16px; margin-bottom: 12px; }
.test h3 { font-size: 12pt; margin: 4px 0 8px; }
.chip { display: inline-block; padding: 2px 8px; border-radius: 99px; color: #fff; font-weight: 700; font-size: 8.5pt; }
.id { font-family: ui-monospace, Consolas, monospace; font-size: 8.5pt; color: #5d5b55; }
.ew { display: grid; grid-template-columns: 1fr 1fr; border: 1px solid #ecebe6; border-radius: 9px; overflow: hidden; }
.ew div { padding: 8px 10px; }
.ew .k { font-size: 7.5pt; font-weight: 700; text-transform: uppercase; letter-spacing: .06em; color: #5d5b55; }
.fix { margin-top: 8px; background: #f7f7f4; border-radius: 9px; padding: 8px 10px; }
.shots { margin-top: 8px; }
.shots figure { margin: 0; }
.shots img { width: 100%; height: 58mm; object-fit: cover; object-position: top left; border: 1px solid #e4e3de; border-radius: 6px; display: block; }
h2 { break-after: avoid; }
.shots figcaption { font-size: 8pt; color: #5d5b55; margin-top: 2px; }
ul.l { margin: 6px 0 0; padding: 0; list-style: none; font-size: 9pt; }
ul.l li { padding: 2px 0; }
.ok { color: #16794a; font-weight: 700; }
.bad { color: #b03a09; font-weight: 700; }
.pagebreak { break-before: page; }
"""

LOGO = ('<svg width="22" height="22" viewBox="0 0 40 40" aria-hidden="true"><rect width="40" height="40" rx="11" fill="#1f1f1d"/>'
        '<path d="M17 7.5 C17.9 13.6 19.4 15.1 25.5 16 C19.4 16.9 17.9 18.4 17 24.5 C16.1 18.4 14.6 16.9 8.5 16 C14.6 15.1 16.1 13.6 17 7.5 Z" fill="#fff"/>'
        '<circle cx="28.5" cy="28.5" r="6.5" fill="#3ddc84"/>'
        '<path d="M25.6 28.6 L27.7 30.7 L31.5 26.6" fill="none" stroke="#0b0b0a" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>')


def _bar(counts: dict, cls: str = "bar") -> str:
    parts = "".join(f'<div style="flex:{counts.get(k, 0)};background:{OUT[k][1]}"></div>'
                    for k in ("passed", "failed", "not_confirmed", "not_run") if counts.get(k))
    return f'<div class="{cls}">{parts}</div>'


def _summary(r: dict) -> str:
    c, total = r["counts"], r["total"]
    not_passed = total - c["passed"]
    pct = lambda n: f"{round(100 * n / total)}%" if total else "0%"   # noqa: E731
    sentence = (f'{c["failed"]} found something wrong, {c["not_confirmed"]} need a person to look and '
                f'{c["not_run"]} could not run.') if not_passed else "Every test passed."
    legend = "".join(
        f'<div class="box"><span class="mark" style="background:{OUT[k][1]}">{OUT[k][2]}</span>'
        f'<span class="num">{c[k]}</span> <span class="muted small">{pct(c[k])}</span><div class="label">{OUT[k][0]}</div></div>'
        for k in ("passed", "failed", "not_confirmed", "not_run"))
    causes = "".join(
        f'<div class="box"><div class="small" style="font-weight:700;text-transform:uppercase;letter-spacing:.05em">{CAUSE[k][0]}</div>'
        f'<div class="num">{r["causes"][k]}</div><div class="muted small">{CAUSE[k][1]}</div></div>'
        for k in ("app", "test", "setup") ) + (
        f'<div class="muted small" style="grid-column:1/-1">{r["causes"]["unclear"]} more need a person to look at the evidence.</div>'
        if r["causes"]["unclear"] else "")
    return f"""
<div class="band"><div class="brand">{LOGO}<span>Proofrun</span></div><small>Test run report · {_e(r["host"])}</small></div>
<div class="hero">
  <div><h1>{c["passed"]} of {total} tests passed</h1><p>{_e(sentence)} Every pass is backed by a check that changed because of the test's action.</p></div>
  <div class="rate">{r["pass_rate"]}%<span>pass rate</span></div>
</div>
{_bar(c)}
<div class="grid4">{legend}</div>
<div class="meta">
  <div><b>Site</b><br>{_e(r["start_url"] or r["host"])}</div>
  <div><b>Run on</b><br>{_when(r["started_at"] or r["created_at"])}</div>
  <div><b>Took</b><br>{_dur(r["duration_s"])}</div>
  <div><b>Browser</b><br>{_e(r["browser"])}</div>
  <div><b>Tests</b><br>{total} run{f" of {r['planned']} planned" if r["planned"] and r["planned"] != total else ""}</div>
  <div><b>Execution</b><br>{_e(r["execution_id"])}</div>
</div>
{f'<div class="sec"><h2>Why {not_passed} tests did not pass</h2><div class="grid3">{causes}</div></div>' if not_passed else ""}
<div class="sec how">
  <h2 style="font-size:12pt;margin-bottom:8px">How Proofrun decides pass or fail</h2>
  <div class="grid3 small">
    <div><b>1 · Do the steps</b><div class="muted">A real browser follows the steps on your site and records a video and a screenshot of every step.</div></div>
    <div><b>2 · Compare before and after</b><div class="muted">The page is read right before the last action and after it: new text, messages, address, tabs, downloads.</div></div>
    <div><b>3 · Pass only with proof</b><div class="muted">A pass needs a check that was false before the action and true after it. Otherwise: not confirmed.</div></div>
  </div>
</div>"""


def _pages(r: dict) -> str:
    rows = "".join(
        f'<tr><td><b>{_e(p["page"])}</b>{_bar(p, "mini")}</td><td>{p["total"]}</td><td class="ok">{p["passed"]}</td>'
        f'<td>{p["failed"]}</td><td>{p["not_confirmed"]}</td><td>{p["not_run"]}</td></tr>' for p in r["pages"])
    return (f'<div class="sec pagebreak"><h2>Results by page</h2><table><thead><tr><th style="width:46%">Page</th><th>Tests</th>'
            f'<th>Passed</th><th>Failed</th><th>Not confirmed</th><th>Could not run</th></tr></thead><tbody>{rows}</tbody></table></div>')


def _test(t: dict) -> str:
    name, color, _ = OUT[t["outcome"]]
    cause = CAUSE.get(t["cause"] or "", None)
    checks = "".join(
        f'<li><span class="{"ok" if c["passed"] else "bad"}">{"✓" if c["passed"] else "✕"}</span> {_e(c["text"])}'
        + ("" if c["passed"] else f' <span class="muted">· found: {_e(c["actual"])}</span>') + "</li>" for c in t["checks"])
    steps = "".join(
        f'<li><span class="muted">{i}.</span> {_e(s["text"])}' + ("" if s["ok"] else f' <span class="bad">· {_e(s["error"] or "failed")}</span>') + "</li>"
        for i, s in enumerate(t["steps"], 1))
    before = _img(t.get("before_screenshot"), "The page before the last action")
    after = _img(t.get("final_screenshot"), "The page at the end of the test")
    shots = ""
    if before and after:
        shots = (f'<div class="shots grid2"><figure>{before}<figcaption>Before the last action</figcaption></figure>'
                 f'<figure>{after}<figcaption>After: where the result is judged</figcaption></figure></div>')
    elif after:
        shots = f'<div class="shots grid2"><figure>{after}<figcaption>The page at the end of the test</figcaption></figure></div>'
    return f"""
<div class="test">
  <div><span class="chip" style="background:{color}">{name}</span> <span class="id">{_e(t["case_id"])} · {_e(t["page"])} · {t["duration_s"]} s</span></div>
  <h3>{_e(t["title"])}</h3>
  <div class="ew"><div><div class="k">Expected</div>{_e(t["expected"])}</div><div style="background:#fbf6f2"><div class="k">What happened</div>{_e(t["why"])}</div></div>
  {f'<div class="fix"><b>{cause[0]}.</b> {_e(t["fix"] or cause[1])}</div>' if cause else ""}
  {shots}
  <div class="grid2" style="margin-top:6px">
    <div>{f'<b class="small">What was checked</b><ul class="l">{checks}</ul>' if checks else ""}</div>
    <div>{f'<b class="small">What the browser did</b><ul class="l">{steps}</ul>' if steps else ""}</div>
  </div>
</div>"""


def render_html(r: dict) -> str:
    attention = [t for t in r["tests"] if t["outcome"] != "passed"]
    passed = [t for t in r["tests"] if t["outcome"] == "passed"]
    body = [_summary(r), _pages(r)]
    if attention:
        body.append(f'<div class="sec"><h2>Tests that did not pass ({len(attention)})</h2>'
                    + "".join(_test(t) for t in attention) + "</div>")
    if passed:
        rows = "".join(f'<tr><td class="id">{_e(t["case_id"])}</td><td><b>{_e(t["title"])}</b><div class="muted small">{_e(t["why"])}</div></td>'
                       f'<td>{_e(t["page"])}</td><td>{t["duration_s"]} s</td></tr>' for t in passed)
        body.append(f'<div class="sec"><h2>Passed tests ({len(passed)})</h2><table><thead><tr><th>Test</th><th>What it proved</th>'
                    f'<th>Page</th><th>Time</th></tr></thead><tbody>{rows}</tbody></table></div>')
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Test run report - {_e(r["host"])}</title>'
            f'<style>{CSS}</style></head><body>{"".join(body)}</body></html>')


FOOTER = ('<div style="width:100%;font:8px Inter,Segoe UI,sans-serif;color:#77756e;padding:0 14mm;display:flex;justify-content:space-between">'
          '<span>Proofrun · test run report</span><span><span class="pageNumber"></span> / <span class="totalPages"></span></span></div>')


def render_pdf(report: dict, browser: Any = None) -> bytes:
    """browser: an already running Chromium (tests); otherwise one is started and closed here."""
    html = render_html(report)
    if browser is not None:
        return _print(browser, html)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        try:
            return _print(b, html)
        finally:
            b.close()


def _print(browser: Any, html: str) -> bytes:
    page = browser.new_page()
    try:
        page.set_content(html, wait_until="load")
        return page.pdf(format="A4", print_background=True, display_header_footer=True,
                        header_template="<span></span>", footer_template=FOOTER,
                        margin={"top": "16mm", "bottom": "18mm", "left": "14mm", "right": "14mm"})
    finally:
        page.close()
