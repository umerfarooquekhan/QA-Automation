"""Phase 1 for real: explore a site and generate test cases (DeepSeek + MongoDB).

    python scripts/run_crawl.py https://www.saucedemo.com/ --username standard_user --password secret_sauce --max-pages 8
    python scripts/run_crawl.py https://site/login --username me            # asks for the password
    python scripts/run_crawl.py https://site --max-pages 10                 # public pages only (no login)
    python scripts/run_crawl.py --resume RUN_ID --username me               # continue an interrupted run

A browser window opens (needed if a captcha/OTP appears); do those steps yourself when asked.
"""
import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.llm_client import LLMClient  # noqa: E402
from core.login import Credentials  # noqa: E402
from explorer.crawler import CrawlConfig, crawl  # noqa: E402
from storage.store import Store  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?")
    ap.add_argument("--resume", metavar="RUN_ID")
    ap.add_argument("--username")
    ap.add_argument("--password")
    ap.add_argument("--max-pages", type=int, default=30)
    ap.add_argument("--max-depth", type=int, default=3)
    ap.add_argument("--context-file", help="text file with business rules / app description")
    ap.add_argument("--headless", action="store_true", help="no window (human steps are impossible)")
    ap.add_argument("--retry-failed", action="store_true", help="with --resume: try the pages that failed earlier again")
    ap.add_argument("--no-vision", action="store_true", help="do not use screenshots (DOM only)")
    ap.add_argument("--max-public", type=int, default=8, help="max public pages (About, other login pages ...) crawled before login")
    ap.add_argument("--no-click", action="store_true", help="do not click link-like elements to find JS-only pages")
    args = ap.parse_args()

    store = Store()
    store.ping()
    url = args.url
    if args.resume:
        run = store.get_run(args.resume)
        if not run:
            ap.error(f"unknown run id {args.resume}")
        url = run["start_url"]
    if not url:
        ap.error("give a URL (or --resume RUN_ID)")

    creds = None
    if args.username:
        creds = Credentials(args.username, args.password or getpass.getpass("Password: "))
    context = Path(args.context_file).read_text(encoding="utf-8") if args.context_file else ""

    cfg = CrawlConfig(start_url=url, credentials=creds, max_pages=args.max_pages, max_depth=args.max_depth,
                      business_context=context, headless=args.headless,
                      click_discovery=not args.no_click, retry_failed=args.retry_failed,
                      use_vision=not args.no_vision, max_public_pages=args.max_public)
    llm = LLMClient()
    summary = crawl(cfg, llm=llm, store=store, run_id=args.resume)

    print("\n" + "=" * 70)
    print(f"Run id          : {summary.run_id}")
    print(f"Stopped because : {summary.stopped_reason}")
    print(f"Pages           : {summary.pages}")
    print(f"Test cases      : {summary.test_cases}  (need review: {summary.needs_review})")
    print(f"By source       : {summary.by_source}")
    print(f"Human handoffs  : {summary.human_handoffs}")
    print(f"LLM             : {summary.llm_calls} calls, {summary.tokens} tokens")
    for f in summary.files:
        print(f"Saved           : {f}")


if __name__ == "__main__":
    main()