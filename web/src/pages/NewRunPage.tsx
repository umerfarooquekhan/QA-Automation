import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Check, ChevronDown, Copy, Globe, Lock, Plus, ShieldCheck, SlidersHorizontal, TriangleAlert, UserRound, X } from "lucide-react";
import { useEffect, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { useHeader } from "@/app/header-context";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Field, Input, Textarea } from "@/components/ui/field";
import { ErrorState } from "@/components/ui/states";
import { SwitchRow } from "@/components/ui/switch";
import { api, ApiError, type Environment, type RunCreate, type SiteCheck } from "@/lib/api";
import { cn } from "@/lib/cn";
import { useMe } from "@/lib/auth";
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

function CopyLine({ label, value }: { label: string; value: string }) {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    void navigator.clipboard?.writeText(value).then(() => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    });
  };
  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-[13px] text-muted">{label}</span>
      <div className="flex items-stretch gap-2">
        <code className="min-w-0 flex-1 rounded-[var(--radius-control)] border border-line bg-surface-muted px-3 py-2.5 font-mono text-[12.5px] break-all text-ink">{value}</code>
        <Button type="button" onClick={copy} aria-label={`Copy: ${label}`} className="shrink-0">
          {copied ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
    </div>
  );
}

/** The agent logs in, fills forms and clicks buttons: a site is confirmed as the user's own once, before the first run. */
function OwnershipCard({ site, onVerify, verifying, error }: { site: SiteCheck; onVerify: () => void; verifying: boolean; error: unknown }) {
  return (
    <Card padding="none" className="flex flex-col gap-4 border-banner-line p-6" role="group" aria-label="Confirm this site is yours">
      <div className="flex items-start gap-3">
        <ShieldCheck className="mt-0.5 size-5 shrink-0 text-banner-icon" aria-hidden="true" />
        <div className="flex flex-col gap-1">
          <h2 className="m-0 text-base font-[650] text-ink">Confirm that {site.host} is your site</h2>
          <p className="m-0 text-[13px] leading-relaxed text-muted">
            Proofrun signs in, fills forms and clicks buttons, so it only runs on sites you control. Do one of these once, then click Check. You can remove it afterwards.
          </p>
        </div>
      </div>
      <CopyLine label="Option 1: put a text file at this address, with the code below as its content" value={site.file_url ?? ""} />
      <CopyLine label="The code" value={site.code ?? ""} />
      <CopyLine label="Option 2: or add this tag inside <head> of the start page" value={site.meta_tag ?? ""} />
      {error ? <ErrorState error={error} /> : null}
      <div className="flex flex-wrap items-center gap-3">
        <Button type="button" variant="primary" onClick={onVerify} loading={verifying}>
          Check
        </Button>
        <span className="text-[13px] text-muted">Just trying Proofrun? Public practice sites such as saucedemo.com need no confirmation.</span>
      </div>
    </Card>
  );
}

