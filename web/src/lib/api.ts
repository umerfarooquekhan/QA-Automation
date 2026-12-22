/* Typed client for the FastAPI backend (api/schemas.py). Same origin: Vite proxies /api in dev. */

export type RunStatus = "queued" | "running" | "waiting_human" | "stopping" | "completed" | "stopped";
export type Environment = "test" | "staging" | "development";
export type ReviewStatus = "pending" | "approved" | "rejected";
export type Tab = "all" | "plan" | "guessed" | "removed" | "needs_review" | "ready" | "approved" | "rejected";
export type Source = "dom_fact" | "observed" | "convention" | "business_doc" | "assumed";

export interface Counters {
  pages_done: number;
  pages_by_status: Record<string, number>;
  queued: number;
  cases: number;
  needs_review: number;
  in_plan: number;
  guessed: number;
  approved: number;
  rejected: number;
  by_source: Record<string, number>;
  llm_calls: number;
  tokens: number;
  human_handoffs: number | null;
}

export interface HumanStep {
  kind: string;
  url: string;
  message: string;
  since: string | null;
  timeout_s: number | null;
  live_key?: string | null;
}

export interface Run {
  id: string;
  url: string;
  host: string;
  environment: Environment | null;
  username_masked: string | null;
  has_password: boolean;
  status: RunStatus | string;
  stopped_reason: string | null;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  limits: { max_pages?: number; max_depth?: number; max_public?: number };
  options: { use_vision?: boolean; explore_public_pages?: boolean; click_discovery?: boolean };
  never_touch: string[];
  has_business_context: boolean;
  origin: "api" | "cli" | string;
  counters: Counters;
  human: HumanStep | null;
  stop_requested: boolean;
  has_screenshot: boolean;
  login_wall?: boolean; // the start page was a login page and no test account was given
}

export interface RunListItem {
  id: string;
  host: string;
  environment: Environment | null;
  status: string;
  stopped_reason: string | null;
  created_at: string | null;
  pages_done: number;
  cases: number;
  needs_review: number;
  in_plan: number;
}

export interface RunCreate {
  url: string;
  environment: Environment;
  staging_confirmed: boolean;
  username?: string | null;
  password?: string | null;
  business_context?: string;
  never_touch?: string[];
  limits?: { max_pages: number; max_depth: number; max_public: number };
  options?: { use_vision: boolean; explore_public_pages: boolean; click_discovery: boolean };
}

export interface PageRow {
  page_key: string | null;
  url: string;
  route: string | null;
  status: "done" | "now" | "waiting" | "queued" | "skipped" | "failed" | "blocked" | string;
  page_name: string | null;
  n_cases: number;
  depth: number | null;
  requires_login: boolean | null;
  reason: string | null;
}

export interface CaseRow {
  uid: string;
  id: string;
  run_id: string;
  title: string;
  type: string;
  priority: string;
  source: Source | string;
  confidence: string;
  needs_review: boolean;
  review_status: ReviewStatus;
  expected_result: string;
  original_expected_result: string;
  edited: boolean;
  page_url: string | null;
  page_key: string | null;
  page_name: string | null;
  reviewed_at: string | null;
}

export interface CaseDetail extends CaseRow {
  preconditions: string[];
  steps: { n: number; action: string; text: string }[];
  checks: { check: string; text: string }[];
  requires_login: boolean;
  why_review: string[];
}

export interface CaseList {
  items: CaseRow[];
  total: number;
  offset: number;
  limit: number;
  tab_counts: Record<Tab, number>;
}

export interface Overview {
  latest_run: Run | null;
  recent_runs: RunListItem[];
  latest_execution?: Execution | null; // the newest test run of latest_run
}

/** Everyone gets worker_online; the rest describes the server and is only sent to its operator. */
export interface Health {
  worker_online: boolean;
  mongo?: boolean;
  llm_key_configured?: boolean;
  secret_key_configured?: boolean;
}

export interface Estimate {
  max_pages: number;
  seconds_per_page: number | null;
  estimate_seconds: number | null;
  based_on_runs: number;
}

