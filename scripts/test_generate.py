"""Step 4: open a page, generate test cases with DeepSeek, validate, save CSV + JSON.

    python scripts/test_generate.py                          # saucedemo login page
    python scripts/test_generate.py https://your-site/login
    python scripts/test_generate.py URL --requires-login     # page that is only visible after login
    python scripts/test_generate.py URL --context-file notes.txt   # business notes for better expected results
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import DATA_DIR  # noqa: E402
from core.browser import BrowserSession  # noqa: E402
from core.llm_client import LLMClient  # noqa: E402
from explorer.page_snapshot import capture_snapshot  # noqa: E402
from generation.test_case_generator import generate_test_cases  # noqa: E402
from storage.exporter import write_csv, write_json  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?", default="https://www.saucedemo.com/")
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--requires-login", action="store_true")
    ap.add_argument("--context-file", help="text file with business rules / app description")
    ap.add_argument("--model", help="override the main model")
    args = ap.parse_args()

    context = Path(args.context_file).read_text(encoding="utf-8") if args.context_file else ""

    with BrowserSession(headless=not args.headed) as bs:
        bs.goto(args.url)
        snap = capture_snapshot(bs.page)
    print(f"Snapshot: {len(snap.elements)} interactive elements on {snap.url}")

    llm = LLMClient()
    print(f"Generating with {args.model or llm.settings.main_model} ... (can take a minute)")
    res = generate_test_cases(
        llm, snap, requires_login=args.requires_login, business_context=context, model=args.model
    )

    print(f"\nPage: {res.page_name!r} - {res.page_summary}")
    print(f"Page key: {res.page_key}\n")
    print(f"{'ID':<28}{'Type':<12}{'Source':<14}{'Conf':<8}{'Review':<8}Title")
    print("-" * 100)
    for c in res.cases:
        print(f"{c.id:<28}{c.type:<12}{c.source:<14}{c.confidence:<8}{'YES' if c.needs_review else '-':<8}{c.title}")

    print("\nDETAILS")
    for c in res.cases:
        print(f"\n[{c.id}] {c.title}")
        print("  Steps:")
        for line in c.steps_text().splitlines():
            print(f"    {line}")
        print(f"  Expected: {c.expected_result}")
        print(f"  Checks  : {[ (k.check, k.value or k.attribute) for k in c.checks ]}")

    if res.rejected:
        print(f"\nREJECTED ({len(res.rejected)}):")
        for r in res.rejected:
            print(f"  - {r['title']}: {'; '.join(r['reasons'])}")
    if res.warnings:
        print(f"\nWARNINGS ({len(res.warnings)}):")
        for w in res.warnings:
            print(f"  - {w}")

    slug = re.sub(r"[^a-zA-Z0-9]+", "_", args.url).strip("_")[:60]
    out_dir = DATA_DIR / "generated"
    csv_path = write_csv(res.cases, out_dir / f"{slug}.csv")
    json_path = write_json(res.cases, out_dir / f"{slug}.json")
    print(f"\nSaved: {csv_path}\n       {json_path}")
    print(f"LLM usage: {llm.usage}  (thinking={'on' if llm.settings.thinking else 'off'})")


if __name__ == "__main__":
    main()