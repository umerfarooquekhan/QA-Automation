import { useQuery } from "@tanstack/react-query";
import { Ban, ChevronDown, CircleCheck, CircleHelp, CircleX, Download, FileText, Film, ListChecks, Pencil, Play, RotateCcw, type LucideIcon } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useParams } from "react-router";
import { useHeader } from "@/app/header-context";
import { RunTestsDialog } from "@/components/RunTestsDialog";
import { Button } from "@/components/ui/button";
import { Card, CardTitle } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import { Pill } from "@/components/ui/pill";
import { EmptyState, ErrorState, Skeleton, Spinner } from "@/components/ui/states";
import { api, type Cause, type Outcome, type Report, type ReportTest } from "@/lib/api";
import { cn } from "@/lib/cn";
import { dayTime, isActive, shortId } from "@/lib/format";

/* Colours differ in lightness as well as hue, and every status also has its own icon. */
const OUT: Record<Outcome, { label: string; hint: string; color: string; text: string; icon: LucideIcon }> = {
  passed: { label: "Passed", hint: "Proven by a check", color: "#16794a", text: "text-ok-fg", icon: CircleCheck },
  failed: { label: "Failed", hint: "The app did something else", color: "#c2410c", text: "text-danger-fg", icon: CircleX },
  not_confirmed: { label: "Not confirmed", hint: "A person should look", color: "#e0a526", text: "text-warn-fg", icon: CircleHelp },
  not_run: { label: "Could not run", hint: "Stopped before the steps", color: "#a8a69f", text: "text-neutral-fg", icon: Ban },
};
const ORDER: Outcome[] = ["passed", "failed", "not_confirmed", "not_run"];
const CAUSE: Record<Cause, { label: string; text: string; tone: string }> = {
  app: { label: "Fix in the app", text: "The app did something different from the expected result, and the evidence shows it.", tone: "text-danger-fg" },
  test: { label: "Fix the test", text: "The test asked for data or a result the app does not have. Edit the test and run it again.", tone: "text-warn-fg" },
  setup: { label: "Fix the setup", text: "A sign-in, a password step or a person's step stopped the test before its steps.", tone: "text-neutral-fg" },
  unclear: { label: "A person should look", text: "The evidence does not show it clearly either way: watch the video.", tone: "text-muted" },
};
type Filter = { outcome?: Outcome; cause?: Cause; page?: string };

function seconds(s: number | null) {
  if (s == null) return "-";
  return s >= 60 ? `${Math.floor(s / 60)} min ${String(Math.round(s % 60)).padStart(2, "0")} s` : `${Math.round(s)} s`;
}

function Bar({ counts, className }: { counts: Record<Outcome, number>; className?: string }) {
  const label = ORDER.map((k) => `${counts[k]} ${OUT[k].label.toLowerCase()}`).join(", ");
  return (
    <div role="img" aria-label={label} className={cn("flex overflow-hidden rounded-full bg-track", className)} style={{ gap: 2 }}>
      {ORDER.filter((k) => counts[k]).map((k) => <div key={k} style={{ flex: counts[k], background: OUT[k].color }} />)}
    </div>
  );
}

function OutcomeMark({ outcome, size = "md" }: { outcome: Outcome; size?: "sm" | "md" }) {
  const o = OUT[outcome];
  const Icon = o.icon;
  return (
    <span className={cn("inline-flex shrink-0 items-center justify-center rounded-[8px] text-white", size === "sm" ? "size-6" : "size-8")}
      style={{ background: o.color }}>
      <Icon className={size === "sm" ? "size-3.5" : "size-[18px]"} strokeWidth={2.2} aria-hidden="true" />
    </span>
  );
}

