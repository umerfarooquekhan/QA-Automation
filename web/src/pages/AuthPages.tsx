import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Camera, Check, Eye, EyeOff, Lock, Mail, ShieldCheck, TriangleAlert, User, UserRoundCheck } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent, type InputHTMLAttributes, type ReactNode } from "react";
import { Link, Navigate, useSearchParams } from "react-router";
import { ApiError, api } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { cn } from "@/lib/cn";

/** Only paths inside the app: never send the user to another site after logging in. */
function safeNext(next: string | null) {
  // a browser reads a backslash like "/", so "/" + backslash + "evil.com" would leave the site: none allowed
  const inside = Boolean(next) && /^\/(?!\/)[^\\\u0000-\u001f]*$/.test(next!);
  return inside && !/^\/(login|signup|verify-email)/.test(next!) ? next! : "/";
}

function Logo({ dark = false }: { dark?: boolean }) {
  return (
    <a href="/landing/" className={cn("inline-flex items-center gap-3 no-underline", dark ? "text-white" : "text-ink")}>
      <svg width="36" height="36" viewBox="0 0 40 40" aria-hidden="true">
        <rect width="40" height="40" rx="12" fill={dark ? "#1f1f1d" : "#0b0b0a"} />
        <path d="M17 7.5 C17.9 13.6 19.4 15.1 25.5 16 C19.4 16.9 17.9 18.4 17 24.5 C16.1 18.4 14.6 16.9 8.5 16 C14.6 15.1 16.1 13.6 17 7.5 Z" fill="#ffffff" />
        <path d="M29 7 C29.35 9.4 29.95 10 32.3 10.35 C29.95 10.7 29.35 11.3 29 13.7 C28.65 11.3 28.05 10.7 25.7 10.35 C28.05 10 28.65 9.4 29 7 Z" fill="#b9b9b6" />
        <circle cx="28.5" cy="28.5" r="6.5" fill="#7ce3a8" />
        <path d="M25.6 28.6 L27.7 30.7 L31.5 26.6" fill="none" stroke="#0b0b0a" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      <span className="font-display text-[21px] font-bold tracking-[-0.02em]">Proofrun</span>
    </a>
  );
}

const EXAMPLE_PAGES: [string, number][] = [
  ["/login", 9],
  ["/dashboard", 4],
  ["/admin/users", 7],
  ["/leave/list", 3],
  ["/recruitment/candidates", 7],
];
const STEP_MS = 1400;
const HOLD_STEPS = 3; // the finished run stays on screen a little longer before it starts again

/** Which page the example run is on: 0..n-1 = reading that page, n = finished. Still for people who prefer less motion. */
function useExampleStep(n: number) {
  const [tick, setTick] = useState(() => (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ? n : 0));
  useEffect(() => {
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    const t = window.setInterval(() => setTick((x) => (x + 1) % (n + 1 + HOLD_STEPS)), STEP_MS);
    return () => window.clearInterval(t);
  }, [n]);
  return Math.min(tick, n);
}

