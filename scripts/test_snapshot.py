"""Step 2 check: open a URL, print the LLM-ready snapshot, save raw JSON.

    python scripts/test_snapshot.py                      # default: saucedemo login page
    python scripts/test_snapshot.py https://your-site    # any URL
    python scripts/test_snapshot.py URL --headed         # watch the browser
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import DATA_DIR  # noqa: E402
from core.browser import BrowserSession  # noqa: E402
from explorer.page_snapshot import capture_snapshot  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?", default="https://www.saucedemo.com/")
    ap.add_argument("--headed", action="store_true", help="show the browser window")
    ap.add_argument("--max-chars", type=int, default=14000)
    args = ap.parse_args()

    with BrowserSession(headless=not args.headed) as bs:
        bs.goto(args.url)
        snap = capture_snapshot(bs.page)

    text = snap.to_prompt_text(max_chars=args.max_chars)
    print(text)
    print("\n" + "=" * 60)
    print(f"interactive elements : {len(snap.elements)}")
    print(f"prompt text          : {len(text)} chars (~{len(text) // 4} tokens)")

    out_dir = DATA_DIR / "snapshots"
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", args.url).strip("_")[:60]
    out_file = out_dir / f"{slug}.json"
    out_file.write_text(json.dumps(snap.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"raw JSON saved       : {out_file}")


if __name__ == "__main__":
    main()