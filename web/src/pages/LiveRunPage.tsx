import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban, Check, CircleX, Clock, Download, ListChecks, LoaderCircle, Pause, Play, User, X } from "lucide-react";
import { useEffect, useRef } from "react";
import { Link, useParams } from "react-router";
import { useHeader } from "@/app/header-context";
import { LiveBrowser } from "@/components/LiveBrowser";
import { LoginWallNote } from "@/components/LoginWallNote";
import { Button } from "@/components/ui/button";
import { Card, CardTitle } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import { Pill } from "@/components/ui/pill";
import { Progress } from "@/components/ui/progress";
import { ErrorState, Skeleton, Spinner } from "@/components/ui/states";
import { api, type PageRow, type Run } from "@/lib/api";
import { cn } from "@/lib/cn";
import { clock, duration, hm, HUMAN_KIND, isActive, pathOf, runStatusView, shortId } from "@/lib/format";
import { useNow, useRunEvents, type LogLine, type StreamState } from "@/lib/hooks";
import { useHumanAlert } from "@/lib/useHumanAlert";

function seconds(from?: string | null, to?: number | string | null) {
  if (!from) return 0;
  const end = typeof to === "string" ? new Date(to).getTime() : to ?? Date.now();
  return (end - new Date(from).getTime()) / 1000;
}

function ProgressCard({ run, now }: { run: Run; now: number }) {
  const max = run.limits.max_pages ?? 0;
  const done = run.counters.pages_done;
  const pct = max ? Math.round((Math.min(done, max) / max) * 100) : 0;
  const elapsed = run.started_at ? seconds(run.started_at, run.finished_at ?? now) : 0;
  return (
    <Card padding="lg">
      <div className="flex flex-wrap items-center gap-7">
        <div className="min-w-0 flex-[2_1_380px]">
          <div className="mb-2 flex justify-between text-[13px]">
            <span className="font-[650]">{done} of {max} pages</span>
            <span className="text-muted">{pct}% of the page limit</span>
          </div>
          <Progress value={Math.min(done, max)} max={max} label="Pages explored" />
        </div>
        <dl className="m-0 flex flex-wrap gap-7">
          {[
            ["Test cases", run.counters.cases],
            ["Guessed results", run.counters.guessed],
            ["Elapsed", run.started_at ? duration(elapsed) : "—"],
          ].map(([k, v]) => (
            <div key={k as string}>
              <dt className="text-xs font-semibold text-faint uppercase">{k}</dt>
              <dd className="m-0 text-2xl font-bold tabular-nums">{v}</dd>
            </div>
          ))}
        </dl>
      </div>
    </Card>
  );
}

function HumanBanner({ run, now }: { run: Run; now: number }) {
  const qc = useQueryClient();
  const h = run.human!;
  useHumanAlert(`${run.id}-${h.since ?? ""}`, `${HUMAN_KIND[h.kind] ?? h.kind} on ${pathOf(h.url)}: complete it in the live browser.`);
  const done = () => qc.invalidateQueries({ queryKey: ["run", run.id] });
  const cont = useMutation({ mutationFn: () => api.humanContinue(run.id), onSuccess: done });
  const skip = useMutation({ mutationFn: () => api.humanSkip(run.id), onSuccess: done });
  const left = h.timeout_s && h.since ? h.timeout_s - seconds(h.since, now) : null;
  const err = cont.error ?? skip.error;
  return (
    <Card tone="warn" padding="md" role="alert">
      <div className="flex flex-wrap items-center justify-between gap-[18px]">
        <div className="flex flex-[1_1_420px] items-start gap-3.5">
          <div className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-warn-bg text-warn-fg" aria-hidden="true">
            <User className="size-5" strokeWidth={1.8} />
          </div>
          <div>
            <div className="text-base font-bold text-warn-fg">Your help is needed: {HUMAN_KIND[h.kind] ?? h.kind}</div>
            <div className="mt-1 text-sm text-banner-fg">
              The page <span className="font-[650]">{pathOf(h.url)}</span> needs a person. Complete it in the live browser below (click and type in the picture); the agent continues by itself when the page moves on.
              {left !== null ? <> Waiting for {duration(left)} more.</> : null}
            </div>
            {err ? <div className="mt-2 text-[13px] font-semibold text-danger-fg">{(err as Error).message}</div> : null}
          </div>
        </div>
        <div className="flex flex-wrap gap-2.5">
          <Button variant="primary" loading={cont.isPending} disabled={skip.isPending} onClick={() => cont.mutate()}>
            <Check aria-hidden="true" />
            I have done it, continue
          </Button>
          <Button loading={skip.isPending} disabled={cont.isPending} onClick={() => skip.mutate()}>
            Skip this page
          </Button>
        </div>
      </div>
    </Card>
  );
}

