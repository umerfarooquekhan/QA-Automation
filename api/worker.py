"""api/worker.py - background worker: takes queued runs from MongoDB and runs Phase 1's crawl() unchanged.

    python -m api.worker

One job at a time (an exploration run, or an execution of test cases). The browser runs without a window
and is shown live in the web app, where a person also does OTP/captcha steps (WORKER_HEADLESS=0: real window).
Closing the web page does not stop a run; stopping the worker does (the run is then marked worker_lost).
Run state lives in explore_runs; control flags from the API: control.stop, control.human_action.
"""
from __future__ import annotations

import os
import signal
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from bson import ObjectId
from pymongo import ReturnDocument

import config
from api.services.events import EventLog, ensure_event_indexes
from api.services.gate import ApiHumanGate
from api.services.live import apply_inputs, live_session_class
from api.services.run_store import ApiStore
from api.services.secrets import SecretBox, SecretKeyMissing
from api.settings import load_api_settings
from core.login import Credentials
from explorer.crawler import CrawlConfig, crawl
from explorer.fingerprint import route_template
from explorer.safety import is_destructive

ACTIVE = ["running", "waiting_human", "stopping"]
HEARTBEAT_S = 5
STALE_AFTER_S = 30


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _env_bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    return default if v is None or not v.strip() else v.strip().lower() in {"1", "true", "yes", "on"}


class RunBoundStore(ApiStore):
    """The Store handed to crawl(): create_run() returns the run the API already created, and every
    document the crawler writes gets the run's workspace_id."""

    def __init__(self, run_id: str, workspace_id: str, **kw: Any) -> None:
        super().__init__(workspace_id=workspace_id, **kw)
        self.bound_run_id = run_id

    def create_run(self, start_url: str, config: Optional[dict] = None) -> str:
        self.runs.update_one({"_id": ObjectId(self.bound_run_id)}, {"$set": {"config": config or {}, "updated_at": _now()}})
        return self.bound_run_id

    def add_frontier(self, run_id: str, url: str, depth: int, parent_url: Optional[str] = None) -> bool:
        added = super().add_frontier(run_id, url, depth, parent_url)
        if added:
            self.frontier.update_one({"run_id": run_id, "route": route_template(url)}, {"$set": {"workspace_id": self.workspace_id}})
        return added

    def upsert_page(self, run_id: str, page_key: str, **kw: Any) -> None:
        super().upsert_page(run_id, page_key, workspace_id=self.workspace_id, **kw)

    def save_test_cases(self, run_id: str, cases: list) -> None:
        super().save_test_cases(run_id, cases)
        self.cases.update_many({"run_id": run_id, "workspace_id": {"$exists": False}}, {"$set": {"workspace_id": self.workspace_id}})


def never_touch_context(business_context: str, words: list[str]) -> str:
    """Custom 'never touch' words (the built-in ones are enforced by explorer/safety.py) become a prompt rule."""
    extra = [w for w in words if not is_destructive(w)]
    if not extra:
        return business_context
    rule = "Never write steps that click, submit or change these controls: " + ", ".join(f"'{w}'" for w in extra) + "."
    return (business_context.rstrip() + "\n\n" + rule).strip()