export interface Execution {
  id: string;
  run_id: string;
  host: string;
  status: string;
  stopped_reason: string | null;
  total: number;
  done: number;
  counts: Record<string, number>;
  workers: number;
  rerecord: boolean;
  current: Record<string, string | null>;
  human: HumanStep | null;
  stop_requested: boolean;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface ExecResult {
  case_uid: string;
  case_id: string;
  title: string;
  expected: string;
  status: "passed" | "failed" | "needs_review" | "error" | "blocked" | string;
  mode: "ai" | "replay" | "healed" | string;
  reason: string;
  actual: string;
  duration_s: number;
  llm_calls: number;
  timings: Record<string, number>;
  started_at: string | null;
  checks: { text: string; passed: boolean; actual: string }[];
  steps: { text: string; ok: boolean; error: string | null; screenshot: string | null }[];
  final_screenshot: string | null;
  video: string | null;
  trace: string | null;
  evidence_deleted?: boolean; // video, trace and screenshots were removed after the retention time
}

export type Outcome = "passed" | "failed" | "not_confirmed" | "not_run";
export type Cause = "app" | "test" | "setup" | "unclear";

export interface ReportTest {
  n: number;
  case_uid: string;
  case_id: string;
  title: string;
  page: string;
  priority: string | null;
  status: string;
  outcome: Outcome;
  mode: string;
  expected: string;
  actual: string;
  reason: string;
  why: string;
  cause: Cause | null;
  fix: string;
  duration_s: number;
  checks: { text: string; passed: boolean; actual: string }[];
  steps: { text: string; ok: boolean; error: string | null; screenshot: string | null }[];
  before_screenshot: string | null;
  final_screenshot: string | null;
  video: string | null;
  trace: string | null;
  evidence_deleted?: boolean; // video, trace and screenshots were removed after the retention time
}

export interface ReportPageRow extends Record<Outcome, number> {
  page: string;
  total: number;
}

export interface Report {
  execution_id: string;
  run_id: string;
  host: string;
  start_url: string;
  status: string;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  duration_s: number | null;
  browser: string;
  planned: number;
  total: number;
  counts: Record<Outcome, number>;
  pass_rate: number;
  causes: Record<Cause, number>;
  pages: ReportPageRow[];
  tests: ReportTest[];
}

export interface ExecutionCreate {
  scope: "plan" | "approved" | "all" | "selected";
  case_uids?: string[];
  password?: string | null;
  rerecord?: boolean;
  workers?: number;
}

export type LiveInput =
  | { type: "click"; x: number; y: number }
  | { type: "type"; text: string }
  | { type: "key"; key: string }
  | { type: "scroll"; dy: number };

export class ApiError extends Error {
  status: number;
  fields: Record<string, string>;
  constructor(status: number, message: string, fields: Record<string, string> = {}) {
    super(message);
    this.status = status;
    this.fields = fields;
  }
}

export interface User {
  id: string;
  email: string;
  name: string;
  workspace_id: string;
}

export interface Me {
  auth_required: boolean;
  user: User | null;
  credits: number | null; // null = no limit (accounts are off)
  is_operator?: boolean; // runs this server: Settings shows the system status
  email_verified?: boolean; // false: the app waits for the emailed link (no credits yet)
}

/** May this workspace explore this site? A site has to be confirmed once (a code placed on it). */
export interface SiteCheck {
  host: string;
  required: boolean; // this server asks for confirmation at all
  demo: boolean; // a public practice site: nothing to confirm
  verified: boolean; // may be explored now
  code: string | null;
  file_url: string | null;
  meta_tag: string | null;
}

export interface AuthConfig {
  auth_required: boolean;
  free_credits: number;
  email_verification?: boolean; // the free credits come after the emailed link is opened
}

export interface CreditLine {
  delta: number;
  reason: string;
  balance: number;
  at: string | null;
}

/** A request that needs a login while nobody is logged in: go to the login page and come back afterwards. */
function toLogin() {
  const here = window.location.pathname + window.location.search;
  if (window.location.pathname === "/") {
    window.location.assign("/landing/");
  } else if (!/^\/(login|signup)/.test(window.location.pathname)) {
    window.location.assign(`/login?next=${encodeURIComponent(here)}`);
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "Can not reach the server. Is the API running?");
  }
  if (res.ok) {
    return (res.status === 204 ? undefined : await res.json()) as T;
  }
  if (res.status === 401 && !path.startsWith("/api/auth/")) {
    toLogin();
  }
  let message = `Request failed (${res.status})`;
  const fields: Record<string, string> = {};
  try {
    const data = await res.json();
    if (typeof data.detail === "string") {
      message = data.detail;
    } else if (Array.isArray(data.detail)) {
      for (const e of data.detail as { loc: (string | number)[]; msg: string }[]) {
        const key = e.loc.filter((p) => p !== "body").join(".") || "form";
        fields[key] = e.msg;
      }
      message = Object.values(fields)[0] ?? message;
    }
  } catch {
    /* not JSON */
  }
  throw new ApiError(res.status, message, fields);
}

const qs = (params: Record<string, string | number | undefined | null>) => {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
};

// ---------------------------------------------------------------- assistant
export type ProposalKind = "edit_expected" | "plan_change" | "new_test" | "run";
export interface Proposal {
  id: string;
  kind: ProposalKind;
  title: string;
  summary: string;
  run_id: string;
  payload: Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any
  status: "pending" | "applied" | "dismissed" | "failed";
  result: string | null;
}
export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
  proposals: Proposal[];
  at: string | null;
}
export interface ChatThread {
  id: string | null;
  messages: ChatMessage[];
  available: boolean;
}
export interface ChatContext {
  page?: string;
  run_id?: string;
  execution_id?: string;
  case_uid?: string;
}
export interface ApplyResult {
  proposal: Proposal;
  message: string;
  case_uid: string | null;
  open_run_dialog: { run_id: string; scope: "plan" | "selected"; case_uids: string[]; count: number } | null;
}

