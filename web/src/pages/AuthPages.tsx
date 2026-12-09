import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Check, Eye, EyeOff, Lock, Mail, TriangleAlert, User } from "lucide-react";
import { useState, type FormEvent, type InputHTMLAttributes, type ReactNode } from "react";
import { Link, Navigate, useSearchParams } from "react-router";
import { ApiError, api } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { cn } from "@/lib/cn";

/** Only paths inside the app: never send the user to another site after logging in. */
function safeNext(next: string | null) {
  return next && next.startsWith("/") && !next.startsWith("//") && !/^\/(login|signup)/.test(next) ? next : "/";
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

const PROMISES: [string, string][] = [
  ["Test cases from your real pages,", "not a template."],
  ["Re-run in one click", "after every release."],
  ["Safe on staging:", "never deletes, buys or logs out."],
];

function BrandPanel({ title, text }: { title: string; text: string }) {
  return (
    <aside className="on-dark relative hidden flex-col justify-between gap-10 overflow-hidden bg-side px-12 py-10 text-white lg:flex xl:px-16">
      <div
        className="pointer-events-none absolute inset-0 opacity-[0.35]"
        style={{ backgroundImage: "radial-gradient(rgb(255 255 255 / 0.09) 1px, transparent 1px)", backgroundSize: "22px 22px" }}
        aria-hidden="true"
      />
      <div className="relative">
        <Logo dark />
      </div>
      <div className="relative flex max-w-[560px] flex-col gap-5 animate-rise">
        <span className="text-xs font-semibold tracking-[0.1em] text-[#7ce3a8] uppercase">AI QA for web apps</span>
        <h2 className="m-0 font-display text-[52px] leading-[1.05] font-bold tracking-[-0.03em] whitespace-pre-line">{title}</h2>
        <p className="m-0 text-[17px] leading-relaxed text-side-soft">{text}</p>
        <ul className="m-0 mt-3 flex list-none flex-col gap-3.5 p-0">
          {PROMISES.map(([strong, rest]) => (
            <li key={strong} className="flex items-start gap-3 text-[15px] leading-normal text-side-text">
              <Check className="mt-0.5 size-5 shrink-0 text-[#7ce3a8]" strokeWidth={2} aria-hidden="true" />
              <span>
                <span className="font-semibold text-white">{strong}</span> {rest}
              </span>
            </li>
          ))}
        </ul>
      </div>
      <p className="relative m-0 text-[13px] text-side-muted">Your runs, test plans and reports stay saved in your workspace.</p>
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
            Start with <span className="font-semibold text-ink">{free} free credits</span>. No card needed. 1 credit is 1 page explored or 1 test run.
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
          <a href="/landing/#terms" className="text-muted underline underline-offset-2">Terms</a> and{" "}
          <a href="/landing/#privacy" className="text-muted underline underline-offset-2">Privacy Policy</a>.
        </p>
      </form>
    </AuthLayout>
  );
}