/** An example run that plays in a loop: what the agent does, shown instead of told. */
function ExampleRun() {
  const n = EXAMPLE_PAGES.length;
  const step = useExampleStep(n);
  const finished = step >= n;
  const written = EXAMPLE_PAGES.slice(0, step).reduce((sum, [, c]) => sum + c, 0);
  return (
    <div className="w-full max-w-[480px] overflow-hidden rounded-2xl border border-side-line bg-side-card shadow-[0_30px_80px_rgba(0,0,0,0.45)]" aria-hidden="true">
      <div className="flex items-center gap-3 border-b border-side-line px-4 py-3">
        <div className="flex gap-1.5">
          <span className="size-2.5 rounded-full bg-side-badge-line" />
          <span className="size-2.5 rounded-full bg-side-badge-line" />
          <span className="size-2.5 rounded-full bg-side-badge-line" />
        </div>
        <div className="flex min-w-0 flex-1 items-center gap-2 rounded-md bg-side-active px-2.5 py-1 font-mono text-[11.5px] text-side-muted">
          <Lock className="size-3 shrink-0" strokeWidth={2} />
          <span className="truncate">staging.yourapp.com</span>
        </div>
        <span className="shrink-0 rounded-full border border-side-badge-line px-2 py-0.5 text-[10px] font-semibold tracking-[0.08em] text-side-muted uppercase">Example</span>
      </div>

      <div className="px-5 pt-4 pb-5">
        <div className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <span className={cn("size-2 shrink-0 rounded-full bg-[#7ce3a8]", !finished && "animate-pulse-dot")} />
            <span className="text-[13px] font-semibold text-white">{finished ? "Exploration finished" : "Exploring pages"}</span>
          </div>
          <span className="font-mono text-xs text-side-muted tabular-nums">{Math.min(step + (finished ? 0 : 1), n)} / {n} pages</span>
        </div>
        <div className="mt-3 h-1 overflow-hidden rounded-full bg-side-active">
          <div className="h-full rounded-full bg-[#7ce3a8] transition-[width] duration-700 ease-out" style={{ width: `${Math.max(4, (step / n) * 100)}%` }} />
        </div>

        <ul className="m-0 mt-4 flex list-none flex-col gap-1.5 p-0">
          {EXAMPLE_PAGES.map(([path, cases], i) => {
            const done = i < step;
            const active = i === step;
            return (
              <li
                key={path}
                className={cn(
                  "flex items-center gap-3 rounded-[10px] px-3 py-2.5 transition-colors duration-500",
                  active ? "bg-side-active" : "bg-transparent",
                )}
              >
                <span className="relative flex size-5 shrink-0 items-center justify-center">
                  {done ? (
                    <span className="flex size-5 items-center justify-center rounded-full bg-[#7ce3a8] animate-[rise_0.35s_ease-out_both]">
                      <Check className="size-3 text-[#0b0b0a]" strokeWidth={3} />
                    </span>
                  ) : active ? (
                    <span className="size-4 rounded-full border-2 border-side-badge-line border-t-[#7ce3a8] animate-spin" />
                  ) : (
                    <span className="size-4 rounded-full border border-dashed border-side-badge-line" />
                  )}
                </span>
                <span className={cn("min-w-0 flex-1 truncate font-mono text-[12.5px] transition-colors duration-500", done || active ? "text-side-text" : "text-side-muted/60")}>{path}</span>
                <span className={cn("shrink-0 text-xs tabular-nums transition-colors duration-500", done ? "text-side-soft" : "text-side-muted/60")}>
                  {done ? `${cases} test cases` : active ? "Reading page" : "Queued"}
                </span>
              </li>
            );
          })}
        </ul>

        <div className="mt-4 flex items-center justify-between gap-3 border-t border-side-line pt-3.5 text-xs">
          <span className="text-side-soft">
            <span className="font-semibold text-white tabular-nums">{written}</span> test cases written
          </span>
          <span className="inline-flex items-center gap-1.5 text-side-muted">
            <ShieldCheck className="size-3.5 text-[#7ce3a8]" strokeWidth={2} />
            0 changes made to your data
          </span>
        </div>
      </div>
    </div>
  );
}

const PROMISES: [typeof ShieldCheck, string][] = [
  [ShieldCheck, "Never deletes, buys or logs out on your site"],
  [UserRoundCheck, "Pauses for OTP and captcha, you finish them live"],
  [Camera, "Proof for every result: checks, screenshots, video"],
];

