import { useQuery } from "@tanstack/react-query";
import { Check, Compass, Plus, ShieldCheck } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link } from "react-router";
import { useHeader } from "@/app/header-context";
import { Button } from "@/components/ui/button";
import { Card, CardTitle } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import { Pill, type Tone } from "@/components/ui/pill";
import { EmptyState, ErrorState, Skeleton } from "@/components/ui/states";
import { api, type Run, type RunListItem } from "@/lib/api";
import { dayTime, isActive, runStatusView, shortId, SOURCES } from "@/lib/format";

type Stage = { title: string; text: string; status: { label: string; tone: Tone }; state: "done" | "current" | "later" };

function stages(run: Run | null): Stage[] {
  const c = run?.counters;
  const explore: Stage = !run
    ? { title: "Explore and generate", text: "Agent walks the site and writes test cases per page.", status: { label: "Not started", tone: "neutral" }, state: "current" }
    : isActive(run.status)
      ? { title: "Explore and generate", text: "Agent walks the site and writes test cases per page.", status: { label: "In progress", tone: "info" }, state: "current" }
      : { title: "Explore and generate", text: "Agent walks the site and writes test cases per page.", status: { label: "Done", tone: "ok" }, state: "done" };
  const planText = "Untick the tests you do not want. Nothing to approve.";
  const ready = Boolean(run && !isActive(run.status) && c?.in_plan);
  const plan: Stage = ready
    ? { title: "Test plan", text: planText, status: { label: `${c!.in_plan} tests`, tone: "ok" }, state: "done" }
    : { title: "Test plan", text: planText, status: { label: "Waiting", tone: "neutral" }, state: "later" };
  return [
    explore,
    plan,
    { title: "Execute", text: "Runs the plan on staging; every pass is proven on the real page.", status: { label: ready ? "Ready to run" : "After exploring", tone: ready ? "info" : "neutral" }, state: ready ? "current" : "later" },
    { title: "Report", text: "Pass / fail with evidence per test case.", status: { label: "Next phase", tone: "neutral" }, state: "later" },
  ];
}

function Pipeline({ run }: { run: Run | null }) {
  return (
    <Card padding="lg">
      <h2 className="sr-only">Pipeline</h2>
      <ol className="m-0 flex list-none flex-wrap gap-6 p-0">
        {stages(run).map((s, i) => (
          <li key={s.title} className="flex flex-[1_1_200px] items-start gap-3">
            <div
              className={
                s.state === "done"
                  ? "flex size-8 shrink-0 items-center justify-center rounded-full bg-ok-bg text-ok-fg"
                  : s.state === "current"
                    ? "flex size-8 shrink-0 items-center justify-center rounded-full bg-ink text-white"
                    : "flex size-8 shrink-0 items-center justify-center rounded-full bg-track text-faint"
              }
              aria-hidden="true"
            >
              {s.state === "done" ? <Check className="size-4" strokeWidth={1.8} /> : <span className="text-[13px] font-bold">{i + 1}</span>}
            </div>
            <div className="flex flex-col gap-1">
              <div className="font-[650]">{s.title}</div>
              <div className="text-[13px] text-muted">{s.text}</div>
              <div>
                <Pill tone={s.status.tone}>{s.status.label}</Pill>
              </div>
            </div>
          </li>
        ))}
      </ol>
    </Card>
  );
}

function Kpi({ label, value, foot }: { label: string; value: ReactNode; foot: ReactNode }) {
  return (
    <Card padding="sm">
      <div className="text-[13px] font-medium text-muted">{label}</div>
      <div className="mt-1.5 text-[32px] font-bold tracking-[-0.02em]">{value}</div>
      <div className="mt-2">{foot}</div>
    </Card>
  );
}

function Kpis({ run }: { run: Run }) {
  const c = run.counters;
  const pagesFoot = isActive(run.status) ? (
    <span className="text-[13px] text-muted">exploring now</span>
  ) : run.stopped_reason === "finished" ? (
    <Pill tone="ok" icon={Check}>All found pages done</Pill>
  ) : (
    <span className="text-[13px] text-muted">{runStatusView(run.status, run.stopped_reason).label}</span>
  );
  const pagesWithCases = Object.entries(c.pages_by_status).find(([k]) => k === "generated")?.[1] ?? 0;
  return (
    <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">
      <Kpi label="Pages explored" value={c.pages_done} foot={pagesFoot} />
      <Kpi label="Test cases generated" value={c.cases} foot={<span className="text-[13px] text-muted">across {pagesWithCases} pages</span>} />
      <Kpi
        label="Tests in the plan"
        value={c.in_plan}
        foot={<span className="text-[13px] text-muted">{c.guessed > 0 ? `${c.guessed} with a guessed result, settled by the first run` : "every expected result was seen on the page"}</span>}
      />
      <Kpi
        label="Human handoffs"
        value={c.human_handoffs ?? "—"}
        foot={
          <span className="text-[13px] text-muted">
            {c.human_handoffs === null ? "not recorded for runs started from the CLI" : c.human_handoffs === 0 ? "no OTP or captcha stops" : "OTP, captcha or bot-check stops"}
          </span>
        }
      />
    </div>
  );
}