function Summary({ r }: { r: Report }) {
  const notPassed = r.total - r.counts.passed;
  return (
    <Card padding="lg" aria-label="Summary">
      <div className="flex flex-wrap items-end justify-between gap-6">
        <div className="max-w-[720px]">
          <div className="text-xs font-[650] tracking-[0.08em] text-faint uppercase">{r.host} · execution {shortId(r.execution_id)}</div>
          <h2 className="m-0 mt-2 text-[40px] leading-[1.05] font-bold tracking-[-0.02em] max-sm:text-[30px]">{r.counts.passed} of {r.total} tests passed</h2>
          <p className="m-0 mt-2 text-base text-muted">
            {notPassed
              ? `${r.counts.failed} found something wrong, ${r.counts.not_confirmed} need a person to look and ${r.counts.not_run} could not run. `
              : "Every test passed. "}
            Every pass is backed by a check that changed because of the test's action.
          </p>
        </div>
        <div className="flex items-baseline gap-1.5">
          <span className="text-[56px] leading-none font-bold tracking-[-0.03em]">{r.pass_rate}%</span>
          <span className="text-sm text-muted">pass rate</span>
        </div>
      </div>
      <Bar counts={r.counts} className="mt-6 h-4" />
      <div className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {ORDER.map((k) => (
          <div key={k} className="flex items-start gap-3 rounded-[14px] bg-surface-muted p-3.5">
            <OutcomeMark outcome={k} />
            <div>
              <div className="text-[22px] leading-tight font-bold">{r.counts[k]} <span className="text-sm font-medium text-muted">{r.total ? Math.round((100 * r.counts[k]) / r.total) : 0}%</span></div>
              <div className="font-[650]">{OUT[k].label}</div>
              <div className="text-[13px] text-muted">{OUT[k].hint}</div>
            </div>
          </div>
        ))}
      </div>
      <dl className="m-0 mt-5 flex flex-wrap gap-x-7 gap-y-2 border-t border-line pt-4 text-[13px] text-muted">
        <div><dt className="inline font-[650] text-ink">Site </dt><dd className="m-0 inline">{r.start_url || r.host}</dd></div>
        <div><dt className="inline font-[650] text-ink">Run on </dt><dd className="m-0 inline">{dayTime(r.started_at ?? r.created_at)}</dd></div>
        <div><dt className="inline font-[650] text-ink">Took </dt><dd className="m-0 inline">{seconds(r.duration_s)}</dd></div>
        <div><dt className="inline font-[650] text-ink">Browser </dt><dd className="m-0 inline">{r.browser}</dd></div>
        {r.planned && r.planned !== r.total ? <div><dt className="inline font-[650] text-ink">Tests </dt><dd className="m-0 inline">{r.total} of {r.planned} done</dd></div> : null}
      </dl>
    </Card>
  );
}

function Causes({ r, onPick }: { r: Report; onPick: (c: Cause) => void }) {
  const notPassed = r.total - r.counts.passed;
  if (!notPassed) return null;
  return (
    <section aria-labelledby="why" className="flex flex-col gap-3">
      <div>
        <h2 id="why" className="m-0 text-[22px] font-bold tracking-[-0.02em]">Why {notPassed} {notPassed === 1 ? "test" : "tests"} did not pass</h2>
        <p className="m-0 mt-1 text-sm text-muted">Grouped by where the fix belongs.{r.causes.unclear ? ` ${r.causes.unclear} more need a person to look at the evidence.` : ""}</p>
      </div>
      <div className="grid gap-3 md:grid-cols-3">
        {(["app", "test", "setup"] as Cause[]).map((c) => (
          <Card key={c} padding="lg" className="flex flex-col gap-2">
            <span className={cn("text-xs font-bold tracking-[0.06em] uppercase", CAUSE[c].tone)}>{CAUSE[c].label}</span>
            <span className="text-[36px] leading-none font-bold">{r.causes[c]}</span>
            <p className="m-0 text-sm text-muted">{CAUSE[c].text}</p>
            {r.causes[c] ? <Button variant="ghost" className="self-start" onClick={() => onPick(c)}>Show these tests</Button> : null}
          </Card>
        ))}
      </div>
    </section>
  );
}

