import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Download, Info, ListChecks, Play, Plus, Search, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { useHeader } from "@/app/header-context";
import { LoginWallNote } from "@/components/LoginWallNote";
import { RunTestsDialog } from "@/components/RunTestsDialog";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input, Select, Textarea } from "@/components/ui/field";
import { PageHeader } from "@/components/ui/page-header";
import { Pill } from "@/components/ui/pill";
import { EmptyState, ErrorState, Skeleton, Spinner } from "@/components/ui/states";
import { api, type CaseRow, type Tab } from "@/lib/api";
import { cn } from "@/lib/cn";
import { CASE_TYPES, isActive, pathOf, shortId } from "@/lib/format";
import { useDebounced } from "@/lib/hooks";

/*
 * Test plan (TestSprite style): every generated test is ticked. Untick what you do not want, edit a test if
 * needed, then "Run all". Nothing has to be approved first: the first run tries each test on the real site and
 * proves the result with checks on the page, so a guessed expected result is settled by the run itself.
 */

const PAGE_SIZE = 200;
const SHOW: { value: Tab; label: string }[] = [
  { value: "all", label: "All tests" },
  { value: "plan", label: "In the plan" },
  { value: "guessed", label: "Guessed result" },
  { value: "removed", label: "Removed" },
];
const inPlan = (c: CaseRow) => c.review_status !== "rejected";

function useInvalidate(runId: string) {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: ["cases", runId] });
    qc.invalidateQueries({ queryKey: ["case"] });
    qc.invalidateQueries({ queryKey: ["run", runId] });
    qc.invalidateQueries({ queryKey: ["overview"] });
  };
}

function usePlan(runId: string) {
  const invalidate = useInvalidate(runId);
  return useMutation({
    mutationFn: (body: { uids?: string[]; all?: boolean; included: boolean }) => api.updatePlan(runId, body),
    onSuccess: invalidate,
  });
}

function SectionTitle({ children }: { children: string }) {
  return <h3 className="m-0 mb-2 text-xs font-[650] tracking-[0.04em] text-faint uppercase">{children}</h3>;
}