const PAGE_VIEW: Record<string, { icon: typeof Check; cls: string; color: string; text: (p: PageRow) => string }> = {
  done: { icon: Check, cls: "bg-ok-bg", color: "text-ok-fg", text: (p) => `${p.page_name ?? "Page"} · ${p.n_cases} test cases` },
  now: { icon: LoaderCircle, cls: "bg-track", color: "text-ink", text: () => "Reading the page, asking the AI ..." },
  waiting: { icon: Pause, cls: "bg-warn-bg", color: "text-warn-fg", text: () => "Waiting for a human step" },
  queued: { icon: Clock, cls: "bg-track", color: "text-faint", text: (p) => `Queued · depth ${p.depth ?? 0}` },
  skipped: { icon: Ban, cls: "bg-track", color: "text-neutral-fg", text: (p) => `Skipped${p.reason ? ` · ${p.reason}` : ""}` },
  failed: { icon: CircleX, cls: "bg-danger-bg", color: "text-danger-fg", text: (p) => `Failed${p.reason ? ` · ${p.reason}` : ""}` },
  blocked: { icon: CircleX, cls: "bg-danger-bg", color: "text-danger-fg", text: (p) => `Blocked${p.reason ? ` · ${p.reason}` : ""}` },
};

function PagesCard({ runId, active }: { runId: string; active: boolean }) {
  const q = useQuery({ queryKey: ["pages", runId], queryFn: () => api.pages(runId), refetchInterval: active ? 10_000 : false });
  return (
    <Card>
      <CardTitle>Pages</CardTitle>
      {q.isLoading ? <Skeleton className="mt-3 h-40" /> : null}
      {q.isError ? <div className="mt-3"><ErrorState error={q.error} onRetry={() => q.refetch()} /></div> : null}
      {q.data && q.data.length === 0 ? <p className="mt-3 mb-0 text-[13px] text-muted">No pages yet. The first page opens in a moment.</p> : null}
      <ul className="m-0 mt-2.5 list-none p-0">
        {q.data?.map((p, i) => {
          const v = PAGE_VIEW[p.status] ?? PAGE_VIEW.queued;
          const Icon = v.icon;
          return (
            <li key={`${p.url}-${i}`} className="flex items-center gap-3 border-t border-line py-2.5">
              <div className={cn("flex size-7 shrink-0 items-center justify-center rounded-full", v.cls)} aria-hidden="true">
                <Icon className={cn("size-[15px]", v.color, p.status === "now" && "animate-spin")} strokeWidth={1.8} />
              </div>
              <div className="min-w-0 flex-1">
                <div className="truncate font-semibold" title={p.url}>{pathOf(p.url)}</div>
                <div className="text-xs text-muted">
                  <span className="sr-only">{p.status}: </span>
                  {v.text(p)}
                </div>
              </div>
            </li>
          );
        })}
      </ul>
    </Card>
  );
}

const TONE: Record<LogLine["tone"], string> = {
  default: "text-muted",
  ok: "font-semibold text-ok-fg",
  warn: "font-semibold text-warn-fg",
  danger: "font-semibold text-danger-fg",
};

