import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, Clock, Globe, Lock, Play, Plus, SlidersHorizontal, TriangleAlert, UserRound, X } from "lucide-react";
import { useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { useHeader } from "@/app/header-context";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Field, Input, Textarea } from "@/components/ui/field";
import { ErrorState } from "@/components/ui/states";
import { SwitchRow } from "@/components/ui/switch";
import { api, ApiError, type Environment, type RunCreate } from "@/lib/api";
import { cn } from "@/lib/cn";
import { useDebounced } from "@/lib/hooks";
import { minutesText } from "@/lib/format";

/** Always blocked by the agent's built-in safety rules (explorer/safety.py). */
const BUILT_IN = ["Log out", "Delete", "Pay / purchase", "Publish", "Reset data"];
const ENVIRONMENTS: { value: Environment | "production"; label: string }[] = [
  { value: "test", label: "Test" },
  { value: "staging", label: "Staging" },
  { value: "development", label: "Development" },
  { value: "production", label: "Production" },
];

function EnvironmentPicker({ value, onChange, error }: { value: Environment; onChange: (v: Environment) => void; error?: string }) {
  return (
    <fieldset className="m-0 flex min-w-0 flex-col gap-1 border-0 p-0">
      <legend className="sr-only">Environment</legend>
      <div className="flex flex-wrap gap-1 rounded-full bg-track p-1">
        {ENVIRONMENTS.map((e) => {
          const disabled = e.value === "production";
          const checked = value === e.value;
          return (
            <label
              key={e.value}
              title={disabled ? "Production is blocked on purpose. The agent fills forms and clicks buttons, so it only runs on test data." : undefined}
              className={cn(
                "inline-flex min-h-9 items-center gap-1.5 rounded-full px-3.5 text-[13px] font-semibold has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-ink",
                disabled ? "cursor-not-allowed text-faint" : checked ? "cursor-pointer bg-surface text-ink shadow-[0_1px_3px_rgba(17,17,16,0.15)]" : "cursor-pointer text-muted hover:text-ink",
              )}
            >
              <input
                type="radio"
                name="environment"
                value={e.value}
                checked={checked}
                disabled={disabled}
                onChange={() => onChange(e.value as Environment)}
                className="sr-only"
              />
              {disabled ? <Lock className="size-3" aria-hidden="true" /> : null}
              {e.label}
              {disabled ? <span className="sr-only"> (blocked: the agent only runs on test data)</span> : null}
            </label>
          );
        })}
      </div>
      {error ? <span role="alert" className="text-xs font-semibold text-danger-fg">{error}</span> : null}
    </fieldset>
  );
}

/** A section that opens and closes; it stays open while it holds an error. */
function Section({ icon, title, note, summary, open, onToggle, forceOpen, children }: {
  icon: ReactNode; title: string; note: string; summary: ReactNode; open: boolean; onToggle: () => void; forceOpen?: boolean; children: ReactNode;
}) {
  const shown = open || Boolean(forceOpen);
  const bodyId = `section-${title.toLowerCase().replace(/\W+/g, "-")}`;
  return (
    <Card padding="none" className="overflow-hidden">
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={shown}
        aria-controls={bodyId}
        className="flex min-h-16 w-full cursor-pointer items-center gap-3.5 border-0 bg-transparent px-5 py-3.5 text-left text-ink"
      >
        <span className="inline-flex size-9 shrink-0 items-center justify-center rounded-[var(--radius-control)] bg-track" aria-hidden="true">{icon}</span>
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="font-[650]">
            {title} <span className="font-medium text-muted">· {note}</span>
          </span>
          <span className="truncate text-[13px] text-muted">{summary}</span>
        </span>
        <ChevronDown className={cn("size-4 shrink-0 text-muted transition-transform", shown && "rotate-180")} aria-hidden="true" />
      </button>
      {shown ? <div id={bodyId} className="px-5 pt-1 pb-5">{children}</div> : null}
    </Card>
  );
}

