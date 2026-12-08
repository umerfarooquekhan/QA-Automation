import {
  Ban,
  Check,
  CircleStop,
  CircleX,
  Clock,
  LoaderCircle,
  Pause,
  TriangleAlert,
  type LucideIcon,
} from "lucide-react";
import type { Tone } from "@/components/ui/pill";

export type StatusView = { label: string; tone: Tone; icon: LucideIcon };

const REASONS: Record<string, StatusView> = {
  finished: { label: "Finished", tone: "ok", icon: Check },
  max_pages: { label: "Page limit reached", tone: "neutral", icon: Pause },
  stopped_by_user: { label: "Stopped", tone: "neutral", icon: CircleStop },
  login_failed: { label: "Login failed", tone: "danger", icon: CircleX },
  session_lost: { label: "Session lost", tone: "danger", icon: CircleX },
  llm_errors: { label: "AI errors", tone: "danger", icon: CircleX },
  worker_lost: { label: "Worker stopped", tone: "danger", icon: CircleX },
  secret_unavailable: { label: "Password unavailable", tone: "danger", icon: CircleX },
};

/** Run status -> label, tone and icon (never colour alone). */
export function runStatusView(status: string, reason?: string | null): StatusView {
  switch (status) {
    case "queued":
      return { label: "Queued", tone: "info", icon: Clock };
    case "running":
      return { label: "Running", tone: "info", icon: LoaderCircle };
    case "waiting_human":
      return { label: "Waiting for you", tone: "warn", icon: TriangleAlert };
    case "stopping":
      return { label: "Stopping", tone: "neutral", icon: Pause };
  }
  if (reason && REASONS[reason]) return REASONS[reason];
  if (reason?.startsWith("error")) return { label: "Error", tone: "danger", icon: CircleX };
  if (reason?.startsWith("incomplete")) return { label: "Not all tests ran", tone: "warn", icon: TriangleAlert };
  if (status === "completed") return REASONS.finished;
  return { label: status ? status[0].toUpperCase() + status.slice(1) : "Unknown", tone: "neutral", icon: Ban };
}

export const ACTIVE_STATUSES = new Set(["queued", "running", "waiting_human", "stopping"]);
export const isActive = (status?: string) => Boolean(status && ACTIVE_STATUSES.has(status));

export const SOURCES: { key: string; label: string; tone: Tone; bar: string }[] = [
  { key: "dom_fact", label: "read from the page", tone: "info", bar: "bg-bar-dom" },
  { key: "convention", label: "universal web behaviour", tone: "ok", bar: "bg-bar-convention" },
  { key: "business_doc", label: "from your business context", tone: "ok", bar: "bg-bar-convention" },
  { key: "observed", label: "seen while exploring", tone: "neutral", bar: "bg-faint" },
  { key: "assumed", label: "guessed, the first run checks it", tone: "warn", bar: "bg-bar-assumed" },
];
export const sourceTone = (s: string): Tone => SOURCES.find((x) => x.key === s)?.tone ?? "neutral";

export const CASE_TYPES = ["positive", "negative", "validation", "ui", "navigation"];

export const HUMAN_KIND: Record<string, string> = {
  otp: "one-time code (OTP)",
  captcha: "captcha",
  cloudflare: "bot check",
};

export function shortId(id?: string | null) {
  return id ? id.slice(0, 8) : "";
}

export function pathOf(url: string) {
  try {
    const u = new URL(url);
    return u.pathname + u.search;
  } catch {
    return url;
  }
}

export function clock(iso?: string | null) {
  if (!iso) return "";
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
}

export function hm(iso?: string | null) {
  if (!iso) return "";
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
}

/** "Today, 01:21" / "Yesterday, 23:48" / "18 Nov, 10:02" */
export function dayTime(iso?: string | null) {
  if (!iso) return "";
  const d = new Date(iso);
  const today = new Date();
  const yest = new Date();
  yest.setDate(today.getDate() - 1);
  const same = (a: Date, b: Date) => a.toDateString() === b.toDateString();
  const day = same(d, today) ? "Today" : same(d, yest) ? "Yesterday" : d.toLocaleDateString([], { day: "numeric", month: "short" });
  return `${day}, ${hm(iso)}`;
}

/** seconds -> "04:12" or "1:04:12" */
export function duration(totalSeconds: number) {
  const s = Math.max(0, Math.floor(totalSeconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  const pad = (n: number) => String(n).padStart(2, "0");
  return h ? `${h}:${pad(m)}:${pad(sec)}` : `${pad(m)}:${pad(sec)}`;
}

export function minutesText(seconds: number) {
  const m = Math.round(seconds / 60);
  return m <= 1 ? "about 1 minute" : `about ${m} minutes`;
}

/** UTC timestamps from the event stream ("2026-11-22 13:01:19.069000") -> ISO */
export function eventTs(ts: string) {
  return ts.includes("T") ? ts : ts.replace(" ", "T") + (ts.endsWith("Z") ? "" : "Z");
}
