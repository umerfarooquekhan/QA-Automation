import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban, Check, CircleCheck, CircleX, Download, FileText, Film, ListChecks, Pencil, Play, RotateCcw, User, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router";
import { useHeader } from "@/app/header-context";
import { useProject } from "@/app/useProject";
import { LiveBrowser } from "@/components/LiveBrowser";
import { RunTestsDialog } from "@/components/RunTestsDialog";
import { Button } from "@/components/ui/button";
import { Card, CardTitle } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import { Pill, type Tone } from "@/components/ui/pill";
import { Progress } from "@/components/ui/progress";
import { EmptyState, ErrorState, Skeleton, Spinner } from "@/components/ui/states";
import { api, type ExecResult, type Execution } from "@/lib/api";
import { cn } from "@/lib/cn";
import { clock, dayTime, duration, HUMAN_KIND, isActive, pathOf, runStatusView, shortId } from "@/lib/format";
import { useExecutionEvents, useNow } from "@/lib/hooks";
import { useHumanAlert } from "@/lib/useHumanAlert";

const RESULT_VIEW: Record<string, { label: string; tone: Tone; icon: typeof Check }> = {
  passed: { label: "Passed", tone: "ok", icon: CircleCheck },
  failed: { label: "Failed", tone: "danger", icon: CircleX },
  // The run could not prove the expected result either way. Like TestSprite this counts as a failure;
  // the reason says it was not confirmed, and the evidence shows what really happened.
  needs_review: { label: "Failed · not confirmed", tone: "danger", icon: CircleX },
  error: { label: "Could not run", tone: "neutral", icon: Ban },
  blocked: { label: "Could not run", tone: "neutral", icon: User },
};
const COUNT_GROUPS: { label: string; tone: Tone; icon: typeof Check; keys: string[] }[] = [
  { label: "passed", tone: "ok", icon: CircleCheck, keys: ["passed"] },
  { label: "failed", tone: "danger", icon: CircleX, keys: ["failed", "needs_review"] },
  { label: "could not run", tone: "neutral", icon: Ban, keys: ["error", "blocked"] },
];
const MODE_LABEL: Record<string, string> = { ai: "AI learned it", replay: "Replay (no AI)", healed: "Healed" };

export function ResultPill({ status }: { status: string }) {
  const v = RESULT_VIEW[status] ?? RESULT_VIEW.error;
  return <Pill tone={v.tone} icon={v.icon}>{v.label}</Pill>;
}

function CountPills({ counts }: { counts: Record<string, number> }) {
  return (
    <div className="flex flex-wrap gap-1.5">
      {COUNT_GROUPS.map((g) => {
        const n = g.keys.reduce((sum, k) => sum + (counts[k] ?? 0), 0);
        return n ? <Pill key={g.label} tone={g.tone} icon={g.icon}>{n} {g.label}</Pill> : null;
      })}
    </div>
  );
}