function NeverTouch({ words, setWords }: { words: string[]; setWords: (w: string[]) => void }) {
  const [draft, setDraft] = useState("");
  const add = () => {
    const w = draft.trim().replace(/\s+/g, " ").slice(0, 60);
    if (w && ![...BUILT_IN, ...words].some((x) => x.toLowerCase() === w.toLowerCase())) setWords([...words, w]);
    setDraft("");
  };
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") {
      e.preventDefault();
      add();
    }
  };
  return (
    <div className="mt-[18px]">
      <div className="mb-2 text-[13px] font-semibold" id="nt-label">Never touch</div>
      <ul className="m-0 flex list-none flex-wrap gap-2 p-0" aria-labelledby="nt-label">
        {BUILT_IN.map((w) => (
          <li key={w} className="inline-flex min-h-9 items-center gap-1.5 rounded-full bg-neutral-bg px-3 text-[13px] font-semibold text-neutral-fg">
            <Lock className="size-3.5" aria-hidden="true" />
            {w}
            <span className="sr-only">(always on)</span>
          </li>
        ))}
        {words.map((w) => (
          <li key={w} className="inline-flex items-center gap-1.5 rounded-full bg-neutral-bg py-1 pr-1 pl-3 text-[13px] font-semibold text-neutral-fg">
            {w}
            <button
              type="button"
              aria-label={`Remove ${w}`}
              onClick={() => setWords(words.filter((x) => x !== w))}
              className="inline-flex size-7 cursor-pointer items-center justify-center rounded-full border-0 bg-transparent p-0 text-neutral-fg hover:bg-line"
            >
              <X className="size-3.5" aria-hidden="true" />
            </button>
          </li>
        ))}
      </ul>
      <div className="mt-2.5 flex flex-wrap gap-2">
        <Input
          aria-label="Add a word the agent must never click"
          placeholder="Add a button or link label, e.g. Archive"
          value={draft}
          maxLength={60}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={onKey}
          className="max-w-sm flex-1"
        />
        <Button onClick={add} disabled={!draft.trim()}>
          <Plus aria-hidden="true" />
          Add
        </Button>
      </div>
      <p className="mt-2 mb-0 text-xs text-faint">
        Locked items are always avoided. Your own words are passed to the AI as a rule.
      </p>
    </div>
  );
}

function NumberField({ label, value, onChange, min, max, error }: { label: string; value: number; onChange: (n: number) => void; min: number; max: number; error?: string }) {
  return (
    <Field label={label} error={error} className="flex-[1_1_160px]">
      {({ id, describedBy, invalid }) => (
        <Input
          id={id}
          type="number"
          inputMode="numeric"
          min={min}
          max={max}
          value={Number.isNaN(value) ? "" : value}
          onChange={(e) => onChange(e.target.valueAsNumber)}
          aria-describedby={describedBy}
          aria-invalid={invalid}
        />
      )}
    </Field>
  );
}

const STEPS: [string, string][] = [
  ["Login page first", "Test cases for the login page are written before the agent signs in."],
  ["Page by page", "It opens each page, reads it and writes test cases. Nothing is changed or deleted."],
  ["You stay in control", "It pauses for OTP, captcha or Cloudflare and continues when you are done."],
  ["Test plan", "Every test goes into the plan. Untick what you do not want and run it."],
];