function RecentRuns({ runs, onMore, canMore }: { runs: RunListItem[]; onMore: () => void; canMore: boolean }) {
  return (
    <Card padding="sm">
      <div className="mb-2 flex items-center justify-between">
        <CardTitle>Recent runs</CardTitle>
        {canMore ? (
          <Button variant="ghost" onClick={onMore}>
            Show more
          </Button>
        ) : null}
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[620px] border-collapse text-sm">
          <thead>
            <tr className="text-left text-xs tracking-[0.04em] text-faint uppercase">
              {["Run", "Target", "Status", "Pages", "Cases", "In plan", "Started"].map((h) => (
                <th key={h} scope="col" className="px-3 py-2 font-semibold">
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {runs.map((r) => {
              const v = runStatusView(r.status, r.stopped_reason);
              const to = isActive(r.status) ? `/runs/${r.id}` : `/runs/${r.id}/cases`;
              return (
                <tr key={r.id} className="border-t border-line">
                  <td className="px-3 py-1">
                    <Link to={to} className="inline-flex min-h-11 items-center font-semibold text-ink underline-offset-2 hover:underline">
                      {shortId(r.id)}
                    </Link>
                  </td>
                  <td className="px-3 py-1 text-muted">{r.host}</td>
                  <td className="px-3 py-1">
                    <Pill tone={v.tone} icon={v.icon}>{v.label}</Pill>
                  </td>
                  <td className="px-3 py-1">{r.pages_done}</td>
                  <td className="px-3 py-1">{r.cases}</td>
                  <td className="px-3 py-1">{r.in_plan}</td>
                  <td className="px-3 py-1 text-muted">{dayTime(r.created_at)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function SourceBreakdown({ run }: { run: Run }) {
  const by = run.counters.by_source;
  const total = Object.values(by).reduce((a, b) => a + b, 0);
  const rows = SOURCES.filter((s) => (by[s.key] ?? 0) > 0);
  return (
    <Card>
      <CardTitle>Where the expected results come from</CardTitle>
      <p className="mt-1.5 mb-4 text-[13px] text-muted">The agent never invents business rules. Anything it could not see on the page is marked as a guess, and the first run checks it on the real site.</p>
      {total === 0 ? (
        <p className="m-0 text-[13px] text-muted">No test cases in the latest run yet.</p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-3.5 p-0">
          {rows.map((s) => {
            const n = by[s.key] ?? 0;
            const pct = Math.round((n / total) * 100);
            return (
              <li key={s.key} className="flex flex-col gap-1.5">
                <div className="flex justify-between text-[13px]">
                  <span className="font-semibold">
                    {s.key} <span className="font-normal text-faint">- {s.label}</span>
                  </span>
                  <span className="font-[650]">
                    {n} <span className="sr-only">({pct}%)</span>
                  </span>
                </div>
                <div className="h-2 rounded-full bg-track" aria-hidden="true">
                  <div className={`h-2 rounded-full ${s.bar}`} style={{ width: `${pct}%` }} />
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}

export function OverviewPage() {
  const [recent, setRecent] = useState(5);
  const q = useQuery({ queryKey: ["overview", recent], queryFn: () => api.overview(recent), refetchInterval: 15_000 });
  const run = q.data?.latest_run ?? null;
  useHeader([{ label: "Overview" }], <Pill tone="info" icon={ShieldCheck}>Staging</Pill>);

  return (
    <>
      <PageHeader
        title="Overview"
        subtitle={run ? `Everything the agent has explored and generated for ${run.host}.` : "Everything the agent explores and generates shows up here."}
        actions={
          <Button variant="primary" asChild>
            <Link to="/explore">
              <Plus aria-hidden="true" />
              New exploration
            </Link>
          </Button>
        }
      />
      {q.isError ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : null}
      {q.isLoading ? (
        <>
          <Skeleton className="h-28" />
          <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">
            {[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-32" />)}
          </div>
          <Skeleton className="h-60" />
        </>
      ) : null}
      {q.data && !run ? (
        <>
          <Pipeline run={null} />
          <Card>
            <EmptyState
              icon={Compass}
              title="No runs yet"
              action={
                <Button variant="primary" asChild>
                  <Link to="/explore">Explore a site</Link>
                </Button>
              }
            >
              Give the agent a staging URL and a test account. It explores the site page by page and writes a test plan you can run.
            </EmptyState>
          </Card>
        </>
      ) : null}
      {run && q.data ? (
        <>
          <Pipeline run={run} />
          <Kpis run={run} />
          <div className="flex flex-wrap items-start gap-4">
            <div className="min-w-0 flex-[2_1_640px]">
              <RecentRuns runs={q.data.recent_runs} canMore={q.data.recent_runs.length >= recent} onMore={() => setRecent((n) => n + 10)} />
            </div>
            <div className="min-w-0 flex-[1_1_340px]">
              <SourceBreakdown run={run} />
            </div>
          </div>
        </>
      ) : null}
    </>
  );
}