function Pages({ r, onPick }: { r: Report; onPick: (page: string) => void }) {
  return (
    <Card padding="lg" aria-labelledby="pages">
      <CardTitle id="pages" className="text-[18px]">Results by page</CardTitle>
      <div className="mt-3 overflow-x-auto">
        <table className="w-full min-w-[620px] border-collapse text-sm">
          <thead>
            <tr className="text-left text-xs tracking-[0.04em] text-faint uppercase">
              {["Page", "Result", "Passed", "Failed", "Not confirmed", "Could not run"].map((h) => <th key={h} scope="col" className="px-2 py-2 font-semibold">{h}</th>)}
            </tr>
          </thead>
          <tbody>
            {r.pages.map((p) => (
              <tr key={p.page} className="border-t border-line">
                <td className="px-2 py-1"><button type="button" onClick={() => onPick(p.page)} className="min-h-11 cursor-pointer border-0 bg-transparent p-0 text-left font-[650] text-ink hover:underline">{p.page}</button></td>
                <td className="w-[38%] px-2 py-1">
                  <div className="flex items-center gap-3"><Bar counts={p} className="h-2.5 flex-1" /><span className="w-14 text-xs text-muted">{p.passed} / {p.total}</span></div>
                </td>
                <td className="px-2 py-1">{p.passed}</td><td className="px-2 py-1">{p.failed}</td><td className="px-2 py-1">{p.not_confirmed}</td><td className="px-2 py-1">{p.not_run}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function Shot({ src, caption, highlight }: { src: string; caption: string; highlight?: boolean }) {
  return (
    <figure className={cn("m-0 overflow-hidden rounded-[14px] border bg-surface", highlight ? "border-2 border-danger-fg/60" : "border-line")}>
      <a href={src} target="_blank" rel="noreferrer"><img src={src} alt={caption} className="block max-h-72 w-full object-cover object-top" /></a>
      <figcaption className="px-3 py-2 text-[13px] font-[650]">{caption}</figcaption>
    </figure>
  );
}

function TestDetail({ t, runId }: { t: ReportTest; runId: string }) {
  const good = t.outcome === "passed";
  return (
    <div className="flex flex-col gap-4 border-t border-line bg-surface-muted px-4 py-5 sm:px-6">
      <div className="grid overflow-hidden rounded-[14px] border border-line md:grid-cols-2">
        <div className="bg-surface p-4"><div className="text-xs font-bold tracking-[0.08em] text-faint uppercase">Expected</div><p className="m-0 mt-1">{t.expected}</p></div>
        <div className={cn("p-4", good ? "bg-ok-bg/50" : "bg-danger-bg/40")}>
          <div className={cn("text-xs font-bold tracking-[0.08em] uppercase", good ? "text-ok-fg" : "text-danger-fg")}>{good ? "Why this is a pass" : "What happened"}</div>
          <p className="m-0 mt-1">{t.why}</p>
        </div>
      </div>
      {!good && t.cause ? (
        <div className="flex flex-wrap items-center justify-between gap-4 rounded-[14px] bg-side p-4 text-white">
          <div className="max-w-[640px]">
            <span className="inline-block rounded-full bg-white px-2.5 py-0.5 text-xs font-bold tracking-[0.04em] text-side uppercase">{CAUSE[t.cause].label}</span>
            <p className="m-0 mt-2 text-[15px]">{t.fix || CAUSE[t.cause].text}</p>
            {t.reason && t.reason !== t.why ? <p className="m-0 mt-1 text-[13px] text-side-text">{t.reason}</p> : null}
          </div>
          <div className="on-dark flex flex-wrap gap-2">
            <Button asChild><Link to={`/runs/${runId}/cases?case=${t.case_uid}`}><Pencil aria-hidden="true" />Edit the test</Link></Button>
            <RunTestsDialog runId={runId} scope="selected" caseUids={[t.case_uid]} count={1}
              trigger={<Button variant="ghost" className="text-white hover:bg-side-active"><RotateCcw aria-hidden="true" />Run again</Button>} />
          </div>
        </div>
      ) : null}
      {t.final_screenshot ? (
        <div className={cn("grid gap-3", t.before_screenshot && "md:grid-cols-2")}>
          {t.before_screenshot ? <Shot src={t.before_screenshot} caption="Before the last action" /> : null}
          <Shot src={t.final_screenshot} caption={good ? "After: the result that was proven" : "After: where the result is judged"} highlight={!good} />
        </div>
      ) : null}
      <div className="grid gap-4 md:grid-cols-2">
        {t.checks.length ? (
          <div>
            <h4 className="m-0 mb-2 text-xs font-[650] tracking-[0.04em] text-faint uppercase">What was checked</h4>
            <ul className="m-0 flex list-none flex-col gap-1.5 p-0 text-[13px]">
              {t.checks.map((c, i) => (
                <li key={i} className="flex items-start gap-2">
                  {c.passed ? <CircleCheck className="mt-0.5 size-4 shrink-0 text-ok-fg" aria-label="true" /> : <CircleX className="mt-0.5 size-4 shrink-0 text-danger-fg" aria-label="not true" />}
                  <span>{c.text}{!c.passed ? <span className="text-muted"> · found: {c.actual}</span> : null}</span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {t.steps.length ? (
          <div>
            <h4 className="m-0 mb-2 text-xs font-[650] tracking-[0.04em] text-faint uppercase">What the browser did</h4>
            <ol className="m-0 flex list-none flex-col gap-1.5 p-0 text-[13px]">
              {t.steps.map((s, i) => (
                <li key={i} className="flex gap-2"><span className="w-4 shrink-0 font-[650] text-faint">{i + 1}</span>
                  <span>{s.text}{!s.ok ? <span className="block text-danger-fg">{s.error}</span> : null}</span></li>
              ))}
            </ol>
          </div>
        ) : null}
      </div>
      {t.evidence_deleted ? <p className="m-0 text-[13px] text-muted">The video, trace and screenshots of this test were deleted after the storage period. The result and its checks are kept.</p> : null}
      {t.video || t.trace ? (
        <div className="flex flex-wrap gap-2">
          {t.video ? <Button asChild variant="ghost"><a href={t.video} target="_blank" rel="noreferrer"><Film aria-hidden="true" />Watch the video</a></Button> : null}
          {t.trace ? <Button asChild variant="ghost"><a href={t.trace} download><Download aria-hidden="true" />Step-by-step trace</a></Button> : null}
        </div>
      ) : null}
    </div>
  );
}

function Tests({ r, filter, setFilter }: { r: Report; filter: Filter; setFilter: (f: Filter) => void }) {
  const [open, setOpen] = useState<string | null>(null);
  const shown = useMemo(() => r.tests.filter((t) =>
    (!filter.outcome || t.outcome === filter.outcome) && (!filter.cause || t.cause === filter.cause) && (!filter.page || t.page === filter.page)),
  [r.tests, filter]);
  const chips: { key: string; label: string; f: Filter }[] = [
    { key: "all", label: `All ${r.total}`, f: {} },
    ...(["failed", "not_confirmed", "not_run", "passed"] as Outcome[]).map((k) => ({ key: k, label: `${OUT[k].label} ${r.counts[k]}`, f: { outcome: k } })),
  ];
  const extra = filter.cause ? CAUSE[filter.cause].label : filter.page ? `Page: ${filter.page}` : null;
  return (
    <Card padding="none" aria-labelledby="tests-title" id="tests">
      <div className="flex flex-wrap items-center justify-between gap-3 px-5 pt-5 pb-3">
        <CardTitle id="tests-title" className="text-[18px]">Every test, in plain words</CardTitle>
        <div className="flex flex-wrap gap-2" role="group" aria-label="Show">
          {chips.map((c) => {
            const on = !extra && (c.f.outcome ?? "all") === (filter.outcome ?? "all");
            return (
              <button key={c.key} type="button" aria-pressed={on} onClick={() => setFilter(c.f)}
                className={cn("min-h-10 cursor-pointer rounded-full border px-3.5 text-[13px] font-[650]", on ? "border-side bg-side text-white" : "border-line-strong bg-surface text-ink")}>
                {c.label}
              </button>
            );
          })}
          {extra ? <button type="button" aria-pressed onClick={() => setFilter({})} className="min-h-10 cursor-pointer rounded-full border border-side bg-side px-3.5 text-[13px] font-[650] text-white">{extra} · clear</button> : null}
        </div>
      </div>
      {!shown.length ? <EmptyState icon={ListChecks} title="No tests here" /> : null}
      <ul className="m-0 list-none p-0">
        {shown.map((t) => {
          const isOpen = open === t.case_uid;
          return (
            <li key={t.case_uid} className="border-t border-line">
              <button type="button" aria-expanded={isOpen} onClick={() => setOpen(isOpen ? null : t.case_uid)}
                className="grid w-full cursor-pointer grid-cols-[32px_minmax(0,1fr)_auto] items-center gap-3.5 border-0 bg-transparent px-5 py-4 text-left text-ink hover:bg-surface-muted">
                <OutcomeMark outcome={t.outcome} />
                <span className="flex min-w-0 flex-col gap-0.5">
                  <span className="font-[650]">{t.title} <span className="font-mono text-xs font-medium text-muted">{t.case_id}</span></span>
                  <span className="text-sm text-muted">{t.why}</span>
                  {t.cause && t.outcome !== "passed" ? <span className={cn("text-xs font-[650]", CAUSE[t.cause].tone)}>{CAUSE[t.cause].label}{t.fix ? `: ${t.fix}` : ""}</span> : null}
                </span>
                <span className="flex items-center gap-3 text-[13px]">
                  <span className="flex flex-col items-end">
                    <span className={cn("font-bold", OUT[t.outcome].text)}>{OUT[t.outcome].label}</span>
                    <span className="text-muted">{t.page} · {Math.round(t.duration_s)} s</span>
                  </span>
                  <ChevronDown className={cn("size-4 text-faint transition-transform", isOpen && "rotate-180")} aria-hidden="true" />
                </span>
              </button>
              {isOpen ? <TestDetail t={t} runId={r.run_id} /> : null}
            </li>
          );
        })}
      </ul>
    </Card>
  );
}

function HowItDecides() {
  const steps = [
    ["1 · Do the steps", "A real browser follows the test's steps on your site and records a video and a screenshot of every step."],
    ["2 · Compare before and after", "The page is read right before the last action and after it: new text, messages, address, tabs and downloads."],
    ["3 · Pass only with proof", "A pass needs a check that was false before the action and true after it. Without one the result is \"not confirmed\"."],
  ];
  return (
    <section aria-labelledby="how" className="rounded-[var(--radius-card)] bg-side p-6 text-white">
      <h2 id="how" className="m-0 text-lg font-bold">How pass or fail is decided</h2>
      <div className="mt-4 grid gap-5 md:grid-cols-3">
        {steps.map(([h, p]) => <div key={h}><div className="font-bold text-side-ok-fg">{h}</div><p className="m-0 mt-1 text-sm text-side-text">{p}</p></div>)}
      </div>
    </section>
  );
}

export function ReportPage() {
  const { executionId = "" } = useParams();
  const q = useQuery({ queryKey: ["report", executionId], queryFn: () => api.report(executionId),
    refetchInterval: (query) => (isActive(query.state.data?.status) ? 8000 : false) });
  const [filter, setFilter] = useState<Filter>({});
  const r = q.data;
  useHeader([{ label: "Reports", to: "/reports" }, { label: `Report ${shortId(executionId)}` }], undefined, [], r?.host);
  const pick = (f: Filter) => { setFilter(f); document.getElementById("tests")?.scrollIntoView({ behavior: "smooth", block: "start" }); };
  if (q.isLoading) return <Spinner label="Building the report" />;
  if (q.isError || !r) return <ErrorState error={q.error ?? new Error("Report not found")} onRetry={() => q.refetch()} />;
  const again = r.tests.filter((t) => t.outcome !== "passed").map((t) => t.case_uid);

  return (
    <>
      <PageHeader
        title="Run report"
        subtitle={isActive(r.status) ? "The tests are still running: this report fills in as results arrive." : "What was tested, what passed, and why the rest did not."}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button asChild><Link to={`/executions/${r.execution_id}`}><Play aria-hidden="true" />Execution</Link></Button>
            <Button asChild><a href={api.reportPdfUrl(r.execution_id)} download><Download aria-hidden="true" />Download PDF</a></Button>
            {again.length && !isActive(r.status) ? (
              <RunTestsDialog runId={r.run_id} scope="selected" caseUids={again} count={again.length}
                trigger={<Button variant="primary"><RotateCcw aria-hidden="true" />Run the {again.length} again</Button>} />
            ) : null}
          </div>
        }
      />
      {!r.total ? <Card><EmptyState icon={FileText} title="No results yet">The report appears as soon as the first test is done.</EmptyState></Card> : (
        <>
          <Summary r={r} />
          <Causes r={r} onPick={(c) => pick({ cause: c })} />
          <Pages r={r} onPick={(p) => pick({ page: p })} />
          <Tests r={r} filter={filter} setFilter={setFilter} />
          <HowItDecides />
        </>
      )}
    </>
  );
}

export function ReportsIndex() {
  useHeader([{ label: "Reports" }]);
  const list = useQuery({ queryKey: ["executions"], queryFn: () => api.executions(50), refetchInterval: 15_000 });
  return (
    <>
      <PageHeader title="Reports" subtitle="One report per execution: pass / fail in plain words, with the evidence and a PDF to share." />
      {list.isError ? <ErrorState error={list.error} onRetry={() => list.refetch()} /> : null}
      {list.isLoading ? <Skeleton className="h-48" /> : null}
      {list.data && !list.data.length ? (
        <Card><EmptyState icon={FileText} title="No reports yet">Run the test plan on the Execution page; its report appears here.</EmptyState></Card>
      ) : null}
      {list.data?.length ? (
        <Card padding="none">
          <ul className="m-0 list-none p-0">
            {list.data.map((e) => {
              const passed = e.counts.passed ?? 0;
              return (
                <li key={e.id} className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-5 py-3 first:border-t-0">
                  <Link to={`/reports/${e.id}`} className="flex min-h-11 min-w-0 flex-col justify-center text-ink no-underline hover:underline">
                    <span className="font-[650]">{e.host} · {passed} of {e.total} passed</span>
                    <span className="text-[13px] text-muted">Execution {shortId(e.id)} · {dayTime(e.created_at)}</span>
                  </Link>
                  <div className="flex items-center gap-2">
                    {isActive(e.status) ? <Pill>Running</Pill> : null}
                    <Button asChild variant="ghost"><a href={api.reportPdfUrl(e.id)} download><Download aria-hidden="true" />PDF</a></Button>
                    <Button asChild><Link to={`/reports/${e.id}`}>Open report</Link></Button>
                  </div>
                </li>
              );
            })}
          </ul>
        </Card>
      ) : null}
    </>
  );
}