export function NewRunPage() {
  useHeader([{ label: "Explore a site" }]);
  const navigate = useNavigate();
  const qc = useQueryClient();

  const [params] = useSearchParams();
  const [url, setUrl] = useState(() => params.get("url")?.slice(0, 2000) ?? ""); // from the landing page form
  const [environment, setEnvironment] = useState<Environment>("staging");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [context, setContext] = useState("");
  const [words, setWords] = useState<string[]>([]);
  const [maxPages, setMaxPages] = useState(30);
  const [maxDepth, setMaxDepth] = useState(3);
  const [maxPublic, setMaxPublic] = useState(8);
  const [vision, setVision] = useState(true);
  const [clicks, setClicks] = useState(true);
  const [publicPages, setPublicPages] = useState(true);
  const [confirmed, setConfirmed] = useState(false);
  const [accountOpen, setAccountOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);

  const health = useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 15_000 });
  const debouncedPages = useDebounced(maxPages, 400);
  const est = useQuery({
    queryKey: ["estimate", debouncedPages],
    queryFn: () => api.estimate(debouncedPages),
    enabled: debouncedPages >= 1 && debouncedPages <= 500,
  });

  const create = useMutation({
    mutationFn: (body: RunCreate) => api.createRun(body),
    onSuccess: (run) => {
      setPassword("");
      qc.invalidateQueries({ queryKey: ["overview"] });
      qc.invalidateQueries({ queryKey: ["me"] }); // the credits this one reserved
      navigate(`/runs/${run.id}`);
    },
  });
  const fields = create.error instanceof ApiError ? create.error.fields : {};
  const accountError = Boolean(fields.username || fields.password || fields.form);
  const settingsError = Boolean(fields["limits.max_pages"] || fields["limits.max_depth"] || fields["limits.max_public"] || fields.business_context);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate({
      url: url.trim(),
      environment,
      staging_confirmed: confirmed,
      username: username.trim() || null,
      password: password || null,
      business_context: context,
      never_touch: words,
      limits: { max_pages: maxPages, max_depth: maxDepth, max_public: maxPublic },
      options: { use_vision: vision, explore_public_pages: publicPages, click_discovery: clicks },
    });
  };

  const estimate = est.data;
  const estimateText = estimate?.estimate_seconds
    ? `About ${minutesText(estimate.estimate_seconds)} for up to ${estimate.max_pages} pages`
    : `Up to ${Number.isNaN(maxPages) ? "?" : maxPages} pages · usually 10-60 seconds each`;
  const estimateTitle = estimate?.estimate_seconds
    ? `Based on your last ${estimate.based_on_runs} ${estimate.based_on_runs === 1 ? "run" : "runs"}. You can stop at any time.`
    : "An estimate appears after your first finished run. You can stop at any time.";
  const accountSummary = username.trim() ? username.trim() : "Without one the agent explores public pages only.";
  const settingsSummary = [
    `${Number.isNaN(maxPages) ? "?" : maxPages} pages`,
    `${Number.isNaN(maxDepth) ? "?" : maxDepth} clicks deep`,
    vision ? "reads screenshots" : null,
    clicks ? "opens menus" : null,
    publicPages ? "public pages first" : null,
    context.trim() ? "business context added" : null,
    `never touches ${BUILT_IN.length + words.length} actions`,
  ].filter(Boolean).join(" · ");

  return (
    <form onSubmit={submit} noValidate className="contents">
      {health.data && !health.data.worker_online ? (
        <Card tone="warn" padding="sm" role="status" className="mx-auto w-full max-w-[780px]">
          <div className="flex items-start gap-2.5 text-[13px] text-banner-fg">
            <TriangleAlert className="mt-0.5 size-4 shrink-0 text-banner-icon" aria-hidden="true" />
            <span>
              <span className="font-[650]">The worker is not running.</span> A new run waits in the queue until you start it with{" "}
              <code className="font-mono">python -m api.worker</code>.
            </span>
          </div>
        </Card>
      ) : null}

      <div className="mx-auto flex w-full max-w-[780px] flex-col gap-5 pt-6 pb-10">
        <div className="flex flex-col items-center gap-2 text-center">
          <span className="text-[13px] font-semibold tracking-[0.08em] text-muted uppercase">New exploration</span>
          <h1 className="m-0 font-serif text-[44px] leading-[1.08] font-normal tracking-[-0.01em] text-ink">What should the agent test?</h1>
          <p className="m-0 max-w-[560px] text-base text-muted">
            Paste a staging URL. The agent opens every page, writes the test cases and shows you what it found.
          </p>
        </div>

        <Card padding="none" className="p-3.5 shadow-[0_10px_30px_rgba(17,17,16,0.06)]">
          <div className="flex flex-wrap items-stretch gap-2.5">
            <label htmlFor="run-url" className="sr-only">Landing or login URL</label>
            <div className={cn(
              "flex min-h-14 min-w-0 flex-[1_1_320px] items-center gap-2.5 rounded-[var(--radius-control)] bg-page px-3.5 has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-ink",
              fields.url && "outline-2 outline-danger-fg",
            )}>
              <Globe className="size-5 shrink-0 text-faint" aria-hidden="true" />
              <input
                id="run-url"
                type="url"
                required
                placeholder="https://staging.example.com/"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                autoComplete="url"
                aria-invalid={Boolean(fields.url)}
                aria-describedby={fields.url ? "url-err" : "url-hint"}
                className="min-w-0 flex-1 border-0 bg-transparent text-[17px] text-ink outline-none placeholder:text-faint"
              />
            </div>
            <Button type="submit" variant="primary" loading={create.isPending} disabled={!confirmed || !url.trim()} className="min-h-14 flex-[0_1_auto] px-6 text-base">
              <Play aria-hidden="true" />
              Start exploring
            </Button>
          </div>
          {fields.url ? (
            <div id="url-err" role="alert" className="mt-2 px-1 text-xs font-semibold text-danger-fg">{fields.url}</div>
          ) : (
            <span id="url-hint" className="sr-only">The agent finds the login page from here.</span>
          )}

          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2.5 px-1 pt-3.5">
            <EnvironmentPicker value={environment} onChange={setEnvironment} error={fields.environment} />
            <span className="inline-flex items-center gap-2 text-[13px] text-muted" title={estimateTitle} aria-live="polite">
              <Clock className="size-3.5 shrink-0" aria-hidden="true" />
              {estimateText}
            </span>
          </div>

          <div className="mt-3.5 border-t border-line px-1 pt-3.5">
            <label className="flex cursor-pointer items-start gap-2.5 text-[13px] text-muted">
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(e) => setConfirmed(e.target.checked)}
                className="mt-0.5 size-[18px] shrink-0 cursor-pointer accent-ink"
                aria-invalid={Boolean(fields.staging_confirmed)}
                aria-describedby={fields.staging_confirmed ? "confirm-err" : undefined}
              />
              <span>
                <span className="font-[650] text-ink">This is a test or staging environment.</span> The account and data may be changed by the agent.
                {!confirmed ? <span className="text-faint"> Tick this to start.</span> : null}
              </span>
            </label>
            {fields.staging_confirmed ? <div id="confirm-err" role="alert" className="mt-2 text-xs font-semibold text-danger-fg">{fields.staging_confirmed}</div> : null}
          </div>
        </Card>

        {create.isError && !Object.keys(fields).length ? <ErrorState error={create.error} /> : null}

        <Section
          icon={<UserRound className="size-[18px]" />}
          title="Test account"
          note="optional"
          summary={accountSummary}
          open={accountOpen}
          onToggle={() => setAccountOpen((o) => !o)}
          forceOpen={accountError}
        >
          <div className="flex flex-wrap gap-3">
            <Field label="Username or email" className="flex-[1_1_240px]" error={fields.username}>
              {({ id, describedBy, invalid }) => (
                <Input id={id} value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="off" aria-describedby={describedBy} aria-invalid={invalid} />
              )}
            </Field>
            <Field label="Password" className="flex-[1_1_240px]" error={fields.password ?? fields.form}>
              {({ id, describedBy, invalid }) => (
                <Input id={id} type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" aria-describedby={describedBy} aria-invalid={invalid} />
              )}
            </Field>
          </div>
          <div className="mt-3 flex items-start gap-2.5 text-[13px] text-muted">
            <Lock className="mt-0.5 size-4 shrink-0 text-faint" aria-hidden="true" />
            <span>Stored encrypted and used only for this run. Leave both empty to explore public pages only. If an OTP, captcha or bot check appears, the agent pauses and waits for you.</span>
          </div>
        </Section>

        <Section
          icon={<SlidersHorizontal className="size-[18px]" />}
          title="Settings"
          note="the defaults suit most sites"
          summary={settingsSummary}
          open={settingsOpen}
          onToggle={() => setSettingsOpen((o) => !o)}
          forceOpen={settingsError}
        >
          <div className="mb-[18px] flex flex-wrap gap-3">
            <NumberField label="Max pages" value={maxPages} onChange={setMaxPages} min={1} max={500} error={fields["limits.max_pages"]} />
            <NumberField label="Max depth" value={maxDepth} onChange={setMaxDepth} min={1} max={10} error={fields["limits.max_depth"]} />
            <NumberField label="Public pages before login" value={maxPublic} onChange={setMaxPublic} min={0} max={50} error={fields["limits.max_public"]} />
          </div>
          <div className="flex flex-col gap-1.5">
            <SwitchRow checked={vision} onCheckedChange={setVision} label="Look at screenshots" description="Reads what a user sees, in addition to the page structure." />
            <SwitchRow checked={clicks} onCheckedChange={setClicks} label="Open menus that need a click" description="Finds pages behind JavaScript menus. Never clicks logout, delete or pay." />
            <SwitchRow checked={publicPages} onCheckedChange={setPublicPages} label="Explore public pages first" description="Pages anyone can open (About, other sign-in pages) count towards the page limit." />
          </div>
          <NeverTouch words={words} setWords={setWords} />
          <div className="mt-[18px]">
            <Field label="What should the agent know about this app? (optional)" hint="Rules written here are used as business_doc facts. Without it, results the agent can not see are guessed and checked by the first run." error={fields.business_context}>
              {({ id, describedBy }) => (
                <Textarea id={id} rows={3} maxLength={20000} value={context} onChange={(e) => setContext(e.target.value)} aria-describedby={describedBy} placeholder="e.g. Back-office app for a small shop. Admins manage users and orders. Reports are read-only." />
              )}
            </Field>
          </div>
        </Section>

        <ol className="m-0 mt-3 grid list-none grid-cols-[repeat(auto-fit,minmax(170px,1fr))] gap-4 p-0" aria-label="What happens next">
          {STEPS.map(([t, d], i) => (
            <li key={t} className="flex gap-3">
              <div className="flex size-7 shrink-0 items-center justify-center rounded-full bg-ink text-[13px] font-bold text-white" aria-hidden="true">{i + 1}</div>
              <div className="text-sm">
                <div className="font-[650]">{t}</div>
                <div className="text-[13px] text-muted">{d}</div>
              </div>
            </li>
          ))}
        </ol>
      </div>
    </form>
  );
}