function ActivityCard({ lines, state }: { lines: LogLine[]; state: StreamState }) {
  const box = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  useEffect(() => {
    const el = box.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [lines.length]);
  const pill =
    state === "live" ? <Pill tone="ok" icon={Play}>Live</Pill>
    : state === "ended" ? <Pill icon={Check}>Ended</Pill>
    : state === "offline" ? <Pill tone="danger" icon={CircleX}>Disconnected</Pill>
    : <Pill tone="info" icon={LoaderCircle}>Connecting</Pill>;
  return (
    <Card>
      <div className="flex items-center justify-between">
        <CardTitle>Agent activity</CardTitle>
        {pill}
      </div>
      <div
        ref={box}
        onScroll={(e) => {
          const el = e.currentTarget;
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
        }}
        className="mt-3.5 max-h-[360px] overflow-y-auto"
        role="log"
        aria-live="polite"
        aria-label="Agent activity"
        tabIndex={0}
      >
        {lines.length === 0 ? <p className="m-0 text-[13px] text-muted">{state === "ended" ? "No activity was recorded." : "Waiting for the first event ..."}</p> : null}
        <ol className="m-0 flex list-none flex-col gap-2.5 p-0">
          {lines.map((l) => (
            <li key={l.seq} className="flex gap-3.5 text-[13px] leading-normal">
              <span className="shrink-0 font-mono text-faint">{clock(l.at)}</span>
              <span className={TONE[l.tone]}>{l.text}</span>
            </li>
          ))}
        </ol>
      </div>
    </Card>
  );
}

function BrowserCard({ run, active }: { run: Run; active: boolean }) {
  return (
    <Card>
      <h2 className="sr-only">Agent browser</h2>
      <LiveBrowser
        liveKey={`run-${run.id}`}
        active={active}
        interactive={Boolean(run.human)}
        fallbackSrc={!active && run.has_screenshot ? api.screenshotUrl(run.id, run.finished_at ?? "") : null}
      />
    </Card>
  );
}

function FinishedCard({ run }: { run: Run }) {
  const v = runStatusView(run.status, run.stopped_reason);
  const bad = v.tone === "danger";
  return (
    <Card padding="md" className={bad ? "border-danger-line" : undefined}>
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <Pill tone={v.tone} icon={v.icon}>{v.label}</Pill>
          <span className="text-sm text-muted">
            {run.counters.cases} test cases from {run.counters.pages_done} pages
            {run.stopped_reason?.startsWith("error") ? ` · ${run.stopped_reason}` : ""}
          </span>
        </div>
        <div className="flex flex-wrap gap-2.5">
          <Button asChild>
            <a href={api.exportUrl(run.id)} download>
              <Download aria-hidden="true" />
              Export CSV
            </a>
          </Button>
          <Button variant="primary" asChild>
            <Link to={`/runs/${run.id}/cases`}>
              <ListChecks aria-hidden="true" />
              Open the test plan
            </Link>
          </Button>
        </div>
      </div>
    </Card>
  );
}

export function LiveRunPage() {
  const { runId = "" } = useParams();
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["run", runId],
    queryFn: () => api.run(runId),
    refetchInterval: (query) => (isActive(query.state.data?.status) ? 5_000 : false),
  });
  const run = q.data;
  const active = isActive(run?.status);
  const events = useRunEvents(runId, Boolean(run));
  const now = useNow(active || Boolean(run?.human));
  const stop = useMutation({ mutationFn: () => api.stop(runId), onSuccess: () => qc.invalidateQueries({ queryKey: ["run", runId] }) });
  const v = run ? runStatusView(run.status, run.stopped_reason) : null;

  useHeader(
    [{ label: "Explore a site", to: "/explore" }, { label: `Run ${shortId(runId)}` }],
    v ? <Pill tone={v.tone} icon={v.icon}>{v.label}</Pill> : null,
    [v?.label],
    run?.host,
  );

  if (q.isLoading) return <Spinner label="Loading the run" />;
  if (q.isError || !run) return <ErrorState error={q.error ?? new Error("Run not found")} onRetry={() => q.refetch()} />;

  const started = run.started_at ? `started ${hm(run.started_at)}` : "waiting for the worker";
  return (
    <>
      <PageHeader
        title={`Exploring ${run.host}`}
        subtitle={`Run ${shortId(run.id)} · ${started} · ${run.environment ?? "staging"}`}
        actions={
          active ? (
            <Button variant="danger" onClick={() => stop.mutate()} loading={stop.isPending} disabled={run.stop_requested || run.status === "stopping"}>
              <X aria-hidden="true" />
              {run.stop_requested || run.status === "stopping" ? "Stopping after this page ..." : "Stop run"}
            </Button>
          ) : null
        }
      />
      {stop.isError ? <ErrorState error={stop.error} /> : null}
      {run.status === "queued" ? (
        <Card padding="md" role="status">
          <Spinner label="Queued: this run starts in a few seconds, as soon as a browser is free." />
        </Card>
      ) : null}
      <ProgressCard run={run} now={now} />
      {run.human ? <HumanBanner run={run} now={now} /> : null}
      {run.human ? <BrowserCard run={run} active={active} /> : null}
      {!active ? <FinishedCard run={run} /> : null}
      {run.login_wall ? <LoginWallNote /> : null}
      <div className="flex flex-wrap items-start gap-4">
        <div className="min-w-0 flex-[1_1_380px]">
          <PagesCard runId={run.id} active={active} />
        </div>
        <div className="flex min-w-0 flex-[1.4_1_480px] flex-col gap-4">
          <ActivityCard lines={events.lines} state={events.state} />
          {!run.human ? <BrowserCard run={run} active={active} /> : null}
        </div>
      </div>
    </>
  );
}
