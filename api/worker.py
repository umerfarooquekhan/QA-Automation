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
from core import netguard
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
        netguard.activate()     # every browser this worker opens refuses localhost / internal addresses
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
        # one workspace may not fill every slot while others wait (accounts on); a single local workspace may
        cap = int(os.getenv("WORKER_JOBS_PER_WORKSPACE", "2"))
        self.jobs_per_workspace = max(1, cap) if self.settings.auth_required else self.max_jobs
        # no job runs for ever: past this, it stops after its current page / test (JOB_TIME_LIMIT_MINUTES)
        self.job_time_limit_s = max(60.0, float(os.getenv("JOB_TIME_LIMIT_MINUTES", "180")) * 60)
        self._last_recover = 0.0
        self._last_cleanup = 0.0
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
        """Jobs left active by a worker that is gone (crash, kill, reboot) are marked stopped, their password is
        deleted and their unused credits go back. Runs at start AND every 30 seconds while working: with more
        than one worker, the jobs of a dead one are picked up by the others instead of staying "running" for
        ever. A job of a worker that is alive (fresh heartbeat), or one this process is running, is never touched."""
        alive = {w["_id"] for w in self.workers.find({"last_seen": {"$gte": _now() - timedelta(seconds=STALE_AFTER_S)}})}
        alive.discard(self.worker_id)   # our own id only protects what this process really runs (self._active)
        with self._jobs_lock:
            mine = set(self._active)
        n = 0
        for kind, coll, query in (("execution", self.store.db["executions"], {"status": {"$in": ACTIVE}}),
                                  ("run", self.store.runs, {"status": {"$in": ACTIVE}, "origin": "api"})):
            for doc in coll.find(query):
                jid = str(doc["_id"])
                if jid in mine or doc.get("worker_id") in alive:
                    continue
                done = coll.update_one({"_id": doc["_id"], "status": {"$in": ACTIVE}}, {
                    "$set": {"status": "stopped", "stopped_reason": "worker_lost", "finished_at": _now()},
                    "$unset": {"human": ""}})
                if not done.modified_count:
                    continue                      # another worker recovered it a moment ago
                for step in (lambda: self.store.secrets.delete_many({"run_id": jid}),
                             lambda: self._forget_login(self._login_file("exec" if kind == "execution" else "run", jid)),
                             lambda: self._lost_events(kind, jid, doc.get("workspace_id", "default")),
                             lambda: self._settle(kind, doc["_id"])):
                    self._safely(step, f"clean up {kind} {jid}")
                n += 1
        return n

    def _lost_events(self, kind: str, jid: str, workspace_id: str) -> None:
        ev = EventLog(self.events_coll, jid, workspace_id)
        ev.emit("log", message="The worker stopped while this was active. " +
                ("Run the tests again." if kind == "execution" else "Start a new run to continue."))
        ev.emit("done", status="stopped", stopped_reason="worker_lost")

    @staticmethod
    def _safely(step: Callable[[], Any], what: str) -> None:
        """One clean-up step. A failure is printed and the NEXT step still runs: a database hiccup while marking a
        job finished must not also keep its password, its credits and its login file."""
        try:
            step()
        except Exception as exc:      # noqa: BLE001
            print(f"[worker] could not {what}: {type(exc).__name__}: {str(exc)[:200]}", flush=True)

    def _job_guard(self, coll, oid_, started: float) -> Callable[[], Optional[str]]:
        """Why this job has to stop now, or None: the user asked, it ran past the time limit, or another worker
        declared it lost (our heartbeat was silent) - then it must not go on working for free."""
        def why() -> Optional[str]:
            d = coll.find_one({"_id": oid_}, {"control.stop": 1, "stopped_reason": 1, "status": 1}) or {}
            if d.get("status") == "stopped" and d.get("stopped_reason") == "worker_lost":
                return "worker_lost"
            if (d.get("control") or {}).get("stop"):
                return "stopped_by_user"
            if time.monotonic() - started > self.job_time_limit_s:
                return "time_limit"
            return None
        return why

    def _settle(self, kind: str, doc_id) -> None:
        """Give back the credits a finished job reserved but did not use (never fails the worker)."""
        try:
            from api.services.credits import settle
            settle(self.store.db, kind, doc_id)
        except Exception as exc:
            print(f"[worker] could not settle credits of {kind} {doc_id}: {type(exc).__name__}: {exc}", flush=True)

    def _busy_workspaces(self) -> list[str]:
        """Workspaces that already have their share of jobs running (on any worker)."""
        counts: dict[str, int] = {}
        for coll in (self.store.runs, self.store.db["executions"]):
            for d in coll.find({"status": {"$in": ACTIVE}}, {"workspace_id": 1}):
                ws = d.get("workspace_id") or "default"
                counts[ws] = counts.get(ws, 0) + 1
        return [ws for ws, n in counts.items() if n >= self.jobs_per_workspace]

    def _claim(self, coll, busy: Optional[list[str]] = None) -> Optional[dict]:
        q: dict[str, Any] = {"status": "queued"}
        if busy:
            q["workspace_id"] = {"$nin": busy}
        return coll.find_one_and_update(
            q, {"$set": {"status": "running", "started_at": _now(), "worker_id": self.worker_id, "updated_at": _now()}},
            sort=[("created_at", 1)], return_document=ReturnDocument.AFTER)

    def claim_execution(self, busy: Optional[list[str]] = None) -> Optional[dict]:
        return self._claim(self.store.db["executions"], busy)

    def claim_next(self) -> Optional[tuple[str, dict]]:
        """The job that waited longest, of a workspace that still has a free share: explorations and test runs
        in one line (before, a queued exploration always went first and test runs could wait for ever)."""
        busy = self._busy_workspaces()
        q: dict[str, Any] = {"status": "queued", **({"workspace_id": {"$nin": busy}} if busy else {})}
        oldest = []
        for kind, coll in (("run", self.store.runs), ("execution", self.store.db["executions"])):
            d = coll.find_one(q, {"created_at": 1}, sort=[("created_at", 1)])
            if d:
                oldest.append((d.get("created_at") or _now(), kind))
        for _, kind in sorted(oldest, key=lambda t: (t[0].replace(tzinfo=None), t[1])):
            doc = self.claim(busy) if kind == "run" else self.claim_execution(busy)
            if doc is not None:
                return kind, doc
        return None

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
        stop_reason = self._job_guard(coll, oid_, time.monotonic())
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
                return stop_reason() is not None

            ctx = ExecContext(
                values=Values(run.get("start_url") or "", username, password), llm=llm,
                store=ExecStore(self.store.db, ws), evidence_root=self.data_dir / "executions",
                headless=self.headless, credentials=Credentials(username, password) if username and password else None,
                login_url=run.get("login_url") or run.get("start_url"), gate=gate,
                agent_model=os.getenv("EXEC_AGENT_MODEL") or getattr(getattr(llm, "settings", None), "light_model", None),
                judge_model=os.getenv("EXEC_JUDGE_MODEL") or getattr(getattr(llm, "settings", None), "main_model", None),
                rerecord=bool((ex.get("options") or {}).get("rerecord")), on_event=on_event, should_stop=should_stop,
                live_prefix=f"exec-{eid}", session_file=login_file,
                never_click=list(run.get("never_touch") or []),
            )
            ExecStore(self.store.db, ws).ensure_indexes()
            results = run_cases(cases, ctx, execution_id=eid, workers=int((ex.get("options") or {}).get("workers", 1)))
            why = stop_reason()
            if why:
                reason = why                 # stopped_by_user | time_limit | worker_lost
                if why == "time_limit":
                    events.emit("log", message="This test run reached the time limit and was stopped. Run the rest again from the test plan.")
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
            # every step on its own: one that fails must not keep the password, the credits or the login file.
            # A job another worker already declared lost keeps that verdict (and was settled there).
            for what, step in (
                ("mark the test run finished", lambda: coll.update_one(
                    {"_id": oid_, "stopped_reason": {"$ne": "worker_lost"}},
                    {"$set": {"status": status, "stopped_reason": reason, "finished_at": _now(),
                              "counts": counts, "current": {}}, "$unset": {"human": ""}})),
                ("delete the saved password", lambda: self.store.secrets.delete_many({"run_id": eid})),
                ("report the end", lambda: events.emit("status", status=status, stopped_reason=reason)),
                ("report the end", lambda: events.emit("done", status=status, stopped_reason=reason, counts=counts)),
                ("return unused credits", lambda: self._settle("execution", oid_)),
                ("remove the login file", lambda: self._forget_login(login_file)),
            ):
                self._safely(step, what)
        return reason

    def claim(self, busy: Optional[list[str]] = None) -> Optional[dict]:
        return self._claim(self.store.runs, busy)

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
            self._housekeeping()
            job = self.claim_next() if free else None
            if job is None:
                self._stop.wait(self.poll_s)
                continue
            t = threading.Thread(target=self._run_job, args=job, daemon=True, name=f"job-{job[1]['_id']}")
            with self._jobs_lock:
                self._threads.append(t)
            t.start()
        for t in list(self._threads):   # shutting down: let the jobs finish their current page or test
            t.join()

    def _housekeeping(self) -> None:
        """Between jobs: recover what a dead worker left behind (every 30 s) and delete old evidence (hourly)."""
        now = time.monotonic()
        if now - self._last_recover >= STALE_AFTER_S:
            self._last_recover = now
            self._safely(self.recover_orphans, "recover orphaned jobs")
        if now - self._last_cleanup >= 3600 or not self._last_cleanup:
            self._last_cleanup = now
            self._safely(self.cleanup_old_data, "clean up old data")

    def cleanup_old_data(self) -> dict:
        from api.services.retention import cleanup
        with self._jobs_lock:
            active = set(self._active)
        out = cleanup(self.store.db, self.data_dir, keep_job_ids=active)
        if any(out.values()):
            print(f"[worker] clean-up: {out}", flush=True)
        return out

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
        """Stop taking new jobs; every job in progress (exploration or test run) is asked to stop after its
        current page / test. Before, a test run was never told, so a deploy waited for the whole plan or killed it."""
        self._stop.set()
        for jid in list(self._active):
            for coll in (self.store.runs, self.store.db["executions"]):      # a job is an exploration OR a test run
                self._safely(lambda c=coll: c.update_one({"_id": ObjectId(jid), "status": {"$in": ACTIVE}},
                                                         {"$set": {"control.stop": True, "status": "stopping"}}),
                             f"ask job {jid} to stop")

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

        stop_reason = self._job_guard(self.store.runs, oid, time.monotonic())

        def should_stop() -> bool:
            nonlocal stop_seen
            why = stop_reason()
            if why and not stop_seen:
                stop_seen = True
                events.emit("log", message={
                    "time_limit": "This run reached the time limit - finishing the current page and stopping.",
                    "worker_lost": "This run was taken over as lost - stopping.",
                }.get(why, "Stop requested - finishing the current page and stopping."))
            return why is not None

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
            live_key = f"run-{run_id}"
            cfg = CrawlConfig(
                session_class=live_session_class(live_key),       # stream THIS run's browser to its own live view
                never_click=list(run.get("never_touch") or []),   # enforced by the crawler, not only told to the AI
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
            gate = ApiHumanGate(self.store.runs, run_id, events, timeout_s=self.human_timeout_s,
                                screenshot_path=self.data_dir / "runs" / run_id / "human_step.png",
                                requires_visible_browser=False,
                                on_poll=lambda page: apply_inputs(page, self.live_inputs, live_key))
            gate.on_wait = self.gate_hook
            kw: dict[str, Any] = {"llm": llm, "store": rstore, "gate": gate, "on_event": on_event, "should_stop": should_stop}
            if self.generate_fn:
                kw["generate_fn"] = self.generate_fn
            summary = self.crawl_fn(cfg, **kw)
            reason = summary.stopped_reason
        except SecretKeyMissing as exc:
            reason = "secret_unavailable"
            events.emit("log", message=f"Could not read the saved password: {exc}")
        except Exception as exc:  # the worker must survive any run
            reason = f"error: {type(exc).__name__}: {str(exc)[:300]}"
            events.emit("log", message=reason)
        finally:
            usage: dict = {}
            try:
                usage = flush_counters()
                reason = stop_reason() or reason          # stopped_by_user | time_limit | worker_lost
            except Exception as exc:      # noqa: BLE001 - the database is away: still do the clean-up below
                print(f"[worker] run {run_id}: {type(exc).__name__} while finishing", flush=True)
            status = "completed" if reason in ("finished", "max_pages") else "stopped"
            for what, step in (
                ("mark the run finished", lambda: self.store.runs.update_one(
                    {"_id": oid, "stopped_reason": {"$ne": "worker_lost"}},
                    {"$set": {"status": status, "stopped_reason": reason, "finished_at": _now(), **usage},
                     "$unset": {"human": ""}})),
                # the password is only kept while the run is active
                ("delete the saved password", lambda: self.store.secrets.delete_many({"run_id": run_id})),
                ("report the end", lambda: events.emit("status", status=status, stopped_reason=reason)),
                ("report the end", lambda: events.emit("done", status=status, stopped_reason=reason)),
                ("return unused credits", lambda: self._settle("run", oid)),
                ("remove the login file", lambda: self._forget_login(login_file)),
                ("close the run's database connection", rstore.close),
            ):
                self._safely(step, what)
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