/* ------------------------------------------------------------------ list */
export function ExecutionListPage() {
  useHeader([{ label: "Execution" }]);
  const project = useProject();
  const latest = useQuery({ queryKey: ["run", project.latestRunId], queryFn: () => api.run(project.latestRunId!), enabled: Boolean(project.latestRunId) });
  const list = useQuery({ queryKey: ["executions"], queryFn: () => api.executions(30), refetchInterval: 10_000 });
  const inPlan = latest.data?.counters.in_plan ?? 0;

  return (
    <>
      <PageHeader
        title="Execution"
        subtitle="Run the test plan on the staging site. Every pass is proven by checks on the real page."
        actions={
          latest.data ? (
            <RunTestsDialog runId={latest.data.id} scope="plan" count={inPlan}
              trigger={<Button variant="primary" disabled={!inPlan || isActive(latest.data.status)} title={`Runs the test plan of ${latest.data.host}`}><Play aria-hidden="true" />Run all ({inPlan}) on {latest.data.host}</Button>} />
          ) : null
        }
      />
      {latest.data && !inPlan ? (
        <Card padding="sm" role="status">
          <div className="flex flex-wrap items-center justify-between gap-3 text-[13px] text-muted">
            <span>The test plan of {latest.data.host} is empty.</span>
            <Button variant="ghost" asChild><Link to={`/runs/${latest.data.id}/cases`}>Open the test plan</Link></Button>
          </div>
        </Card>
      ) : null}
      {project.isError || latest.isError ? <ErrorState error={latest.error ?? new Error("The latest test plan could not be loaded.")} onRetry={() => latest.refetch()} /> : null}
      {list.isError ? <ErrorState error={list.error} onRetry={() => list.refetch()} /> : null}
      {list.isLoading ? <Skeleton className="h-48" /> : null}
      {list.data && list.data.length === 0 ? (
        <Card><EmptyState icon={Play} title="No executions yet">Run the test plan to see pass / fail with evidence.</EmptyState></Card>
      ) : null}
      {list.data && list.data.length ? (
        <Card padding="sm">
          <CardTitle className="mb-2">Recent executions</CardTitle>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[640px] border-collapse text-sm">
              <thead>
                <tr className="text-left text-xs tracking-[0.04em] text-faint uppercase">
                  {["Execution", "Target", "Status", "Results", "Tests", "Started"].map((h) => <th key={h} scope="col" className="px-3 py-2 font-semibold">{h}</th>)}
                </tr>
              </thead>
              <tbody>
                {list.data.map((e) => {
                  const v = runStatusView(e.status, e.stopped_reason);
                  return (
                    <tr key={e.id} className="border-t border-line">
                      <td className="px-3 py-1"><Link to={`/executions/${e.id}`} className="inline-flex min-h-11 items-center font-semibold text-ink hover:underline">{shortId(e.id)}</Link></td>
                      <td className="px-3 py-1 text-muted">{e.host}</td>
                      <td className="px-3 py-1"><Pill tone={v.tone} icon={v.icon}>{v.label}</Pill></td>
                      <td className="px-3 py-1"><CountPills counts={e.counts} /></td>
                      <td className="px-3 py-1">{e.done}/{e.total}</td>
                      <td className="px-3 py-1 text-muted">{dayTime(e.created_at)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Card>
      ) : null}
    </>
  );
}

/* ------------------------------------------------------------------ detail */
function HumanStepCard({ ex }: { ex: Execution }) {
  const qc = useQueryClient();
  const done = () => qc.invalidateQueries({ queryKey: ["execution", ex.id] });
  const cont = useMutation({ mutationFn: () => api.execHumanContinue(ex.id), onSuccess: done });
  const skip = useMutation({ mutationFn: () => api.execHumanSkip(ex.id), onSuccess: done });
  const h = ex.human!;
  useHumanAlert(`${ex.id}-${h.since ?? ""}`, `${HUMAN_KIND[h.kind] ?? h.kind} on ${pathOf(h.url)}: complete it in the live browser.`);
  return (
    <Card tone="warn" role="alert">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="text-base font-bold text-warn-fg">Your help is needed: {HUMAN_KIND[h.kind] ?? h.kind}</div>
          <div className="mt-1 text-sm text-banner-fg">The page <span className="font-[650]">{pathOf(h.url)}</span> needs a person. Complete it in the live browser below (click and type in the picture); the test continues by itself when the page moves on.</div>
        </div>
        <div className="flex flex-wrap gap-2.5">
          <Button variant="primary" loading={cont.isPending} onClick={() => cont.mutate()}><Check aria-hidden="true" />I have done it, continue</Button>
          <Button loading={skip.isPending} onClick={() => skip.mutate()}>Skip</Button>
        </div>
      </div>
      {cont.isError || skip.isError ? <div className="mt-3"><ErrorState error={cont.error ?? skip.error} /></div> : null}
      <div className="mt-4"><LiveBrowser liveKey={h.live_key ?? `exec-${ex.id}-0`} active interactive /></div>
    </Card>
  );
}

function ResultDetail({ r, runId }: { r: ExecResult; runId: string }) {
  const good = r.status === "passed";
  return (
    <Card padding="lg" aria-labelledby="res-title">
      <div className="text-xs font-[650] text-faint">{r.case_id}</div>
      <h2 id="res-title" className="m-0 mt-1 text-[17px] font-[650]">{r.title}</h2>
      <div className="mt-3 flex flex-wrap gap-1.5">
        <ResultPill status={r.status} />
        <Pill>{MODE_LABEL[r.mode] ?? r.mode}</Pill>
        <Pill>{Math.round(r.duration_s)}s</Pill>
        <Pill>AI calls: {r.llm_calls}</Pill>
      </div>
      <div className={cn("mt-4 rounded-[var(--radius-control)] border px-3.5 py-3 text-[13px]", good ? "border-ok-bg bg-ok-bg/50 text-ok-fg" : "border-banner-line bg-banner-bg text-banner-fg")}>
        {r.reason}
      </div>
      {!good ? (
        <div className="mt-3 flex flex-wrap items-center gap-2.5">
          <Button asChild><Link to={`/runs/${runId}/cases?case=${r.case_uid}`}><Pencil aria-hidden="true" />Edit test</Link></Button>
          <RunTestsDialog runId={runId} scope="selected" caseUids={[r.case_uid]} count={1}
            trigger={<Button variant="ghost"><RotateCcw aria-hidden="true" />Run again</Button>} />
          <span className="text-xs text-muted">If the app is right and the test is wrong, correct the expected result and run it again.</span>
        </div>
      ) : null}
      <dl className="m-0 mt-4 grid gap-3 text-[13px]">
        <div><dt className="text-xs font-[650] tracking-[0.04em] text-faint uppercase">Expected</dt><dd className="m-0 mt-1">{r.expected}</dd></div>
        {r.actual ? <div><dt className="text-xs font-[650] tracking-[0.04em] text-faint uppercase">What the app did</dt><dd className="m-0 mt-1">{r.actual}</dd></div> : null}
      </dl>
      {r.checks.length ? (
        <div className="mt-4">
          <h3 className="m-0 mb-2 text-xs font-[650] tracking-[0.04em] text-faint uppercase">Checks on the real page</h3>
          <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
            {r.checks.map((c, i) => (
              <li key={i} className="flex items-start gap-2 text-[13px]">
                {c.passed ? <CircleCheck className="mt-0.5 size-4 shrink-0 text-ok-fg" aria-label="passed" /> : <CircleX className="mt-0.5 size-4 shrink-0 text-danger-fg" aria-label="failed" />}
                <span>{c.text}{!c.passed ? <span className="text-muted"> - found: {c.actual}</span> : null}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {r.steps.length ? (
        <div className="mt-4">
          <h3 className="m-0 mb-2 text-xs font-[650] tracking-[0.04em] text-faint uppercase">Steps performed</h3>
          <ol className="m-0 flex list-none flex-col gap-2 p-0">
            {r.steps.map((s, i) => (
              <li key={i} className="flex items-start gap-2.5 text-[13px]">
                <span className="w-4 shrink-0 font-[650] text-faint">{i + 1}</span>
                <span className="flex-1">
                  {s.text}
                  {!s.ok ? <span className="block text-danger-fg">{s.error}</span> : null}
                </span>
                {s.screenshot ? <a href={s.screenshot} target="_blank" rel="noreferrer" className="shrink-0"><img src={s.screenshot} alt={`Screenshot after step ${i + 1}`} className="h-12 rounded border border-line" /></a> : null}
              </li>
            ))}
          </ol>
        </div>
      ) : null}
      {r.final_screenshot ? (
        <figure className="m-0 mt-4">
          <figcaption className="mb-2 text-xs font-[650] tracking-[0.04em] text-faint uppercase">Final page</figcaption>
          <a href={r.final_screenshot} target="_blank" rel="noreferrer"><img src={r.final_screenshot} alt="Final page of this test" className="block max-h-80 w-full rounded-[var(--radius-control)] border border-line object-cover object-top" /></a>
        </figure>
      ) : null}
      {r.evidence_deleted ? <p className="m-0 text-[13px] text-muted">The video, trace and screenshots of this test were deleted after the storage period. The result and its checks are kept.</p> : null}
      {r.video ? (
        <div className="mt-4">
          <div className="mb-2 flex items-center gap-1.5 text-xs font-[650] tracking-[0.04em] text-faint uppercase"><Film className="size-3.5" aria-hidden="true" />Video</div>
          <video src={r.video} controls preload="metadata" className="block w-full rounded-[var(--radius-control)] border border-line" />
        </div>
      ) : null}
      {r.trace ? (
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <Button asChild><a href={r.trace} download><Download aria-hidden="true" />Playwright trace</a></Button>
          <span className="text-xs text-muted">Open with <code className="font-mono">npx playwright show-trace trace.zip</code> or trace.playwright.dev</span>
        </div>
      ) : null}
    </Card>
  );
}

export function ExecutionDetailPage() {
  const { executionId = "" } = useParams();
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["execution", executionId],
    queryFn: () => api.execution(executionId),
    refetchInterval: (query) => (isActive(query.state.data?.status) ? 4000 : false),
  });
  const ex = q.data;
  const active = isActive(ex?.status);
  const results = useQuery({ queryKey: ["exec-results", executionId], queryFn: () => api.executionResults(executionId), refetchInterval: active ? 6000 : false });
  const events = useExecutionEvents(executionId, Boolean(ex));
  const now = useNow(active);
  const [selected, setSelected] = useState<string | null>(null);
  useEffect(() => setSelected(null), [executionId]); // another test run: its own first result, not the old selection
  const stop = useMutation({ mutationFn: () => api.stopExecution(executionId), onSuccess: () => qc.invalidateQueries({ queryKey: ["execution", executionId] }) });
  const v = ex ? runStatusView(ex.status, ex.stopped_reason) : null;
  useHeader([{ label: "Execution", to: "/execution" }, { label: `Execution ${shortId(executionId)}` }], v ? <Pill tone={v.tone} icon={v.icon}>{v.label}</Pill> : null, [v?.label], ex?.host);

  const items = results.data ?? [];
  useEffect(() => {
    if (!selected && items.length) setSelected((items.find((r) => r.status !== "passed") ?? items[0]).case_uid);
  }, [items, selected]);

  if (q.isLoading) return <Spinner label="Loading the execution" />;
  if (q.isError || !ex) return <ErrorState error={q.error ?? new Error("Execution not found")} onRetry={() => q.refetch()} />;
  const elapsed = ex.started_at ? ((ex.finished_at ? new Date(ex.finished_at).getTime() : now) - new Date(ex.started_at).getTime()) / 1000 : 0;
  const sel = items.find((r) => r.case_uid === selected) ?? null;

  return (
    <>
      <PageHeader
        title="Test execution"
        subtitle={`${ex.host} · execution ${shortId(ex.id)} · ${ex.total} test cases${ex.rerecord ? " · learning again" : ""}`}
        actions={active ? (
          <Button variant="danger" onClick={() => stop.mutate()} loading={stop.isPending} disabled={ex.stop_requested}>
            <X aria-hidden="true" />{ex.stop_requested ? "Stopping after the current tests ..." : "Stop"}
          </Button>
        ) : (
          <>
            <Button asChild><Link to={`/runs/${ex.run_id}/cases`}><ListChecks aria-hidden="true" />Test plan</Link></Button>
            <Button asChild><a href={api.reportPdfUrl(ex.id)} download><Download aria-hidden="true" />Download PDF</a></Button>
            <Button asChild variant="primary"><Link to={`/reports/${ex.id}`}><FileText aria-hidden="true" />Open the report</Link></Button>
          </>
        )}
      />
      <Card padding="lg">
        <div className="flex flex-wrap items-center gap-7">
          <div className="min-w-0 flex-[2_1_360px]">
            <div className="mb-2 flex justify-between text-[13px]"><span className="font-[650]">{ex.done} of {ex.total} tests done</span><span className="text-muted">{ex.started_at ? duration(elapsed) : "waiting for the worker"}</span></div>
            <Progress value={ex.done} max={ex.total} label="Tests done" />
          </div>
          <CountPills counts={ex.counts} />
        </div>
      </Card>
      {stop.isError ? <ErrorState error={stop.error} /> : null}
      {ex.status === "queued" ? <Card padding="md" role="status"><Spinner label="Queued: it starts in a few seconds, as soon as a browser is free." /></Card> : null}
      {ex.human ? <HumanStepCard ex={ex} /> : null}
      {active && !ex.human ? (
        <Card>
          <CardTitle>Live browsers</CardTitle>
          <div className="mt-3 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {Array.from({ length: Math.min(ex.workers, Math.max(1, ex.total)) }, (_, slot) => (
              <LiveBrowser key={slot} liveKey={`exec-${ex.id}-${slot}`} active interactive={false} compact
                label={`Browser ${slot + 1}${ex.current[String(slot)] ? ` · ${ex.current[String(slot)]}` : " · idle"}`} />
            ))}
          </div>
        </Card>
      ) : null}
      <div className="flex flex-wrap items-start gap-4">
        <div className="min-w-0 flex-[2_1_560px]">
          <Card padding="none">
            <div className="px-5 pt-4 pb-2"><CardTitle>Results</CardTitle></div>
            {results.isLoading ? <div className="p-5"><Skeleton className="h-40" /></div> : null}
            {!results.isLoading && !items.length ? <EmptyState icon={Play} title={active ? "The first results arrive in a moment" : "No results"} /> : null}
            {items.length ? (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[560px] border-collapse text-sm">
                  <caption className="sr-only">Results. Select a test to see its evidence.</caption>
                  <thead>
                    <tr className="bg-surface-muted text-left text-xs tracking-[0.04em] text-faint uppercase">
                      {["Test", "Result", "How", "Time"].map((h) => <th key={h} scope="col" className="px-3 py-2.5 font-semibold">{h}</th>)}
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((r) => (
                      <tr key={r.case_uid} className={cn("border-t border-line", r.case_uid === selected && "bg-track")}>
                        <td className="px-3 py-1">
                          <button type="button" onClick={() => setSelected(r.case_uid)} aria-current={r.case_uid === selected ? "true" : undefined}
                            className="flex min-h-11 w-full cursor-pointer flex-col justify-center border-0 bg-transparent py-1.5 text-left text-sm text-ink [&:hover>span:first-child]:underline">
                            <span className="font-semibold">{r.case_id}</span>
                            <span className="text-xs text-muted">{r.title}</span>
                          </button>
                        </td>
                        <td className="px-3 py-1"><ResultPill status={r.status} /></td>
                        <td className="px-3 py-1 text-muted">{MODE_LABEL[r.mode] ?? r.mode}</td>
                        <td className="px-3 py-1 text-muted">{Math.round(r.duration_s)}s</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
          </Card>
          <Card className="mt-4">
            <CardTitle>Activity</CardTitle>
            <ol className="m-0 mt-3 flex max-h-[260px] list-none flex-col gap-2 overflow-y-auto p-0" aria-live="polite">
              {events.lines.map((l) => (
                <li key={l.seq} className="flex gap-3.5 text-[13px]">
                  <span className="shrink-0 font-mono text-faint">{clock(l.at)}</span>
                  <span className={l.tone === "ok" ? "font-semibold text-ok-fg" : l.tone === "danger" ? "font-semibold text-danger-fg" : l.tone === "warn" ? "font-semibold text-warn-fg" : "text-muted"}>{l.text}</span>
                </li>
              ))}
            </ol>
          </Card>
        </div>
        <aside className="min-w-0 flex-[1_1_420px]" aria-label="Result details">
          {sel ? <ResultDetail r={sel} runId={ex.run_id} /> : <Card padding="lg"><p className="m-0 text-[13px] text-muted">Select a test to see its evidence.</p></Card>}
        </aside>
      </div>
    </>
  );
}