function BrandPanel({ title, text }: { title: string; text: string }) {
  return (
    <aside className="on-dark relative hidden flex-col justify-between overflow-hidden bg-side px-12 py-10 text-white lg:flex xl:px-16">
      <div
        className="pointer-events-none absolute inset-0 opacity-[0.35]"
        style={{ backgroundImage: "radial-gradient(rgb(255 255 255 / 0.09) 1px, transparent 1px)", backgroundSize: "22px 22px" }}
        aria-hidden="true"
      />
      <div className="relative">
        <Logo dark />
      </div>
      <div className="relative flex flex-col gap-9 py-10">
        <div className="animate-rise">
          <h2 className="m-0 max-w-[480px] font-display text-[44px] leading-[1.06] font-bold tracking-[-0.03em] whitespace-pre-line">{title}</h2>
          <p className="m-0 mt-4 max-w-[440px] text-[17px] leading-relaxed text-side-text">{text}</p>
        </div>
        <ExampleRun />
      </div>
      <ul className="relative m-0 flex list-none flex-col gap-3 p-0">
        {PROMISES.map(([Icon, t]) => (
          <li key={t} className="flex items-center gap-3 text-sm text-side-soft">
            <Icon className="size-4 shrink-0 text-[#7ce3a8]" strokeWidth={1.8} aria-hidden="true" />
            {t}
          </li>
        ))}
      </ul>
    </aside>
  );
}

function AuthLayout({ panelTitle, panelText, title, subtitle, children, footer }: {
  panelTitle: string; panelText: string; title: string; subtitle: ReactNode; children: ReactNode; footer: ReactNode;
}) {
  return (
    <div className="grid min-h-screen bg-surface lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
      <BrandPanel title={panelTitle} text={panelText} />
      <main className="flex flex-col px-6 py-8 sm:px-10">
        <div className="lg:hidden">
          <Logo />
        </div>
        <div className="mx-auto flex w-full max-w-[400px] flex-1 flex-col justify-center py-10">
          <div className="animate-rise">
            <h1 className="m-0 font-display text-[34px] leading-tight font-bold tracking-[-0.025em] text-ink">{title}</h1>
            <p className="m-0 mt-2 text-[15px] leading-relaxed text-muted">{subtitle}</p>
          </div>
          <div className="mt-8 animate-rise" style={{ animationDelay: "0.08s" }}>
            {children}
          </div>
          <p className="m-0 mt-8 text-center text-sm text-muted animate-rise" style={{ animationDelay: "0.16s" }}>
            {footer}
          </p>
        </div>
      </main>
    </div>
  );
}

function TextInput({ icon: Icon, label, id, error, hint, right, ...props }: InputHTMLAttributes<HTMLInputElement> & {
  icon: typeof Mail; label: string; id: string; error?: string; hint?: ReactNode; right?: ReactNode;
}) {
  const describedBy = [hint ? `${id}-hint` : null, error ? `${id}-err` : null].filter(Boolean).join(" ") || undefined;
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={id} className="text-[13px] font-semibold text-ink">
        {label}
      </label>
      <div className="relative">
        <Icon className="pointer-events-none absolute top-1/2 left-3.5 size-[18px] -translate-y-1/2 text-faint" strokeWidth={1.8} aria-hidden="true" />
        <input
          id={id}
          aria-invalid={Boolean(error)}
          aria-describedby={describedBy}
          className={cn(
            "box-border min-h-12 w-full rounded-xl border border-line-strong bg-surface pr-3 pl-11 text-[15px] text-ink transition-[border-color,box-shadow] placeholder:text-faint",
            "hover:border-[#bdb9b0] focus:border-ink focus:shadow-[0_0_0_4px_rgb(17_17_16/0.08)] focus:outline-none aria-[invalid=true]:border-danger-fg",
            right ? "pr-12" : "",
          )}
          {...props}
        />
        {right ? <div className="absolute top-1/2 right-1.5 -translate-y-1/2">{right}</div> : null}
      </div>
      {hint ? <div id={`${id}-hint`}>{hint}</div> : null}
      {error ? (
        <span id={`${id}-err`} role="alert" className="text-xs font-semibold text-danger-fg">
          {error}
        </span>
      ) : null}
    </div>
  );
}