function DetailPanel({ uid, runId }: { uid: string; runId: string }) {
  const qc = useQueryClient();
  const invalidate = useInvalidate(runId);
  const plan = usePlan(runId);
  const q = useQuery({ queryKey: ["case", uid], queryFn: () => api.caseDetail(uid) });
  const [text, setText] = useState("");
  useEffect(() => {
    if (q.data) setText(q.data.expected_result);
  }, [q.data?.uid, q.data?.expected_result]); // eslint-disable-line react-hooks/exhaustive-deps

  const save = useMutation({
    mutationFn: (expected: string) => api.patchCase(uid, { expected_result: expected }),
    onSuccess: (d) => {
      qc.setQueryData(["case", uid], d);
      invalidate();
    },
  });

  if (q.isLoading) return <Card padding="lg"><Skeleton className="h-80" /></Card>;
  if (q.isError || !q.data) return <Card padding="lg"><ErrorState error={q.error} onRetry={() => q.refetch()} /></Card>;
  const c = q.data;
  const included = inPlan(c);
  const changed = text.trim() !== c.expected_result.trim();

  return (
    <Card padding="lg" aria-labelledby="case-title">
      <div className="text-xs font-[650] text-faint">{c.id}</div>
      <h2 id="case-title" className="m-0 mt-1 text-[17px] font-[650] tracking-[-0.01em]">{c.title}</h2>
      <div className="mt-3 flex flex-wrap gap-1.5">
        <Pill>{c.type}</Pill>
        <Pill>{c.priority} priority</Pill>
        {c.needs_review ? <Pill tone="info">Guessed result</Pill> : null}
        {included ? null : <Pill tone="danger">Removed from the plan</Pill>}
      </div>

      {c.needs_review ? (
        <div className="mt-4 flex gap-2.5 rounded-[var(--radius-control)] border border-line bg-surface-muted px-3.5 py-3 text-[13px] text-muted">
          <Info className="mt-0.5 size-4 shrink-0 text-ink" aria-hidden="true" />
          <div>
            <span className="font-[650] text-ink">The expected result is a guess.</span> The agent could not try this while exploring.
            Nothing to do now: the first run tries it on your site. If the site does something else, the test fails and shows
            what really happened, so you can correct the text below and run it again.
          </div>
        </div>
      ) : null}

      <div className="mt-[18px] text-[13px]">
        <div className="mb-1 text-faint">Page</div>
        <div className="truncate" title={c.page_url ?? undefined}>{c.page_name ? `${c.page_name} · ` : ""}{c.page_url ? pathOf(c.page_url) : "—"}</div>
      </div>

      {c.preconditions.length ? (
        <div className="mt-[18px]">
          <SectionTitle>Preconditions</SectionTitle>
          <ul className="m-0 pl-4 text-[13px]">{c.preconditions.map((p) => <li key={p}>{p}</li>)}</ul>
        </div>
      ) : null}

      <div className="mt-[18px]">
        <SectionTitle>Steps</SectionTitle>
        <ol className="m-0 flex list-none flex-col gap-1.5 p-0">
          {c.steps.map((s) => (
            <li key={s.n} className="flex gap-2.5 text-[13px]">
              <span className="w-4 shrink-0 font-[650] text-faint">{s.n}</span>
              <span>{s.text}</span>
            </li>
          ))}
        </ol>
      </div>

      <div className="mt-[18px]">
        <label className="flex flex-col gap-1.5 text-[13px] font-semibold">
          <span>Expected result</span>
          <Textarea rows={3} value={text} maxLength={4000} onChange={(e) => setText(e.target.value)} aria-describedby="exp-hint" />
        </label>
        <span id="exp-hint" className="mt-1.5 block text-xs text-faint">
          Optional. Change it only if your app should behave differently; the next run uses your text.
        </span>
        {c.edited ? (
          <div className="mt-2 text-xs text-muted">
            <span className="font-semibold">Written by the agent:</span> {c.original_expected_result}
          </div>
        ) : null}
        {changed ? (
          <div className="mt-2.5 flex gap-2.5">
            <Button variant="primary" loading={save.isPending} disabled={!text.trim()} onClick={() => save.mutate(text.trim())}>Save</Button>
            <Button variant="ghost" disabled={save.isPending} onClick={() => setText(c.expected_result)}>Cancel</Button>
          </div>
        ) : null}
        {save.isError ? <div className="mt-3"><ErrorState error={save.error} /></div> : null}
      </div>

      {plan.isError ? <div className="mt-3"><ErrorState error={plan.error} /></div> : null}
      <div className="mt-[18px] flex flex-wrap gap-2.5 border-t border-line pt-[18px]">
        <RunTestsDialog runId={runId} scope="selected" caseUids={[c.uid]} count={1}
          trigger={<Button disabled={changed}><Play aria-hidden="true" />Run this test</Button>} />
        {included ? (
          <Button variant="ghost" loading={plan.isPending} onClick={() => plan.mutate({ uids: [c.uid], included: false })}>
            <X aria-hidden="true" />Remove from the plan
          </Button>
        ) : (
          <Button loading={plan.isPending} onClick={() => plan.mutate({ uids: [c.uid], included: true })}>
            <Plus aria-hidden="true" />Add back to the plan
          </Button>
        )}
      </div>
    </Card>
  );
}

type Group = { key: string; name: string; path: string; items: CaseRow[] };

function groupByPage(items: CaseRow[]): Group[] {
  const groups = new Map<string, Group>();
  for (const c of items) {
    const key = c.page_key ?? c.page_url ?? "-";
    let g = groups.get(key);
    if (!g) {
      g = { key, name: c.page_name || (c.page_url ? pathOf(c.page_url) : "Other"), path: c.page_url ? pathOf(c.page_url) : "", items: [] };
      groups.set(key, g);
    }
    g.items.push(c);
  }
  return [...groups.values()];
}

