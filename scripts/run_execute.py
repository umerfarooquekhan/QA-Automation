"""scripts/run_execute.py - execute the test cases of a run from the command line.

    python scripts/run_execute.py --run <run_id>                    # approved cases (default)
    python scripts/run_execute.py --run <run_id> --cases all
    python scripts/run_execute.py --run <run_id> --cases TC_LOGIN_005,TC_CART_001
    python scripts/run_execute.py --run <run_id> --rerecord         # forget recordings, learn again
    python scripts/run_execute.py --run <run_id> --workers 1        # one test at a time (default 3 in parallel)

The password of the test account is asked for (or read from QA_PASSWORD); it is never stored or sent to the AI.
First run of a test: the AI performs it and the checks are proven. Next runs replay without the AI.
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import DATA_DIR  # noqa: E402
from core.llm_client import LLMClient  # noqa: E402
from core.login import Credentials  # noqa: E402
from executor.case_input import Values, from_case_doc  # noqa: E402
from executor.runner import ExecContext, run_cases  # noqa: E402
from executor.store import ExecStore  # noqa: E402
from storage.store import Store  # noqa: E402

ICON = {"passed": "PASS", "failed": "FAIL", "needs_review": "REVIEW", "error": "ERROR", "blocked": "BLOCKED"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True, help="run id (from the UI or explore_runs)")
    ap.add_argument("--cases", default="approved", help="approved | all | comma-separated test case ids")
    ap.add_argument("--headless", action="store_true", help="no visible browser (human steps then cannot be done)")
    ap.add_argument("--rerecord", action="store_true", help="ignore saved recordings and let the AI learn again")
    ap.add_argument("--no-video", action="store_true")
    ap.add_argument("--workers", type=int, default=3, help="tests that run at the same time (default 3)")
    args = ap.parse_args()

    store = Store()
    run = store.get_run(args.run)
    if not run:
        print(f"run {args.run} not found")
        return 2
    docs = store.list_test_cases(args.run)
    if args.cases == "approved":
        docs = [d for d in docs if d.get("review_status") == "approved"]
    elif args.cases != "all":
        wanted = {c.strip() for c in args.cases.split(",") if c.strip()}
        docs = [d for d in docs if d.get("id") in wanted]
    if not docs:
        print("no test cases selected (approve some in the Review screen, or use --cases all)")
        return 1
    cases = [from_case_doc(d) for d in docs]

    username = run.get("username") or (run.get("config") or {}).get("username")
    password = None
    if any(c.requires_login for c in cases):
        if not username:
            username = input("Test account username: ").strip()
        password = os.getenv("QA_PASSWORD") or getpass.getpass(f"Password for {username}: ")

    def show(e: dict) -> None:
        if e["type"] == "case_started":
            print(f"[{e['index']}/{e['total']}] {e['case_id']} started", flush=True)
        elif e["type"] == "case_done":
            t = e.get("timings") or {}
            parts = ", ".join(f"{k} {v:.0f}s" for k, v in t.items() if v >= 1)
            print(f"[{e['index']}/{e['total']}] {e['case_id']} -> {ICON.get(e['status'], e['status'])} ({e['mode']}, "
                  f"{e['duration_s']:.0f}s{': ' + parts if parts else ''}; AI calls {e['llm_calls']})\n      {e['reason'][:240]}",
                  flush=True)
        else:
            print(e.get("message", ""), flush=True)

    estore = ExecStore(store.db, run.get("workspace_id") or "default")
    estore.ensure_indexes()
    execution_id = estore.create_execution(args.run, [c.uid for c in cases], {"rerecord": args.rerecord})
    estore.update_execution(execution_id, status="running")
    llm = LLMClient()
    ctx = ExecContext(
        values=Values(run["start_url"], username, password),
        llm=llm, store=estore, evidence_root=DATA_DIR / "executions", headless=args.headless,
        credentials=Credentials(username, password) if username and password else None,
        login_url=run.get("login_url") or run["start_url"],
        agent_model=os.getenv("EXEC_AGENT_MODEL") or llm.settings.light_model,
        judge_model=os.getenv("EXEC_JUDGE_MODEL") or llm.settings.main_model,
        rerecord=args.rerecord, video=not args.no_video,
        on_event=show,
    )
    print(f"execution {execution_id}: {len(cases)} test cases\n")
    t0 = time.monotonic()
    results = run_cases(cases, ctx, execution_id=execution_id, workers=max(1, args.workers))
    counts: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    estore.update_execution(execution_id, status="completed", counts=counts)
    print("\nSummary: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))
          + f"   (total {time.monotonic() - t0:.0f}s, {sum(r.llm_calls for r in results)} AI calls)")
    print(f"Evidence (screenshots, video, Playwright trace): {DATA_DIR / 'executions' / execution_id}")
    print("Open a trace with:  playwright show-trace <path to trace.zip>")
    return 0 if counts.get("passed", 0) == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