function PasswordInput(props: Omit<Parameters<typeof TextInput>[0], "icon" | "type" | "right">) {
  const [show, setShow] = useState(false);
  return (
    <TextInput
      {...props}
      icon={Lock}
      type={show ? "text" : "password"}
      right={
        <button
          type="button"
          onClick={() => setShow((s) => !s)}
          aria-label={show ? "Hide password" : "Show password"}
          aria-pressed={show}
          className="flex size-10 cursor-pointer items-center justify-center rounded-lg border-0 bg-transparent text-faint hover:bg-track hover:text-ink"
        >
          {show ? <EyeOff className="size-[18px]" strokeWidth={1.8} aria-hidden="true" /> : <Eye className="size-[18px]" strokeWidth={1.8} aria-hidden="true" />}
        </button>
      }
    />
  );
}

/** 0-4 by length and kinds of characters: a nudge, not a rule (the rule is 8+ characters). */
function strength(pw: string) {
  if (pw.length < 8) return pw ? 1 : 0;
  const kinds = [/[a-z]/, /[A-Z]/, /\d/, /[^A-Za-z0-9]/].filter((r) => r.test(pw)).length;
  return Math.min(4, 1 + (pw.length >= 12 ? 1 : 0) + (kinds >= 3 ? 2 : kinds >= 2 ? 1 : 0));
}
const STRENGTH = [
  ["", ""],
  ["Too short", "bg-danger-fg"],
  ["Weak", "bg-[#c2410c]"],
  ["Good", "bg-[#2f9e62]"],
  ["Strong", "bg-[#16794a]"],
];

function StrengthMeter({ password }: { password: string }) {
  const s = strength(password);
  return (
    <div className="flex items-center gap-3" aria-live="polite">
      <div className="flex flex-1 gap-1.5" aria-hidden="true">
        {[1, 2, 3, 4].map((i) => (
          <span key={i} className={cn("h-1 flex-1 rounded-full transition-colors duration-300", i <= s ? STRENGTH[s][1] : "bg-track")} />
        ))}
      </div>
      <span className="shrink-0 text-right text-xs font-semibold whitespace-nowrap text-faint">{password ? STRENGTH[s][0] : "8+ characters"}</span>
    </div>
  );
}

function SubmitButton({ pending, disabled, children }: { pending: boolean; disabled: boolean; children: ReactNode }) {
  return (
    <button
      type="submit"
      disabled={disabled || pending}
      className="group mt-2 inline-flex min-h-12 w-full cursor-pointer items-center justify-center gap-2 rounded-xl border-0 bg-ink px-5 text-[15px] font-semibold text-white transition-[transform,background-color] hover:bg-[#2a2a28] active:scale-[0.99] disabled:cursor-not-allowed disabled:bg-track disabled:text-faint"
    >
      {pending ? (
        <span className="size-4 animate-spin rounded-full border-2 border-white/30 border-t-white" aria-hidden="true" />
      ) : null}
      {children}
      {!pending ? <ArrowRight className="size-4 transition-transform group-hover:translate-x-0.5 group-disabled:translate-x-0" aria-hidden="true" /> : null}
    </button>
  );
}

function FormError({ error }: { error: unknown }) {
  if (!error) return null;
  const msg = error instanceof ApiError ? error.message : "Something went wrong. Try again.";
  return (
    <div role="alert" className="mb-5 flex items-start gap-2.5 rounded-xl border border-danger-line bg-danger-bg px-3.5 py-3 text-[13.5px] font-semibold text-danger-fg animate-shake">
      <TriangleAlert className="mt-0.5 size-4 shrink-0" strokeWidth={2} aria-hidden="true" />
      <span>{msg}</span>
    </div>
  );
}

function useAuthSubmit(fn: () => Promise<unknown>) {
  const qc = useQueryClient();
  const [params] = useSearchParams();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      qc.clear(); // nothing from another account stays in the cache
      window.location.assign(safeNext(params.get("next")));
    },
  });
}

function withNext(path: string, next: string | null) {
  return next ? `${path}?next=${encodeURIComponent(next)}` : path;
}