function EnvironmentPicker({ value, onChange, error }: { value: Environment; onChange: (v: Environment) => void; error?: string }) {
  return (
    <fieldset className="m-0 flex min-w-0 flex-col gap-2 border-0 p-0">
      <legend className="mb-2 p-0 text-sm font-[650] text-ink">Environment</legend>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {ENVIRONMENTS.map((e) => {
          const disabled = e.value === "production";
          const checked = value === e.value;
          return (
            <label
              key={e.value}
              title={disabled ? "Production is blocked on purpose. The agent fills forms and clicks buttons, so it only runs on test data." : undefined}
              className={cn(
                "inline-flex min-h-11 items-center justify-center gap-1.5 rounded-[var(--radius-control)] border bg-surface px-3 text-sm has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-ink",
                disabled ? "cursor-not-allowed border-dashed border-line-strong bg-surface-muted text-faint"
                  : checked ? "cursor-pointer border-ink font-[650] text-ink shadow-[inset_0_0_0_0.5px_var(--color-ink)]"
                  : "cursor-pointer border-line text-muted hover:border-line-strong hover:text-ink",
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
              {disabled ? <Lock className="size-3.5" aria-hidden="true" /> : null}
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
function Section({ icon, title, note, summary, open, onToggle, forceOpen, badge, action, extra, children }: {
  icon: ReactNode; title: string; note?: string; summary: ReactNode; open: boolean; onToggle: () => void; forceOpen?: boolean;
  badge?: ReactNode; action?: string; extra?: ReactNode; children: ReactNode;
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
        className="flex min-h-[72px] w-full cursor-pointer items-center gap-3.5 border-0 bg-transparent px-6 py-4 text-left text-ink"
      >
        <span className="inline-flex size-10 shrink-0 items-center justify-center rounded-[var(--radius-control)] bg-track" aria-hidden="true">{icon}</span>
        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="text-[15px] font-[650]">
            {title} {note ? <span className="font-normal text-faint">· {note}</span> : null}
          </span>
          <span className="truncate text-sm text-muted">{summary}</span>
        </span>
        {badge}
        {action ? (
          <span className="inline-flex min-h-10 shrink-0 items-center rounded-[var(--radius-control)] border border-line-strong bg-surface px-3.5 text-sm font-medium">
            {shown ? "Done" : action}
          </span>
        ) : (
          <ChevronDown className={cn("size-4 shrink-0 text-muted transition-transform", shown && "rotate-180")} aria-hidden="true" />
        )}
      </button>
      {extra && !shown ? <div className="px-6 pb-5">{extra}</div> : null}
      {shown ? <div id={bodyId} className="border-t border-track px-6 pt-5 pb-6">{children}</div> : null}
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
  ["Login page first", "Tests for sign-in are written before the agent logs in."],
  ["Page by page", "Each page is opened, read and turned into test cases."],
  ["You step in when needed", "On an OTP or captcha it pauses and waits for you."],
  ["Review and run", "Untick what you don't need, then run the plan."],
];

export function NewRunPage() {
  useHeader(
    [{ label: "New exploration" }],
    <>
      <a href="/landing/#how" className="hidden rounded-[var(--radius-control)] px-2.5 py-2 text-sm text-muted no-underline hover:text-ink sm:inline-flex">How it works</a>
      <Link to="/" className="inline-flex min-h-10 items-center rounded-[var(--radius-control)] border border-line-strong bg-surface px-3.5 text-sm font-medium text-ink no-underline hover:bg-surface-muted">Past explorations</Link>
    </>,
  );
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
  const [accountOpen, setAccountOpen] = useState(true);
  const [settingsOpen, setSettingsOpen] = useState(false);

  const me = useMe();
  const health = useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 15_000 });
  const debouncedPages = useDebounced(maxPages, 400);
  const est = useQuery({
    queryKey: ["estimate", debouncedPages],
    queryFn: () => api.estimate(debouncedPages),
    enabled: debouncedPages >= 1 && debouncedPages <= 500,
  });

  // may this workspace explore this site? (asked once the address looks complete)
  const siteUrl = useDebounced(url.trim(), 500);
  const siteKnown = /^https?:\/\/[^\s/]+\.[^\s/]+/i.test(siteUrl) || /^https?:\/\/(localhost|\[)/i.test(siteUrl);
  const site = useQuery({ queryKey: ["site-check", siteUrl], queryFn: () => api.siteCheck(siteUrl), enabled: siteKnown, retry: false });
  const verifySite = useMutation({
    mutationFn: () => api.siteVerify(siteUrl),
    onSuccess: (data) => qc.setQueryData(["site-check", siteUrl], data),
  });
  useEffect(() => verifySite.reset(), [siteUrl]); // eslint-disable-line react-hooks/exhaustive-deps -- an old "not found" is about another site
  const needsOwnership = Boolean(siteKnown && site.data && !site.data.verified && siteUrl === url.trim());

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
  const pagesText = Number.isNaN(maxPages) ? "?" : String(maxPages);
  const credits = me.data?.credits;
  const notEnough = credits != null && !Number.isNaN(maxPages) && maxPages > credits;
  const timeText = estimate?.estimate_seconds ? `about ${minutesText(estimate.estimate_seconds)}` : "10-60 s per page";
  const estimateTitle = estimate?.estimate_seconds
    ? `Based on your last ${estimate.based_on_runs} ${estimate.based_on_runs === 1 ? "run" : "runs"}. You can stop at any time.`
    : "An estimate appears after your first finished run. You can stop at any time.";
  const accountSummary = username.trim() ? username.trim() : "Add one so the agent can test pages behind the login too.";
  const chips = [
    `Up to ${pagesText} pages`,
    `${Number.isNaN(maxDepth) ? "?" : maxDepth} clicks deep`,
    vision ? "Reads screenshots" : null,
    clicks ? "Opens menus" : null,
    publicPages ? "Public pages first" : null,
    context.trim() ? "Business context added" : null,
    `Never touches ${BUILT_IN.length + words.length} actions`,
  ].filter(Boolean) as string[];

  return (
    <form onSubmit={submit} noValidate className="contents">
      <div className="mx-auto flex w-full max-w-[1160px] flex-col gap-7 pb-10">
        {health.data && !health.data.worker_online ? (
          <Card tone="warn" padding="sm" role="status">
            <div className="flex items-start gap-2.5 text-[13px] text-banner-fg">
              <TriangleAlert className="mt-0.5 size-4 shrink-0 text-banner-icon" aria-hidden="true" />
              <span>
                <span className="font-[650]">Runs are waiting in the queue right now.</span> You can start one: it begins as soon as a browser is free.
              </span>
            </div>
          </Card>
        ) : null}

        <div className="flex flex-col gap-2">
          <span className="text-xs font-semibold tracking-[0.08em] text-ok-fg uppercase">Step 1 of 2 · Explore</span>
          <h1 className="m-0 font-display text-[34px] leading-[1.15] font-semibold tracking-[-0.02em] text-ink">Explore a site</h1>
          <p className="m-0 max-w-[640px] text-base leading-relaxed text-muted">
            Paste a staging URL. Proofrun opens every page, writes test cases for what it finds, and turns them into a test plan you can run.
          </p>
        </div>

        <div className="flex flex-wrap items-start gap-6">
          <div className="flex min-w-0 flex-[999_1_520px] flex-col gap-4">
            <Card padding="none" className="flex flex-col gap-5 p-6">
              <div className="flex flex-col gap-2">
                <label htmlFor="run-url" className="text-sm font-[650] text-ink">Site URL</label>
                <div className="flex flex-wrap items-stretch gap-2.5">
                  <div className={cn(
                    "flex min-h-[52px] min-w-0 flex-[1_1_320px] items-center gap-2.5 rounded-[var(--radius-control)] border border-line-strong bg-surface px-3.5 shadow-[0_0_0_4px_var(--color-track)] has-[:focus-visible]:border-ink",
                    fields.url && "border-danger-fg",
                  )}>
                    <Globe className="size-[18px] shrink-0 text-faint" aria-hidden="true" />
                    <input
                      id="run-url"
                      type="url"
                      required
                      placeholder="https://staging.yourapp.com"
                      value={url}
                      onChange={(e) => setUrl(e.target.value)}
                      autoComplete="url"
                      aria-invalid={Boolean(fields.url)}
                      aria-describedby={fields.url ? "url-err" : "url-hint"}
                      className="min-w-0 flex-1 border-0 bg-transparent text-base text-ink outline-none placeholder:text-faint"
                    />
                  </div>
                  <Button type="submit" variant="primary" loading={create.isPending} disabled={!confirmed || !url.trim() || needsOwnership || notEnough} className="min-h-[52px] flex-[0_1_auto] px-[22px] text-[15px]">
                    Start exploring
                    <ArrowRight aria-hidden="true" />
                  </Button>
                </div>
                {fields.url ? (
                  <div id="url-err" role="alert" className="text-xs font-semibold text-danger-fg">{fields.url}</div>
                ) : (
                  <span id="url-hint" className="sr-only">The agent finds the login page from here.</span>
                )}
              </div>

              <EnvironmentPicker value={environment} onChange={setEnvironment} error={fields.environment} />

              <div>
                <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-banner-line bg-banner-bg px-4 py-3.5 text-sm leading-normal text-banner-fg">
                  <input
                    type="checkbox"
                    checked={confirmed}
                    onChange={(e) => setConfirmed(e.target.checked)}
                    className="mt-0.5 size-[18px] shrink-0 cursor-pointer accent-ink"
                    aria-invalid={Boolean(fields.staging_confirmed)}
                    aria-describedby={fields.staging_confirmed ? "confirm-err" : undefined}
                  />
                  <span>
                    <span className="font-[650]">I confirm this is a test or staging site.</span> Proofrun may sign in, fill forms and change test data here. It never deletes, pays or logs out.
                  </span>
                </label>
                {fields.staging_confirmed ? <div id="confirm-err" role="alert" className="mt-2 text-xs font-semibold text-danger-fg">{fields.staging_confirmed}</div> : null}
              </div>
            </Card>

            {needsOwnership && site.data ? (
              <OwnershipCard site={site.data} onVerify={() => verifySite.mutate()} verifying={verifySite.isPending} error={verifySite.error} />
            ) : null}
            {siteKnown && site.data?.verified && site.data.required && siteUrl === url.trim() ? (
              <div className="flex items-center gap-2 text-[13px] text-ok-fg" role="status">
                <Check className="size-4" aria-hidden="true" />
                {site.data.demo ? `${site.data.host} is a public practice site: no confirmation needed.` : `${site.data.host} is confirmed as your site.`}
              </div>
            ) : null}

            {create.isError && !Object.keys(fields).length ? <ErrorState error={create.error} /> : null}

            <Section
              icon={<UserRound className="size-[18px]" />}
              title="Test account"
              note="optional"
              summary={accountSummary}
              open={accountOpen}
              onToggle={() => setAccountOpen((o) => !o)}
              forceOpen={accountError}
              badge={<span className="hidden shrink-0 rounded-full bg-ok-bg px-2.5 py-1 text-xs font-semibold text-ok-fg sm:inline-flex">Encrypted</span>}
            >
              <div className="flex flex-wrap gap-3.5">
                <Field label="Username or email" className="flex-[1_1_240px]" error={fields.username}>
                  {({ id, describedBy, invalid }) => (
                    <Input id={id} value={username} onChange={(e) => setUsername(e.target.value)} placeholder="qa@yourapp.com" autoComplete="off" aria-describedby={describedBy} aria-invalid={invalid} />
                  )}
                </Field>
                <Field label="Password" className="flex-[1_1_240px]" error={fields.password ?? fields.form}>
                  {({ id, describedBy, invalid }) => (
                    <Input id={id} type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="Stored encrypted, never shown again" autoComplete="new-password" aria-describedby={describedBy} aria-invalid={invalid} />
                  )}
                </Field>
              </div>
              <div className="mt-3 flex items-start gap-2.5 text-[13px] text-muted">
                <Lock className="mt-0.5 size-4 shrink-0 text-faint" aria-hidden="true" />
                <span>Used only for this run. Leave both empty to explore public pages only. If an OTP, captcha or bot check appears, the agent pauses and waits for you.</span>
              </div>
            </Section>

            <Section
              icon={<SlidersHorizontal className="size-[18px]" />}
              title="Exploration settings"
              summary="The defaults suit most sites."
              open={settingsOpen}
              onToggle={() => setSettingsOpen((o) => !o)}
              forceOpen={settingsError}
              action="Edit"
              extra={
                <ul className="m-0 flex list-none flex-wrap gap-2 p-0" aria-label="Current settings">
                  {chips.map((c) => (
                    <li key={c} className="rounded-full bg-neutral-bg px-3 py-1.5 text-[13px] text-neutral-fg">{c}</li>
                  ))}
                </ul>
              }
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
          </div>

          <aside className="flex min-w-0 flex-[1_1_300px] flex-col gap-4">
            <Card padding="lg" className="flex flex-col gap-4">
              <h2 className="m-0 text-[15px] font-[650]">This exploration</h2>
              <dl className="m-0 flex flex-col gap-3 text-sm">
                <div className="flex justify-between gap-3"><dt className="text-muted">Pages</dt><dd className="m-0 font-[650]">up to {pagesText}</dd></div>
                <div className="flex justify-between gap-3">
                  <dt className="text-muted">Credits</dt>
                  <dd className={cn("m-0 font-[650]", notEnough && "text-danger-fg")}>up to {pagesText}{credits != null ? ` of your ${credits}` : ""}</dd>
                </div>
                {notEnough ? (
                  <p className="m-0 text-[13px] font-semibold text-danger-fg" role="alert">
                    You have {credits} credits: lower "Pages" in the settings below to {credits} or less.
                  </p>
                ) : null}
                <div className="flex justify-between gap-3" title={estimateTitle}>
                  <dt className="text-muted">Time</dt>
                  <dd className="m-0 font-[650]" aria-live="polite">{timeText}</dd>
                </div>
              </dl>
              <p className="m-0 border-t border-track pt-3.5 text-[13px] leading-normal text-faint">Unused credits come back when the run ends.</p>
            </Card>

            <Card padding="lg" className="flex flex-col gap-4">
              <h2 className="m-0 text-[15px] font-[650]">What happens next</h2>
              <ol className="m-0 flex list-none flex-col gap-4 p-0">
                {STEPS.map(([t, d], i) => (
                  <li key={t} className="flex gap-3">
                    <div className="flex size-[26px] shrink-0 items-center justify-center rounded-full bg-ink text-[13px] font-semibold text-white" aria-hidden="true">{i + 1}</div>
                    <div className="flex flex-col gap-0.5">
                      <span className="text-sm font-[650]">{t}</span>
                      <span className="text-[13px] leading-normal text-muted">{d}</span>
                    </div>
                  </li>
                ))}
              </ol>
            </Card>

            <section className="on-dark flex flex-col gap-3 rounded-[var(--radius-card)] bg-side p-[22px] text-side-text">
              <div className="flex items-center gap-2">
                <ShieldCheck className="size-[18px] text-side-ok-fg" strokeWidth={1.8} aria-hidden="true" />
                <h2 className="m-0 text-[15px] font-[650] text-white">Safe by design</h2>
              </div>
              <p className="m-0 text-[13px] leading-relaxed">While exploring, the agent only reads. It never deletes, buys, pays, logs out or changes passwords.</p>
            </section>
          </aside>
        </div>
      </div>
    </form>
  );
}
