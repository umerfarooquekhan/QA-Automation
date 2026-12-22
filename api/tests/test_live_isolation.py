"""Two users explore at the same moment: each run's browser must stream to its OWN live view.

Before, the worker swapped a module global (explorer.crawler.BrowserSession) per run. With runs in parallel
threads the second run overwrote the first one's class, so user A's logged-in browser showed up in user B's
live view. Now the browser class travels inside each run's own CrawlConfig.
"""
from __future__ import annotations

import threading
from types import SimpleNamespace

import explorer.crawler
from api.tests.test_worker import fake_generate, fake_llm
from api.worker import Worker
from core.browser import BrowserSession


def test_parallel_runs_keep_their_own_live_view(store, new_run, tmp_path):
    runs = [new_run(url=f"http://127.0.0.1:88{i}/") for i in range(3)]
    both_inside = threading.Barrier(len(runs), timeout=20)
    seen: dict[str, str] = {}

    def crawl_fn(cfg, *, store, **kw):
        both_inside.wait()                               # every run is inside crawl() at the same time
        seen[store.bound_run_id] = cfg.session_class.live_key
        both_inside.wait()                               # ... and still is when the others read their class
        assert cfg.session_class.live_key == f"run-{store.bound_run_id}"
        return SimpleNamespace(stopped_reason="finished")

    worker = Worker(store=store, crawl_fn=crawl_fn, generate_fn=fake_generate, llm_factory=fake_llm, headless=True,
                    data_dir=tmp_path, worker_id="iso-worker")
    docs = [worker.claim() for _ in runs]
    threads = [threading.Thread(target=worker.execute, args=(d,)) for d in docs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)

    assert seen == {r["id"]: f"run-{r['id']}" for r in runs}
    assert explorer.crawler.BrowserSession is BrowserSession     # nothing shared was replaced