export function LoginPage() {
  const me = useMe();
  const [params] = useSearchParams();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const submit = useAuthSubmit(() => api.login(email.trim(), password));
  if (me.data?.user || me.data?.auth_required === false) return <Navigate to={safeNext(params.get("next"))} replace />;

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    submit.mutate();
  };
  return (
    <AuthLayout
      panelTitle={"Paste a URL.\nGet a tested app."}
      panelText="Proofrun explores your staging site, writes the test cases and runs them, with a screenshot and a clear reason for every result."
      title="Welcome back"
      subtitle="Log in to see your test plans and results."
      footer={
        <>
          New to Proofrun?{" "}
          <Link to={withNext("/signup", params.get("next"))} className="font-semibold text-ink underline-offset-4 hover:underline">
            Create a free account
          </Link>
        </>
      }
    >
      <form onSubmit={onSubmit} className="flex flex-col gap-5" noValidate>
        <FormError key={submit.failureCount} error={submit.error} />
        <TextInput id="login-email" icon={Mail} label="Work email" type="email" autoComplete="email" placeholder="you@company.com" autoFocus required value={email} onChange={(e) => setEmail(e.target.value)} />
        <PasswordInput id="login-password" label="Password" autoComplete="current-password" placeholder="Your password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        <SubmitButton pending={submit.isPending} disabled={!email.trim() || !password}>
          Log in
        </SubmitButton>
      </form>
    </AuthLayout>
  );
}

export function SignupPage() {
  const me = useMe();
  const [params] = useSearchParams();
  const config = useQuery({ queryKey: ["auth-config"], queryFn: api.authConfig, staleTime: 60_000 });
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const submit = useAuthSubmit(() => api.signup(email.trim(), password, name.trim()));
  if (me.data?.user || me.data?.auth_required === false) return <Navigate to={safeNext(params.get("next"))} replace />;

  const free = config.data?.free_credits ?? 0;
  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (password.length >= 8) submit.mutate();
  };
  return (
    <AuthLayout
      panelTitle="Start testing your app today."
      panelText="Create a free account, paste your staging URL and get your first test plan in minutes."
      title="Create your account"
      subtitle={
        free > 0 ? (
          <>
            {config.data?.email_verification ? "Confirm your email and start with " : "Start with "}
            <span className="font-semibold text-ink">{free} free credits</span>. No card needed. 1 credit is 1 page explored or 1 test run.
          </>
        ) : (
          "Test your web app before every release."
        )
      }
      footer={
        <>
          Already have an account?{" "}
          <Link to={withNext("/login", params.get("next"))} className="font-semibold text-ink underline-offset-4 hover:underline">
            Log in
          </Link>
        </>
      }
    >
      <form onSubmit={onSubmit} className="flex flex-col gap-5" noValidate>
        <FormError key={submit.failureCount} error={submit.error} />
        <TextInput id="signup-name" icon={User} label="Full name" autoComplete="name" placeholder="Your name" autoFocus value={name} onChange={(e) => setName(e.target.value)} />
        <TextInput id="signup-email" icon={Mail} label="Work email" type="email" autoComplete="email" placeholder="you@company.com" required value={email} onChange={(e) => setEmail(e.target.value)} />
        <PasswordInput
          id="signup-password"
          label="Password"
          autoComplete="new-password"
          placeholder="Create a password"
          required
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          hint={<StrengthMeter password={password} />}
        />
        <SubmitButton pending={submit.isPending} disabled={!email.trim() || password.length < 8}>
          Create account
        </SubmitButton>
        <p className="m-0 text-center text-xs leading-relaxed text-faint">
          By creating an account you agree to the{" "}
          <a href="/landing/terms.html" target="_blank" rel="noreferrer" className="text-muted underline underline-offset-2">Terms</a> and{" "}
          <a href="/landing/privacy.html" target="_blank" rel="noreferrer" className="text-muted underline underline-offset-2">Privacy Policy</a>.
        </p>
      </form>
    </AuthLayout>
  );
}