export function ReviewPage() {
  const { runId = "" } = useParams();
  const [sp, setSp] = useSearchParams();
  const show = (sp.get("tab") as Tab) || "all";
  const type = sp.get("type") ?? "";
  const page = sp.get("page") ?? "";
  const offset = Number(sp.get("offset") ?? 0) || 0;
  const [search, setSearch] = useState(sp.get("q") ?? "");
  const q = useDebounced(search, 300);
  const [selected, setSelected] = useState<string | null>(sp.get("case"));
  const plan = usePlan(runId);

  const setParam = (k: string, v: string) => {
    const next = new URLSearchParams(sp);
    if (v) next.set(k, v);
    else next.delete(k);
    if (k !== "offset") next.delete("offset");
    setSp(next, { replace: true });
  };
  useEffect(() => {
    if ((sp.get("q") ?? "") !== q) setParam("q", q);
  }, [q]); // eslint-disable-line react-hooks/exhaustive-deps

  // while the agent still explores, ask again: "Run all" unlocks by itself and new tests show up (no reload needed)
  const run = useQuery({ queryKey: ["run", runId], queryFn: () => api.run(runId),
    refetchInterval: (query) => (isActive(query.state.data?.status) ? 5_000 : false) });
  const stillExploring = isActive(run.data?.status);
  const pages = useQuery({ queryKey: ["pages", runId], queryFn: () => api.pages(runId) });
  const list = useQuery({
    queryKey: ["cases", runId, show, type, page, q, offset],
    queryFn: () => api.cases(runId, { tab: show, type, page, q, offset, limit: PAGE_SIZE }),
    placeholderData: keepPreviousData,
    refetchInterval: stillExploring ? 10_000 : false,
  });
  const items = useMemo(() => list.data?.items ?? [], [list.data]);
  const groups = useMemo(() => groupByPage(items), [items]);
  const counts = list.data?.tab_counts;

  // A test opened by its link (?case=..., e.g. "Edit the test" in a report) stays selected even when it is not
  // among the rows shown now (another page of a long plan, a filter): before, the FIRST test was opened instead.
  const linked = sp.get("case");
  useEffect(() => {
    if (selected && (items.some((c) => c.uid === selected) || selected === linked)) return;
    if (items.length) setSelected(items[0].uid);
    else if (list.data) setSelected(null);
  }, [items]); // eslint-disable-line react-hooks/exhaustive-deps
  // the selected test is part of the address: a reload, a shared link and the assistant all mean the same test
  useEffect(() => {
    if (selected && selected !== sp.get("case")) {
      const next = new URLSearchParams(sp);
      next.set("case", selected);
      setSp(next, { replace: true });
    }
  }, [selected]); // eslint-disable-line react-hooks/exhaustive-deps

  useHeader([{ label: "Test cases", to: "/cases" }, { label: "Test plan" }], <Pill>Run {shortId(runId)}</Pill>, [runId], run.data?.host);

  const tick = (uids: string[], included: boolean) => plan.mutate({ uids, included });
  const groupState = (g: Group): boolean | "indeterminate" => {
    const n = g.items.filter(inPlan).length;
    return n === g.items.length ? true : n === 0 ? false : "indeterminate";
  };
  const donePages = (pages.data ?? []).filter((p) => p.page_key && p.status === "done");
  const r = run.data;
  // "Run all" runs the WHOLE plan, so it shows the whole plan's size. counts.plan follows the search and the
  // filters: with a search for "Home" the button said "Run all (2)" and then ran all 7 tests.
  const nPlan = r?.counters.in_plan ?? counts?.plan ?? 0;
  const exploring = Boolean(r && isActive(r.status));

  const runAll = (
    <RunTestsDialog runId={runId} scope="plan" count={nPlan}
      trigger={<Button variant="primary" disabled={!nPlan || exploring}><Play aria-hidden="true" />Run all ({nPlan})</Button>} />
  );

  return (
    <>
      <PageHeader
        title="Test plan"
        subtitle={r ? `${r.host} · run ${shortId(r.id)} · ${r.counters.cases} test cases from ${r.counters.pages_by_status.generated ?? 0} pages` : <span>&nbsp;</span>}
        actions={
          <>
            <Button asChild>
              <a href={api.exportUrl(runId)} download>
                <Download aria-hidden="true" />
                Export CSV
              </a>
            </Button>
            {runAll}
          </>
        }
      />
      {exploring ? (
        <Card padding="sm" role="status">
          <div className="flex flex-wrap items-center justify-between gap-3 text-[13px] text-muted">
            <span>This run is still exploring; new tests keep arriving. You can run the plan when it finishes.</span>
            <Button variant="ghost" asChild><Link to={`/runs/${runId}`}>Open the live run</Link></Button>
          </div>
        </Card>
      ) : (
        <Card padding="sm">
          <p className="m-0 text-[13px] text-muted">
            Every test is in the plan. Untick the ones you do not want, then <span className="font-[650] text-ink">Run all</span>.
            The first run tries each test on your site and decides pass or fail from checks on the real page.
          </p>
        </Card>
      )}
      {r?.login_wall ? <LoginWallNote /> : null}
      {run.isError ? <ErrorState error={run.error} onRetry={() => run.refetch()} /> : null}

      <div className="flex flex-wrap items-start gap-4">
        <div className="min-w-0 flex-[2_1_640px]">
          <Card padding="none">
            <div className="flex flex-wrap items-center gap-2.5 px-5 py-4">
              <div className="relative flex-[1_1_220px]">
                <Search className="pointer-events-none absolute top-[13px] left-3 size-[18px] text-faint" aria-hidden="true" />
                <Input type="search" aria-label="Search tests" placeholder="Search tests" value={search} onChange={(e) => setSearch(e.target.value)} className="pl-[38px]" />
              </div>
              <Select aria-label="Show" value={show} onChange={(e) => setParam("tab", e.target.value === "all" ? "" : e.target.value)}>
                {SHOW.map((s) => <option key={s.value} value={s.value}>{s.label}{counts ? ` (${counts[s.value]})` : ""}</option>)}
              </Select>
              <Select aria-label="Page" value={page} onChange={(e) => setParam("page", e.target.value)}>
                <option value="">All pages</option>
                {donePages.map((p) => <option key={p.page_key!} value={p.page_key!}>{pathOf(p.url)}</option>)}
              </Select>
              <Select aria-label="Type" value={type} onChange={(e) => setParam("type", e.target.value)} className="min-w-[130px]">
                <option value="">All types</option>
                {CASE_TYPES.map((t) => <option key={t} value={t}>{t}</option>)}
              </Select>
            </div>

            {list.isError ? <div className="px-5 pb-4"><ErrorState error={list.error} onRetry={() => list.refetch()} /></div> : null}
            {plan.isError ? <div className="px-5 pb-4"><ErrorState error={plan.error} /></div> : null}
            {list.isLoading ? <div className="px-5 pb-5"><Skeleton className="h-64" /></div> : null}
            {list.data && items.length === 0 ? (
              <EmptyState icon={ListChecks} title={show === "removed" ? "Nothing removed" : "No tests match"}>
                {show === "removed" ? "Every test is in the plan." : "Try another filter or clear the search."}
              </EmptyState>
            ) : null}
            {items.length ? (
              <div className={cn("overflow-x-auto", (list.isFetching || plan.isPending) && "opacity-70")}>
                <table className="w-full min-w-[600px] border-collapse text-sm">
                  <caption className="sr-only">Tests grouped by page. The checkbox puts a test in the plan; select a title to see its steps.</caption>
                  <thead>
                    <tr className="bg-surface-muted text-left text-xs tracking-[0.04em] text-faint uppercase">
                      <th scope="col" className="w-11 px-1.5 py-0"><span className="sr-only">In the plan</span></th>
                      {["ID", "Test", "Type", "Priority"].map((h) => (
                        <th key={h} scope="col" className="px-2 py-2.5 font-semibold">{h}</th>
                      ))}
                    </tr>
                  </thead>
                  {groups.map((g) => (
                    <tbody key={g.key}>
                      <tr className="border-t border-line bg-surface-muted/60">
                        <td className="px-1.5">
                          <Checkbox checked={groupState(g)} onCheckedChange={(v) => tick(g.items.map((c) => c.uid), v)} label={`All tests of ${g.name} in the plan`} />
                        </td>
                        <th scope="rowgroup" colSpan={4} className="px-2 py-2 text-left text-[13px] font-[650]">
                          {g.name}
                          <span className="ml-2 font-normal text-muted">{g.path !== g.name ? `${g.path} · ` : ""}{g.items.filter(inPlan).length} of {g.items.length} in the plan</span>
                        </th>
                      </tr>
                      {g.items.map((c) => {
                        const active = c.uid === selected;
                        const on = inPlan(c);
                        return (
                          <tr key={c.uid} className={cn("border-t border-line", active && "bg-track", !on && "text-faint")} aria-selected={active}>
                            <td className="px-1.5">
                              <Checkbox checked={on} onCheckedChange={(v) => tick([c.uid], v)} label={`${c.id} in the plan`} />
                            </td>
                            <td className="px-2 py-3 font-semibold whitespace-nowrap">{c.id}</td>
                            <td className="min-w-[200px] px-2 py-1">
                              <button
                                type="button"
                                onClick={() => setSelected(c.uid)}
                                aria-current={active ? "true" : undefined}
                                className={cn("flex min-h-11 w-full cursor-pointer flex-col justify-center border-0 bg-transparent py-1.5 text-left text-sm [&:hover>span:first-child]:underline", on ? "text-ink" : "text-faint line-through")}
                              >
                                <span>
                                  {c.title}
                                  {c.edited ? <span className="ml-1.5 text-xs text-faint no-underline">(edited)</span> : null}
                                </span>
                                <span className="line-clamp-1 text-xs text-muted no-underline">{c.expected_result}</span>
                              </button>
                            </td>
                            <td className="px-2 py-3 text-muted">
                              {c.type}
                              {c.needs_review ? <span className="ml-1.5"><Pill tone="info">guessed</Pill></span> : null}
                            </td>
                            <td className="px-2 py-3 text-muted">{c.priority}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  ))}
                </table>
              </div>
            ) : null}
            {list.data && list.data.total > PAGE_SIZE ? (
              <div className="flex items-center justify-between gap-2.5 border-t border-line px-5 py-3.5 text-[13px] text-muted">
                <span>Showing {offset + 1}-{offset + items.length} of {list.data.total}</span>
                <span className="flex gap-2">
                  <Button size="icon" aria-label="Previous page" disabled={offset === 0} onClick={() => setParam("offset", String(Math.max(0, offset - PAGE_SIZE)))}>
                    <ChevronLeft aria-hidden="true" />
                  </Button>
                  <Button size="icon" aria-label="Next page" disabled={offset + PAGE_SIZE >= list.data.total} onClick={() => setParam("offset", String(offset + PAGE_SIZE))}>
                    <ChevronRight aria-hidden="true" />
                  </Button>
                </span>
              </div>
            ) : null}
          </Card>
        </div>

        <aside className="min-w-0 flex-[1_1_400px]" aria-label="Test details">
          {selected ? (
            <DetailPanel key={selected} uid={selected} runId={runId} />
          ) : list.isLoading ? (
            <Card padding="lg"><Spinner /></Card>
          ) : (
            <Card padding="lg"><p className="m-0 text-[13px] text-muted">Select a test to see its steps and expected result.</p></Card>
          )}
        </aside>
      </div>

      <Card padding="sm">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="text-sm" aria-live="polite">
            {counts ? (
              <>
                <span className="font-bold">{counts.plan} {counts.plan === 1 ? "test" : "tests"} in the plan</span>
                <span className="text-muted"> · {counts.guessed} with a guessed result · {counts.removed} removed</span>
              </>
            ) : null}
          </div>
          <div className="flex flex-wrap gap-2.5">
            {counts?.removed ? (
              <Button variant="ghost" loading={plan.isPending && plan.variables?.all} onClick={() => plan.mutate({ all: true, included: true })}>
                <Plus aria-hidden="true" />Add all back
              </Button>
            ) : null}
            {runAll}
          </div>
        </div>
      </Card>
    </>
  );
}