export const api = {
  authConfig: () => request<AuthConfig>("GET", "/api/auth/config"),
  me: () => request<Me>("GET", "/api/auth/me"),
  login: (email: string, password: string) => request<Me>("POST", "/api/auth/login", { email, password }),
  signup: (email: string, password: string, name: string) => request<Me>("POST", "/api/auth/signup", { email, password, name }),
  logout: () => request<void>("POST", "/api/auth/logout"),
  siteCheck: (url: string) => request<SiteCheck>("GET", `/api/sites/check${qs({ url })}`),
  siteVerify: (url: string) => request<SiteCheck>("POST", "/api/sites/verify", { url }),
  verifyEmail: (token: string) => request<Me>("POST", "/api/auth/verify", { token }),
  resendVerification: () => request<{ sent: boolean }>("POST", "/api/auth/resend"),
  credits: () => request<CreditLine[]>("GET", "/api/auth/credits"),
  health: () => request<Health>("GET", "/api/health"),
  overview: (recent = 5) => request<Overview>("GET", `/api/overview${qs({ recent })}`),
  runs: (limit = 20, status?: string) => request<RunListItem[]>("GET", `/api/runs${qs({ limit, status })}`),
  run: (id: string) => request<Run>("GET", `/api/runs/${id}`),
  createRun: (body: RunCreate) => request<Run>("POST", "/api/runs", body),
  estimate: (maxPages: number) => request<Estimate>("GET", `/api/runs/estimate${qs({ max_pages: maxPages })}`),
  pages: (id: string) => request<PageRow[]>("GET", `/api/runs/${id}/pages`),
  stop: (id: string) => request<Run>("POST", `/api/runs/${id}/stop`),
  humanContinue: (id: string) => request<Run>("POST", `/api/runs/${id}/human-continue`),
  humanSkip: (id: string) => request<Run>("POST", `/api/runs/${id}/human-skip`),
  cases: (id: string, params: { tab?: Tab; source?: string; type?: string; page?: string; q?: string; offset?: number; limit?: number }) =>
    request<CaseList>("GET", `/api/runs/${id}/cases${qs(params)}`),
  caseDetail: (uid: string) => request<CaseDetail>("GET", `/api/cases/${uid}`),
  patchCase: (uid: string, body: { review_status?: ReviewStatus; expected_result?: string }) =>
    request<CaseDetail>("PATCH", `/api/cases/${uid}`, body),
  bulkApprove: (id: string, body: { uids?: string[]; all_ready?: boolean }) =>
    request<{ updated: number }>("POST", `/api/runs/${id}/cases/bulk-approve`, body),
  chatThread: () => request<ChatThread>("GET", "/api/assistant/thread"),
  newChat: () => request<ChatThread>("POST", "/api/assistant/thread"),
  chatSend: (body: { thread_id?: string | null; text: string; context: ChatContext }) =>
    request<ChatMessage>("POST", "/api/assistant/messages", body),
  applyProposal: (id: string) => request<ApplyResult>("POST", `/api/assistant/proposals/${id}/apply`),
  dismissProposal: (id: string) => request<Proposal>("POST", `/api/assistant/proposals/${id}/dismiss`),
  updatePlan: (id: string, body: { uids?: string[]; all?: boolean; included: boolean }) =>
    request<{ updated: number }>("POST", `/api/runs/${id}/cases/plan`, body),
  exportUrl: (id: string) => `/api/runs/${id}/export.csv`,
  screenshotUrl: (id: string, bust?: string | number) => `/api/runs/${id}/screenshot${qs({ t: bust })}`,
  eventsUrl: (id: string) => `/api/runs/${id}/events`,

  liveStreamUrl: (key: string, n = 0) => `/api/live/${key}/stream${qs({ n: n || undefined })}`,
  liveFrameUrl: (key: string, bust?: string | number) => `/api/live/${key}/frame.jpg${qs({ t: bust })}`,
  liveInput: (key: string, body: LiveInput) => request<{ queued: boolean }>("POST", `/api/live/${key}/input`, body),

  createExecution: (runId: string, body: ExecutionCreate) => request<Execution>("POST", `/api/runs/${runId}/executions`, body),
  executions: (limit = 20) => request<Execution[]>("GET", `/api/executions${qs({ limit })}`),
  runExecutions: (runId: string) => request<Execution[]>("GET", `/api/runs/${runId}/executions`),
  execution: (id: string) => request<Execution>("GET", `/api/executions/${id}`),
  executionResults: (id: string) => request<ExecResult[]>("GET", `/api/executions/${id}/results`),
  stopExecution: (id: string) => request<Execution>("POST", `/api/executions/${id}/stop`),
  execHumanContinue: (id: string) => request<Execution>("POST", `/api/executions/${id}/human-continue`),
  execHumanSkip: (id: string) => request<Execution>("POST", `/api/executions/${id}/human-skip`),
  execEventsUrl: (id: string) => `/api/executions/${id}/events`,
  report: (id: string) => request<Report>("GET", `/api/executions/${id}/report`),
  reportPdfUrl: (id: string) => `/api/executions/${id}/report.pdf`,
};
