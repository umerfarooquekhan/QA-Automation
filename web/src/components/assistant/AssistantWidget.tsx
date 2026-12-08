import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowUp, Check, FilePlus2, ListChecks, Pencil, Play, SquarePen, X } from "lucide-react";
import { Fragment, useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { Link, matchPath, useLocation, useSearchParams } from "react-router";
import { RunTestsDialog } from "@/components/RunTestsDialog";
import { Button } from "@/components/ui/button";
import { ErrorState } from "@/components/ui/states";
import { api, type ApplyResult, type ChatContext, type ChatMessage, type ChatThread, type Proposal } from "@/lib/api";
import { cn } from "@/lib/cn";
import { AssistantLogo } from "./AssistantLogo";

/* ------------------------------------------------------------------ page context */

function useChatContext(): { ctx: ChatContext; suggestions: string[] } {
  const { pathname } = useLocation();
  const [sp] = useSearchParams();
  return useMemo(() => {
    const plan = matchPath("/runs/:runId/cases", pathname);
    const live = matchPath("/runs/:runId", pathname);
    const exec = matchPath("/executions/:executionId", pathname);
    if (exec) {
      return {
        ctx: { page: "an execution's results", execution_id: exec.params.executionId },
        suggestions: ["Why did tests fail here?", "Which failures look like real app bugs?", "Fix the tests that are wrong"],
      };
    }
    if (plan) {
      return {
        ctx: { page: "the test plan", run_id: plan.params.runId, case_uid: sp.get("case") ?? undefined },
        suggestions: ["Summarise this test plan", "Which tests have a guessed result?", "Add a test for login with an empty password"],
      };
    }
    if (live) {
      return { ctx: { page: "a live explore run", run_id: live.params.runId }, suggestions: ["What has the agent found so far?", "How does exploring work?"] };
    }
    if (pathname.startsWith("/execution")) {
      return { ctx: { page: "the executions list" }, suggestions: ["How did my last execution go?", "Run my latest plan"] };
    }
    return {
      ctx: { page: pathname === "/" ? "the overview" : pathname },
      suggestions: ["What happened in my last run?", "How does the test plan work?", "Run my latest plan"],
    };
  }, [pathname, sp]);
}

/* ------------------------------------------------------------------ tiny markdown (safe: no HTML) */

function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`|\*[^*\s][^*]*\*)/g).map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) return <strong key={i} className="font-[650]">{part.slice(2, -2)}</strong>;
    if (part.startsWith("*") && part.endsWith("*") && part.length > 2) return <em key={i}>{part.slice(1, -1)}</em>;
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2)
      return <code key={i} className="rounded bg-track px-1 py-px font-mono text-[12px]">{part.slice(1, -1)}</code>;
    return <Fragment key={i}>{part}</Fragment>;
  });
}

function RichText({ text }: { text: string }) {
  const blocks: ReactNode[] = [];
  let list: { ordered: boolean; items: string[] } | null = null;
  let para: string[] = [];
  const flushPara = () => {
    if (para.length) blocks.push(<p key={blocks.length} className="m-0">{inline(para.join(" "))}</p>);
    para = [];
  };
  const flushList = () => {
    if (!list) return;
    const Tag = list.ordered ? "ol" : "ul";
    blocks.push(
      <Tag key={blocks.length} className={cn("m-0 flex flex-col gap-1 pl-5", list.ordered ? "list-decimal" : "list-disc")}>
        {list.items.map((it, i) => <li key={i}>{inline(it)}</li>)}
      </Tag>,
    );
    list = null;
  };
  for (const raw of text.split("\n")) {
    const line = raw.trimEnd();
    const bullet = /^\s*[-*]\s+(.*)$/.exec(line);
    const num = /^\s*\d+[.)]\s+(.*)$/.exec(line);
    if (bullet || num) {
      flushPara();
      const ordered = Boolean(num);
      if (!list || list.ordered !== ordered) {
        flushList();
        list = { ordered, items: [] };
      }
      list.items.push((bullet ?? num)![1]);
    } else if (!line.trim()) {
      flushPara();
      flushList();
    } else {
      flushList();
      para.push(line.trim());
    }
  }
  flushPara();
  flushList();
  return <div className="flex flex-col gap-2">{blocks}</div>;
}

/* ------------------------------------------------------------------ proposal cards */

const KIND = {
  edit_expected: { icon: Pencil, label: "Edit test" },
  plan_change: { icon: ListChecks, label: "Test plan" },
  new_test: { icon: FilePlus2, label: "New test" },
  run: { icon: Play, label: "Run" },
} as const;

function ProposalBody({ p }: { p: Proposal }) {
  const pay = p.payload;
  if (p.kind === "edit_expected") {
    return (
      <div className="flex flex-col gap-1.5 text-[12.5px]">
        <div className="text-muted">{pay.case_id} · {pay.case_title}</div>
        <div><span className="font-semibold text-faint">Now: </span><span className="text-muted line-through decoration-faint/60">{pay.before}</span></div>
        <div><span className="font-semibold text-faint">New: </span>{pay.after}</div>
      </div>
    );
  }
  const list: string[] = p.kind === "new_test" ? pay.steps_text : pay.tests ?? [];
  return (
    <div className="flex flex-col gap-1.5 text-[12.5px]">
      {p.kind === "new_test" ? <div className="text-muted">{pay.case?.type} · {pay.case?.priority} priority</div> : null}
      {list.length ? (
        <ul className="m-0 flex list-none flex-col gap-0.5 p-0 text-muted">
          {list.slice(0, 8).map((t) => <li key={t} className="truncate" title={t}>{t}</li>)}
          {list.length > 8 ? <li>and {list.length - 8} more</li> : null}
        </ul>
      ) : null}
      {p.kind === "new_test" ? <div><span className="font-semibold text-faint">Expected: </span>{pay.case?.expected_result}</div> : null}
      {p.kind === "run" && pay.scope === "plan" ? <div className="text-muted">Every test in the plan. You type the password in the next step.</div> : null}
    </div>
  );
}

function ProposalCard({ p, onApplied }: { p: Proposal; onApplied: (r: ApplyResult) => void }) {
  const qc = useQueryClient();
  const [state, setState] = useState<Proposal>(p);
  useEffect(() => setState(p), [p]);
  const apply = useMutation({
    mutationFn: () => api.applyProposal(p.id),
    onSuccess: (r) => {
      setState(r.proposal);
      qc.invalidateQueries({ queryKey: ["cases"] });
      qc.invalidateQueries({ queryKey: ["case"] });
      qc.invalidateQueries({ queryKey: ["run"] });
      qc.invalidateQueries({ queryKey: ["overview"] });
      onApplied(r);
    },
  });
  const dismiss = useMutation({ mutationFn: () => api.dismissProposal(p.id), onSuccess: setState });
  const k = KIND[state.kind];
  const Icon = k.icon;
  const done = state.status === "applied" || state.status === "dismissed";

  return (
    <div className={cn("rounded-[12px] border border-line bg-surface p-3", done && "bg-surface-muted")}>
      <div className="mb-1.5 flex items-center gap-2 text-[11px] font-[650] tracking-[0.04em] text-faint uppercase">
        <Icon className="size-3.5" aria-hidden="true" />
        {k.label}
      </div>
      <div className="mb-1.5 text-[13px] font-[650]">{state.title}</div>
      {state.summary ? <div className="mb-2 text-[12.5px] text-muted">{state.summary}</div> : null}
      <ProposalBody p={state} />
      {apply.isError ? <div className="mt-2"><ErrorState error={apply.error} /></div> : null}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {state.status === "applied" ? (
          <span className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-ok-fg">
            <Check className="size-3.5" aria-hidden="true" />
            {state.kind === "run" ? "Run dialog opened" : state.result || "Applied"}
          </span>
        ) : state.status === "dismissed" ? (
          <span className="text-[12.5px] text-faint">Dismissed</span>
        ) : (
          <>
            <Button size="sm" variant="primary" loading={apply.isPending} disabled={dismiss.isPending} onClick={() => apply.mutate()}>
              {state.kind === "run" ? "Run" : "Apply"}
            </Button>
            <Button size="sm" variant="ghost" disabled={apply.isPending} loading={dismiss.isPending} onClick={() => dismiss.mutate()}>
              Dismiss
            </Button>
          </>
        )}
        {state.status === "applied" && state.kind !== "run" && state.run_id ? (
          <Link to={`/runs/${state.run_id}/cases`} className="ml-auto text-[12.5px] text-muted underline-offset-2 hover:text-ink hover:underline">
            Open test plan
          </Link>
        ) : null}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ messages */

function Bubble({ m, onApplied }: { m: ChatMessage; onApplied: (r: ApplyResult) => void }) {
  if (m.role === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-[85%] rounded-[14px] rounded-br-[4px] bg-ink px-3.5 py-2.5 text-[13.5px] whitespace-pre-wrap text-white">{m.text}</div>
      </div>
    );
  }
  return (
    <div className="flex gap-2.5">
      <AssistantLogo size={26} className="mt-0.5" />
      <div className="flex min-w-0 flex-1 flex-col gap-2.5 text-[13.5px] leading-[1.5]">
        {m.text ? <RichText text={m.text} /> : null}
        {m.proposals.map((p) => <ProposalCard key={p.id} p={p} onApplied={onApplied} />)}
      </div>
    </div>
  );
}

function Thinking() {
  return (
    <div className="flex items-center gap-2.5" role="status">
      <AssistantLogo size={26} />
      <span className="flex items-center gap-1" aria-hidden="true">
        {[0, 1, 2].map((i) => (
          <span key={i} className="size-1.5 animate-bounce rounded-full bg-faint" style={{ animationDelay: `${i * 140}ms` }} />
        ))}
      </span>
      <span className="text-[12.5px] text-faint">Reading your data</span>
    </div>
  );
}

/* ------------------------------------------------------------------ widget */

export function AssistantWidget() {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [pending, setPending] = useState<string | null>(null);     // the user's message while waiting
  const [runDialog, setRunDialog] = useState<ApplyResult["open_run_dialog"]>(null);
  const { ctx, suggestions } = useChatContext();
  const qc = useQueryClient();
  const scroller = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);

  const thread = useQuery({ queryKey: ["assistant-thread"], queryFn: api.chatThread, enabled: open, staleTime: 60_000 });
  const send = useMutation({
    mutationFn: (t: string) => api.chatSend({ thread_id: thread.data?.id, text: t, context: ctx }),
    onMutate: (t) => setPending(t),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["assistant-thread"] }).then(() => setPending(null)),
    onError: () => setPending(null),
  });
  const reset = useMutation({
    mutationFn: api.newChat,
    onSuccess: (t: ChatThread) => {
      qc.setQueryData(["assistant-thread"], t);
      send.reset();
    },
  });

  const messages = thread.data?.messages ?? [];
  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" });
  }, [messages.length, pending, open]);
  useEffect(() => {
    if (open) setTimeout(() => input.current?.focus(), 50);
  }, [open]);
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => e.key === "Escape" && open && setOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  const submit = (t: string) => {
    const v = t.trim();
    if (!v || send.isPending) return;
    setText("");
    send.mutate(v);
  };
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit(text);
    }
  };
  const onApplied = (r: ApplyResult) => {
    if (r.open_run_dialog) setRunDialog(r.open_run_dialog);
  };
  const available = thread.data?.available ?? true;

  return (
    <>
      {open ? (
        <section
          aria-label="QA Assistant"
          className="fixed right-3 bottom-[84px] z-40 flex h-[min(660px,calc(100dvh-108px))] w-[min(420px,calc(100vw-24px))] flex-col overflow-hidden rounded-[var(--radius-card)] border border-line bg-surface shadow-[0_18px_50px_-12px_rgba(17,17,16,0.28)] sm:right-5"
        >
          <header className="flex items-center gap-3 border-b border-line px-4 py-3">
            <AssistantLogo size={34} />
            <div className="min-w-0 flex-1">
              <h2 className="m-0 text-[14.5px] font-[650]">QA Assistant</h2>
              <p className="m-0 truncate text-xs text-faint">Reads your runs, test plan and results</p>
            </div>
            <Button size="icon" variant="ghost" aria-label="New chat" title="New chat" disabled={!messages.length || reset.isPending} onClick={() => reset.mutate()}>
              <SquarePen aria-hidden="true" />
            </Button>
            <Button size="icon" variant="ghost" aria-label="Close the assistant" onClick={() => setOpen(false)}>
              <X aria-hidden="true" />
            </Button>
          </header>

          <div ref={scroller} className="flex flex-1 flex-col gap-4 overflow-y-auto px-4 py-4" aria-live="polite">
            {thread.isError ? <ErrorState error={thread.error} onRetry={() => thread.refetch()} /> : null}
            {!messages.length && !pending ? (
              <div className="flex flex-1 flex-col items-center justify-center gap-3 px-2 text-center">
                <AssistantLogo size={56} />
                <div>
                  <div className="text-[16px] font-[650]">How can I help?</div>
                  <p className="m-0 mt-1 text-[13px] text-muted">
                    I can explain failed tests, find tests in your plan, add new ones and start runs. Every change waits for your click.
                  </p>
                </div>
                {available ? (
                  <div className="mt-2 flex w-full flex-col gap-2">
                    {suggestions.map((s) => (
                      <button
                        key={s}
                        type="button"
                        onClick={() => submit(s)}
                        className="cursor-pointer rounded-[var(--radius-control)] border border-line bg-surface px-3.5 py-2.5 text-left text-[13px] text-ink hover:border-line-strong hover:bg-surface-muted"
                      >
                        {s}
                      </button>
                    ))}
                  </div>
                ) : null}
              </div>
            ) : null}
            {messages.map((m) => <Bubble key={m.id} m={m} onApplied={onApplied} />)}
            {pending ? (
              <>
                <Bubble m={{ id: "pending", role: "user", text: pending, proposals: [], at: null }} onApplied={onApplied} />
                <Thinking />
              </>
            ) : null}
            {send.isError ? <ErrorState error={send.error} onRetry={() => send.variables && send.mutate(send.variables)} /> : null}
          </div>

          <div className="border-t border-line px-3 py-3">
            {!available ? (
              <p className="m-0 px-1 text-[12.5px] text-muted">
                The assistant needs an AI key. Add <code className="rounded bg-track px-1 font-mono">DEEPSEEK_API_KEY</code> to <code className="rounded bg-track px-1 font-mono">.env</code> and restart the API.
              </p>
            ) : (
              <div className="flex items-end gap-2 rounded-[12px] border border-line-strong bg-surface px-3 py-2 focus-within:border-ink">
                <label htmlFor="assistant-input" className="sr-only">Message the assistant</label>
                <textarea
                  id="assistant-input"
                  ref={input}
                  rows={1}
                  value={text}
                  maxLength={4000}
                  placeholder="Ask about your tests"
                  onChange={(e) => {
                    setText(e.target.value);
                    e.target.style.height = "auto";
                    e.target.style.height = `${Math.min(e.target.scrollHeight, 120)}px`;
                  }}
                  onKeyDown={onKeyDown}
                  className="max-h-[120px] min-h-[24px] flex-1 resize-none border-0 bg-transparent py-1 text-[13.5px] outline-none placeholder:text-faint"
                />
                <Button size="icon" variant="primary" aria-label="Send" disabled={!text.trim() || send.isPending} onClick={() => submit(text)} className="size-8 min-h-8 rounded-[9px]">
                  <ArrowUp aria-hidden="true" />
                </Button>
              </div>
            )}
            <p className="m-0 mt-1.5 px-1 text-[11px] text-faint">Enter to send, Shift+Enter for a new line. Never share passwords here.</p>
          </div>
        </section>
      ) : null}

      <button
        type="button"
        aria-label={open ? "Close the assistant" : "Open the assistant"}
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="group fixed right-3 bottom-4 z-40 flex size-[56px] cursor-pointer items-center justify-center rounded-[18px] border-0 bg-transparent p-0 shadow-[0_10px_30px_-8px_rgba(17,17,16,0.45)] transition-transform hover:-translate-y-0.5 sm:right-5 sm:bottom-5"
      >
        {open ? (
          <span className="flex size-[56px] items-center justify-center rounded-[18px] bg-ink text-white">
            <X className="size-5" aria-hidden="true" />
          </span>
        ) : (
          <AssistantLogo size={56} ring className="rounded-[18px]" />
        )}
      </button>

      {runDialog ? (
        <RunTestsDialog
          runId={runDialog.run_id}
          scope={runDialog.scope}
          caseUids={runDialog.case_uids}
          count={runDialog.count}
          open
          onOpenChange={(v) => !v && setRunDialog(null)}
        />
      ) : null}
    </>
  );
}