class Worker:
    def __init__(self, *, store: Optional[ApiStore] = None, crawl_fn: Callable = crawl,
                 generate_fn: Optional[Callable] = None, llm_factory: Optional[Callable[[], Any]] = None,
                 headless: Optional[bool] = None, human_timeout_s: Optional[float] = None,
                 data_dir: Optional[Path] = None, poll_s: float = 2.0, worker_id: Optional[str] = None,
                 gate_hook: Optional[Callable] = None, gate_requires_visible_browser: bool = True) -> None:
        self.settings = load_api_settings()
        self.store = store or ApiStore(workspace_id=self.settings.workspace_id)
        self.crawl_fn, self.generate_fn = crawl_fn, generate_fn
        self.llm_factory = llm_factory
        # The browser runs without a window; you watch it (and do OTP/captcha steps) in the web app.
        # WORKER_HEADLESS=0 opens a real window on this computer instead.
        self.headless = _env_bool("WORKER_HEADLESS", True) if headless is None else headless
        self.live_inputs = self.store.db["live_inputs"]
        self.human_timeout_s = human_timeout_s or float(os.getenv("HUMAN_TIMEOUT_SECONDS", "600"))
        self.data_dir = data_dir or config.DATA_DIR
        self.poll_s = poll_s
        self.gate_hook = gate_hook                                   # tests: act as the human
        self.gate_requires_visible_browser = gate_requires_visible_browser
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}"
        self.workers = self.store.db["workers"]
        self.events_coll = self.store.db["run_events"]
        self._stop = threading.Event()
        # several jobs (explorations and executions of any user) run at the same time, one thread each; one
        # user's long job no longer makes everybody else wait in the queue
        self.max_jobs = max(1, int(os.getenv("WORKER_JOBS", "3")))
        self._jobs_lock = threading.Lock()
        self._active: set[str] = set()
        self._threads: list[threading.Thread] = []
        ensure_event_indexes(self.events_coll)
        self.store.ensure_indexes()

    # ------------------------------------------------------------ lifecycle
    def heartbeat(self) -> None:
        self.workers.update_one({"_id": self.worker_id}, {"$set": {
            "last_seen": _now(), "run_id": next(iter(self._active), None), "run_ids": sorted(self._active),
            "pid": os.getpid(), "host": socket.gethostname()}}, upsert=True)

    def _heartbeat_loop(self) -> None:
        while not self._stop.wait(HEARTBEAT_S):
            try:
                self.heartbeat()
            except Exception:
                pass

    def recover_orphans(self) -> int:
        """Runs left active by a worker that is gone (crash, Ctrl+C, reboot) are marked stopped."""
        alive = {w["_id"] for w in self.workers.find({"last_seen": {"$gte": _now() - timedelta(seconds=STALE_AFTER_S)}})}
        alive.discard(self.worker_id)   # a previous process with our id cannot still be running this run
        n = 0
        for ex in self.store.db["executions"].find({"status": {"$in": ACTIVE}}):
            if ex.get("worker_id") in alive:
                continue
            self.store.db["executions"].update_one({"_id": ex["_id"]}, {
                "$set": {"status": "stopped", "stopped_reason": "worker_lost", "finished_at": _now()}, "$unset": {"human": ""}})
            self.store.secrets.delete_many({"run_id": str(ex["_id"])})
            EventLog(self.events_coll, str(ex["_id"]), ex.get("workspace_id", "default")).emit(
                "done", status="stopped", stopped_reason="worker_lost")
            self._settle("execution", ex["_id"])
        for run in self.store.runs.find({"status": {"$in": ACTIVE}, "origin": "api"}):
            if run.get("worker_id") in alive:
                continue
            run_id = str(run["_id"])
            self.store.runs.update_one({"_id": run["_id"]}, {
                "$set": {"status": "stopped", "stopped_reason": "worker_lost", "finished_at": _now()},
                "$unset": {"human": ""}})
            self.store.secrets.delete_many({"run_id": run_id})
            ev = EventLog(self.events_coll, run_id, run.get("workspace_id", "default"))
            ev.emit("log", message="The worker stopped while this run was active. Start a new run to continue.")
            ev.emit("done", status="stopped", stopped_reason="worker_lost")
            self._settle("run", run["_id"])
            n += 1
        return n

    def _settle(self, kind: str, doc_id) -> None:
        """Give back the credits a finished job reserved but did not use (never fails the worker)."""
        try:
            from api.services.credits import settle
            settle(self.store.db, kind, doc_id)
        except Exception as exc:
            print(f"[worker] could not settle credits of {kind} {doc_id}: {type(exc).__name__}: {exc}", flush=True)

    def claim_execution(self) -> Optional[dict]:
        return self.store.db["executions"].find_one_and_update(
            {"status": "queued"},
            {"$set": {"status": "running", "started_at": _now(), "worker_id": self.worker_id, "updated_at": _now()}},
            sort=[("created_at", 1)], return_document=ReturnDocument.AFTER)

    def execute_tests(self, ex: dict) -> str:
        """Run the test cases of one execution (Phase 2) with the executor."""
        from executor.case_input import Values, from_case_doc
        from executor.runner import ExecContext, run_cases
        from executor.store import ExecStore

        eid = str(ex["_id"])
        ws = ex.get("workspace_id") or "default"
        coll = self.store.db["executions"]
        oid_ = ex["_id"]
        events = EventLog(self.events_coll, eid, ws)
        reason = "finished"
        login_file = self._login_file("exec", eid)
        counts: dict[str, int] = {}
        status_of: dict[str, str] = {}
        try:
            run = self.store.runs.find_one({"_id": ObjectId(ex["run_id"])}) or {}
            uids = ex.get("case_uids") or []
            by_id = {str(d["_id"]): d for d in self.store.cases.find({"_id": {"$in": [ObjectId(u) for u in uids]}})}
            cases = [from_case_doc(by_id[u]) for u in uids if u in by_id]
            password = self._password(eid)
            username = run.get("username")
            events.emit("status", status="running", stopped_reason=None)
            events.emit("log", message=f"Running {len(cases)} test cases ({min(len(cases), int((ex.get('options') or {}).get('workers', 1)))} at a time)")
            if self.llm_factory:
                llm = self.llm_factory()
            else:
                from core.llm_client import LLMClient
                llm = LLMClient()
            from executor.runner import current_slot

            def live_key() -> str:            # the live picture of the test that is waiting (one per parallel slot)
                return f"exec-{eid}-{current_slot()}"

            gate = ApiHumanGate(coll, eid, events, timeout_s=self.human_timeout_s, requires_visible_browser=False,
                                screenshot_path=self.data_dir / "executions" / eid / "human_step.png",
                                on_poll=lambda page: apply_inputs(page, self.live_inputs, live_key()),
                                live_key_fn=live_key)

            def on_event(e: dict) -> None:
                t = e.get("type")
                if t == "case_started":
                    coll.update_one({"_id": oid_}, {"$set": {f"current.{e['slot']}": e["case_id"]}})
                    events.emit("case_started", **{k: e[k] for k in ("index", "total", "case_id", "title", "slot")})
                elif t == "case_done":
                    status_of[e["case_id"]] = e["status"]        # by test: a retried event never counts twice
                    counts.clear()
                    for st in status_of.values():
                        counts[st] = counts.get(st, 0) + 1
                    coll.update_one({"_id": oid_}, {"$set": {"counts": counts, f"current.{e['slot']}": None}})
                    events.emit("case_done", **{k: e.get(k) for k in ("index", "total", "case_id", "status", "mode",
                                                                       "reason", "duration_s", "llm_calls", "slot")})
                else:
                    events.emit("log", message=str(e.get("message", ""))[:500])

            def should_stop() -> bool:
                d = coll.find_one({"_id": oid_}, {"control.stop": 1}) or {}
                return bool((d.get("control") or {}).get("stop"))

            ctx = ExecContext(
                values=Values(run.get("start_url") or "", username, password), llm=llm,
                store=ExecStore(self.store.db, ws), evidence_root=self.data_dir / "executions",
                headless=self.headless, credentials=Credentials(username, password) if username and password else None,
                login_url=run.get("login_url") or run.get("start_url"), gate=gate,
                agent_model=os.getenv("EXEC_AGENT_MODEL") or getattr(getattr(llm, "settings", None), "light_model", None),
                judge_model=os.getenv("EXEC_JUDGE_MODEL") or getattr(getattr(llm, "settings", None), "main_model", None),
                rerecord=bool((ex.get("options") or {}).get("rerecord")), on_event=on_event, should_stop=should_stop,
                live_prefix=f"exec-{eid}", session_file=login_file,
            )
            ExecStore(self.store.db, ws).ensure_indexes()
            results = run_cases(cases, ctx, execution_id=eid, workers=int((ex.get("options") or {}).get("workers", 1)))
            if should_stop():
                reason = "stopped_by_user"
            elif len(results) < len(cases):
                # never call a plan finished when some of its tests did not run
                reason = f"incomplete: {len(cases) - len(results)} of {len(cases)} tests did not run"
                events.emit("log", message=f"{len(cases) - len(results)} tests did not run: run them again from the test plan")
        except SecretKeyMissing as exc:
            reason = "secret_unavailable"
            events.emit("log", message=f"Could not read the saved password: {exc}")
        except Exception as exc:  # the worker must survive any execution
            reason = f"error: {type(exc).__name__}: {str(exc)[:300]}"
            events.emit("log", message=reason)
        finally:
            status = "completed" if reason == "finished" else "stopped"
            coll.update_one({"_id": oid_}, {"$set": {"status": status, "stopped_reason": reason, "finished_at": _now(),
                                                     "counts": counts, "current": {}}, "$unset": {"human": ""}})
            self.store.secrets.delete_many({"run_id": eid})
            events.emit("status", status=status, stopped_reason=reason)
            events.emit("done", status=status, stopped_reason=reason, counts=counts)
            self._settle("execution", oid_)
            self._forget_login(login_file)
        return reason

    def claim(self) -> Optional[dict]:
        return self.store.runs.find_one_and_update(
            {"status": "queued"},
            {"$set": {"status": "running", "started_at": _now(), "worker_id": self.worker_id, "updated_at": _now()}},
            sort=[("created_at", 1)], return_document=ReturnDocument.AFTER)

    def run_forever(self) -> None:
        self.heartbeat()
        n = self.recover_orphans()
        print(f"[worker {self.worker_id}] ready" + (f" ({n} orphaned runs marked stopped)" if n else ""), flush=True)
        threading.Thread(target=self._heartbeat_loop, daemon=True).start()
        print(f"[worker] runs up to {self.max_jobs} jobs at the same time (WORKER_JOBS)", flush=True)
        while not self._stop.is_set():
            with self._jobs_lock:
                self._threads = [t for t in self._threads if t.is_alive()]
                free = len(self._threads) < self.max_jobs
            job = None
            if free:
                run = self.claim()
                job = ("run", run) if run is not None else None
                if job is None:
                    ex = self.claim_execution()
                    job = ("execution", ex) if ex is not None else None
            if job is None:
                self._stop.wait(self.poll_s)
                continue
            t = threading.Thread(target=self._run_job, args=job, daemon=True, name=f"job-{job[1]['_id']}")
            with self._jobs_lock:
                self._threads.append(t)
            t.start()
        for t in list(self._threads):   # shutting down: let the jobs finish their current page or test
            t.join()

    def _run_job(self, kind: str, doc: dict) -> None:
        jid = str(doc["_id"])
        with self._jobs_lock:
            self._active.add(jid)
        try:
            if kind == "execution":
                print(f"[worker] execution {jid} started ({len(doc.get('case_uids') or [])} test cases)", flush=True)
                print(f"[worker] execution {jid} ended: {self.execute_tests(doc)}", flush=True)
            else:
                print(f"[worker] run {jid} started ({doc.get('start_url')})", flush=True)
                print(f"[worker] run {jid} ended: {self.execute(doc)}", flush=True)
        except Exception as exc:   # noqa: BLE001 - execute/execute_tests already record their own errors
            print(f"[worker] {kind} {jid} failed: {type(exc).__name__}: {exc}", flush=True)
        finally:
            with self._jobs_lock:
                self._active.discard(jid)

    def _login_file(self, kind: str, job_id: str) -> Path:
        """Each job keeps its own login: two users testing the same site never share a session."""
        folder = self.data_dir / "sessions" / "jobs"
        folder.mkdir(parents=True, exist_ok=True)
        return folder / f"{kind}-{job_id}.json"

    @staticmethod
    def _forget_login(path: Path) -> None:
        try:
            path.unlink()
        except OSError:
            pass

    def shutdown(self) -> None:
        """Stop taking new runs; a run in progress is asked to stop after its current page."""
        self._stop.set()
        for jid in list(self._active):
            self.store.runs.update_one({"_id": ObjectId(jid), "status": {"$in": ACTIVE}},
                                       {"$set": {"control.stop": True, "status": "stopping"}})

    # ------------------------------------------------------------ one run
    def _password(self, run_id: str) -> Optional[str]:
        sec = self.store.secrets.find_one({"run_id": run_id})
        return SecretBox(self.settings.secret_key).decrypt(sec["password"]) if sec else None

    def execute(self, run: dict) -> str:
        run_id = str(run["_id"])
        ws = run.get("workspace_id") or "default"
        rstore = RunBoundStore(run_id, ws, settings=self.store.settings)
        events = EventLog(self.events_coll, run_id, ws)
        login_file = self._login_file("run", run_id)
        events.emit("status", status="running", stopped_reason=None)
        oid = ObjectId(run_id)
        limits, options = run.get("limits") or {}, run.get("options") or {}
        llm = None
        stop_seen = False

        def should_stop() -> bool:
            nonlocal stop_seen
            doc = self.store.runs.find_one({"_id": oid}, {"control.stop": 1}) or {}
            stop = bool((doc.get("control") or {}).get("stop"))
            if stop and not stop_seen:
                stop_seen = True
                events.emit("log", message="Stop requested - finishing the current page and stopping.")
            return stop

        def flush_counters() -> dict:
            usage = getattr(llm, "usage", None)
            calls = getattr(usage, "calls", 0)
            tokens = getattr(usage, "prompt_tokens", 0) + getattr(usage, "completion_tokens", 0)
            self.store.runs.update_one({"_id": oid}, {"$set": {"llm_calls": calls, "tokens": tokens, "updated_at": _now()}})
            return {"llm_calls": calls, "tokens": tokens}

        def on_event(ev: dict) -> None:
            if ev.get("type") == "page":
                events.emit("page", **{k: ev.get(k) for k in ("status", "url", "depth", "n_cases", "reason", "pages_done", "max_pages")})
                usage = flush_counters()
                run_now = self.store.runs.find_one({"_id": oid}) or run
                c = self.store.counters(run_now)
                events.emit("progress", pages_done=c["pages_done"], max_pages=limits.get("max_pages"), cases=c["cases"],
                            needs_review=c["needs_review"], queued=c["queued"], **usage)
            else:
                events.emit("log", message=str(ev.get("message", ""))[:2000])

        reason = "error"
        try:
            password = self._password(run_id)
            creds = Credentials(run["username"], password) if run.get("username") and password else None
            cfg = CrawlConfig(
                start_url=run["start_url"], credentials=creds,
                max_pages=int(limits.get("max_pages", 30)), max_depth=int(limits.get("max_depth", 3)),
                business_context=never_touch_context(run.get("business_context") or "", run.get("never_touch") or []),
                headless=self.headless, click_discovery=bool(options.get("click_discovery", True)),
                use_vision=bool(options.get("use_vision", True)),
                max_public_pages=int(limits.get("max_public", 8)) if options.get("explore_public_pages", True) else 0,
                session_file=login_file,
            )
            if self.llm_factory:
                llm = self.llm_factory()
            else:
                from core.llm_client import LLMClient
                llm = LLMClient()
            live_key = f"run-{run_id}"
            gate = ApiHumanGate(self.store.runs, run_id, events, timeout_s=self.human_timeout_s,
                                screenshot_path=self.data_dir / "runs" / run_id / "human_step.png",
                                requires_visible_browser=False,
                                on_poll=lambda page: apply_inputs(page, self.live_inputs, live_key))
            gate.on_wait = self.gate_hook
            kw: dict[str, Any] = {"llm": llm, "store": rstore, "gate": gate, "on_event": on_event, "should_stop": should_stop}
            if self.generate_fn:
                kw["generate_fn"] = self.generate_fn
            import explorer.crawler as crawler_mod
            original = crawler_mod.BrowserSession
            crawler_mod.BrowserSession = live_session_class(live_key)   # stream this run's browser to the web app
            try:
                summary = self.crawl_fn(cfg, **kw)
            finally:
                crawler_mod.BrowserSession = original
            reason = summary.stopped_reason
        except SecretKeyMissing as exc:
            reason = "secret_unavailable"
            events.emit("log", message=f"Could not read the saved password: {exc}")
        except Exception as exc:  # the worker must survive any run
            reason = f"error: {type(exc).__name__}: {str(exc)[:300]}"
            events.emit("log", message=reason)
        finally:
            usage = flush_counters()
            if should_stop():
                reason = "stopped_by_user"
            status = "completed" if reason in ("finished", "max_pages") else "stopped"
            self.store.runs.update_one({"_id": oid}, {
                "$set": {"status": status, "stopped_reason": reason, "finished_at": _now(), **usage},
                "$unset": {"human": ""}})
            self.store.secrets.delete_many({"run_id": run_id})   # the password is only kept while the run is active
            events.emit("status", status=status, stopped_reason=reason)
            events.emit("done", status=status, stopped_reason=reason)
            self._settle("run", oid)
            self._forget_login(login_file)
            rstore.close()
        return reason


def main() -> None:
    worker = Worker()
    worker.store.ping()

    def _bye(*_: Any) -> None:
        if worker._stop.is_set():
            raise KeyboardInterrupt   # second Ctrl+C: leave now (the run is marked worker_lost on next start)
        print("[worker] shutting down: the current run stops after its page (Ctrl+C again to force) ...", flush=True)
        worker.shutdown()

    signal.signal(signal.SIGINT, _bye)
    signal.signal(signal.SIGTERM, _bye)
    worker.run_forever()


if __name__ == "__main__":
    main()