/** Logged in, but the email address is not confirmed yet: the app stays closed until the link is opened. */
export function VerifyEmailNotice({ email }: { email: string }) {
  const qc = useQueryClient();
  const me = useMe();
  const resend = useMutation({ mutationFn: api.resendVerification });
  const logout = useMutation({
    mutationFn: api.logout,
    onSuccess: () => {
      qc.clear();
      window.location.assign("/login");
    },
  });
  return (
    <AuthLayout
      panelTitle="One step left."
      panelText="We confirm every email address, so free credits go to real people and your results stay yours."
      title="Check your inbox"
      subtitle={
        <>
          We sent a link to <span className="font-semibold text-ink">{email}</span>. Open it to start using Proofrun and get your free credits.
        </>
      }
      footer={
        <button type="button" onClick={() => logout.mutate()} className="cursor-pointer border-0 bg-transparent p-0 font-semibold text-ink underline-offset-4 hover:underline">
          Use another account
        </button>
      }
    >
      <div className="flex flex-col gap-5">
        <FormError key={resend.failureCount} error={resend.error} />
        {resend.isSuccess ? (
          <div role="status" className="flex items-start gap-2.5 rounded-xl border border-line bg-surface px-3.5 py-3 text-[13.5px] font-semibold text-ink">
            <Check className="mt-0.5 size-4 shrink-0" strokeWidth={2} aria-hidden="true" />
            <span>Sent again. It can take a minute; look in the spam folder too.</span>
          </div>
        ) : null}
        <button
          type="button"
          onClick={() => me.refetch()}
          disabled={me.isFetching}
          className="inline-flex min-h-12 w-full cursor-pointer items-center justify-center gap-2 rounded-xl border-0 bg-ink px-5 text-[15px] font-semibold text-white hover:bg-[#2a2a28] disabled:cursor-not-allowed disabled:bg-track disabled:text-faint"
        >
          I opened the link
        </button>
        <button
          type="button"
          onClick={() => resend.mutate()}
          disabled={resend.isPending}
          className="inline-flex min-h-12 w-full cursor-pointer items-center justify-center rounded-xl border border-line-strong bg-surface px-5 text-[15px] font-semibold text-ink hover:border-ink disabled:cursor-not-allowed disabled:text-faint"
        >
          {resend.isPending ? "Sending ..." : "Send the email again"}
        </button>
      </div>
    </AuthLayout>
  );
}

/** /verify-email?token=... : the link from the email. Confirms the address, logs this browser in, opens the app. */
export function VerifyEmailPage() {
  const qc = useQueryClient();
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const verify = useMutation({
    mutationFn: () => api.verifyEmail(token),
    onSuccess: () => {
      qc.clear();
      window.setTimeout(() => window.location.assign("/"), 1200);
    },
  });
  const asked = useRef(false); // a link works once: never send it twice (React runs effects twice in development)
  useEffect(() => {
    if (token && !asked.current) {
      asked.current = true;
      verify.mutate();
    }
  }, [token]); // eslint-disable-line react-hooks/exhaustive-deps
  const failed = !token || verify.isError;
  return (
    <AuthLayout
      panelTitle={"Paste a URL.\nGet a tested app."}
      panelText="Proofrun explores your staging site, writes the test cases and runs them, with a screenshot and a clear reason for every result."
      title={verify.isSuccess ? "Email confirmed" : failed ? "This link did not work" : "Confirming your email ..."}
      subtitle={
        verify.isSuccess
          ? "Your account is ready. Opening Proofrun ..."
          : failed
            ? "Links work once and for 24 hours. Log in and we send you a new one."
            : "One moment."
      }
      footer={
        <Link to="/login" className="font-semibold text-ink underline-offset-4 hover:underline">
          Go to log in
        </Link>
      }
    >
      {verify.isError ? <FormError error={verify.error} /> : null}
    </AuthLayout>
  );
}
