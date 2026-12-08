import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { eventTs, HUMAN_KIND, pathOf, runStatusView } from "./format";

/** Current time, re-rendered every `ms` while `active`. */
export function useNow(active: boolean, ms = 1000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(t);
  }, [active, ms]);
  return now;
}

export function useDebounced<T>(value: T, ms = 300) {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

export type LogTone = "default" | "ok" | "warn" | "danger";
export type LogLine = { seq: number; at: string; text: string; tone: LogTone };
export type StreamState = "connecting" | "live" | "ended" | "offline";

const EVENT_TYPES = ["log", "page", "progress", "human_needed", "human_resolved", "status", "done"] as const;
const REFRESH_ON = new Set(["page", "progress", "human_needed", "human_resolved", "status", "done"]);

function toLine(type: string, d: Record<string, unknown>): Omit<LogLine, "seq" | "at"> | null {
  const s = (k: string) => (d[k] == null ? "" : String(d[k]));
  switch (type) {
    case "log": {
      const msg = s("message");
      if (/^AI answered/.test(msg)) return { text: msg, tone: "ok" };
      if (/^(AI error|Login failed|No usable test case|This site blocks automated browsers)/.test(msg)) return { text: msg, tone: "danger" };
      if (/^Stop requested/.test(msg)) return { text: msg, tone: "warn" };
      return { text: msg, tone: "default" };
    }
    case "page": {
      const st = s("status");
      const where = pathOf(s("url"));
      if (st === "generated") return { text: `Done ${where}: ${s("n_cases")} test cases`, tone: "default" };
      if (st === "skipped") return { text: `Skipped ${where}${d.reason ? `: ${s("reason")}` : ""}`, tone: "default" };
      return { text: `${st === "blocked" ? "Blocked" : "Failed"} ${where}${d.reason ? `: ${s("reason")}` : ""}`, tone: "danger" };
    }
    case "human_needed":
      return { text: `Human step needed: ${HUMAN_KIND[s("kind")] ?? s("kind")} on ${pathOf(s("url"))}`, tone: "warn" };
    case "human_resolved": {
      const r = s("result");
      const text = { done: "Human step done", continued: "You continued", skipped: "You skipped this page", timeout: "Human step timed out", stopped: "Stopped while waiting", blocked_by_site: "The site blocks automated browsers: stopped waiting" }[r] ?? `Human step: ${r}`;
      return { text, tone: r === "timeout" || r === "blocked_by_site" ? "danger" : "default" };
    }
    case "done":
      return { text: `Run ended: ${runStatusView(s("status"), s("stopped_reason") || null).label}`, tone: "ok" };
    default:
      return null; // progress / status only refresh the screen
  }
}

/**
 * Live events (SSE): replays the whole history on connect, then follows. Relevant events refresh the
 * given React Query keys, so the numbers on screen stay current.
 */
function useEventLog(
  url: string | null,
  types: readonly string[],
  format: (type: string, d: Record<string, unknown>) => Omit<LogLine, "seq" | "at"> | null,
  refreshOn: Set<string>,
  refreshKeys: unknown[][],
) {
  const qc = useQueryClient();
  const [lines, setLines] = useState<LogLine[]>([]);
  const [state, setState] = useState<StreamState>("connecting");
  const seen = useRef(new Set<number>());
  const keysRef = useRef(refreshKeys);
  keysRef.current = refreshKeys;
  const fmtRef = useRef(format);
  fmtRef.current = format;

  useEffect(() => {
    if (!url) return;
    seen.current = new Set();
    setLines([]);
    setState("connecting");
    const es = new EventSource(url);
    let ended = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const refresh = () => {
      if (timer) return;
      timer = setTimeout(() => {
        timer = null;
        for (const k of keysRef.current) qc.invalidateQueries({ queryKey: k });
      }, 250);
    };
    const onEvent = (type: string) => (e: MessageEvent) => {
      let d: Record<string, unknown>;
      try {
        d = JSON.parse(e.data);
      } catch {
        return;
      }
      const seq = Number(d.seq);
      if (seq && seen.current.has(seq)) return;
      if (seq) seen.current.add(seq);
      const line = fmtRef.current(type, d);
      if (line && line.text) setLines((prev) => [...prev, { seq, at: eventTs(String(d.ts ?? "")), ...line }].slice(-300));
      if (refreshOn.has(type)) refresh();
      if (type === "done") {
        ended = true;
        setState("ended");
        es.close();
        for (const k of keysRef.current) qc.invalidateQueries({ queryKey: k });
        qc.invalidateQueries({ queryKey: ["overview"] });
      }
    };
    for (const t of types) es.addEventListener(t, onEvent(t) as EventListener);
    es.onopen = () => !ended && setState("live");
    es.onerror = () => !ended && setState(es.readyState === EventSource.CLOSED ? "offline" : "connecting");
    return () => {
      es.close();
      if (timer) clearTimeout(timer);
    };
  }, [url, qc, types, refreshOn]);

  return { lines, state };
}

export function useRunEvents(runId: string | undefined, enabled: boolean) {
  return useEventLog(
    runId && enabled ? api.eventsUrl(runId) : null,
    EVENT_TYPES,
    toLine,
    REFRESH_ON,
    [["run", runId], ["pages", runId], ["cases", runId]],
  );
}

const EXEC_TYPES = ["log", "case_started", "case_done", "human_needed", "human_resolved", "status", "done"] as const;
const EXEC_REFRESH = new Set(["case_started", "case_done", "human_needed", "human_resolved", "status", "done"]);
const STATUS_WORD: Record<string, string> = { passed: "PASSED", failed: "FAILED", needs_review: "FAILED (not confirmed)", error: "COULD NOT RUN", blocked: "BLOCKED" };

function execLine(type: string, d: Record<string, unknown>): Omit<LogLine, "seq" | "at"> | null {
  const s = (k: string) => (d[k] == null ? "" : String(d[k]));
  if (type === "case_started") return { text: `Started ${s("case_id")}: ${s("title")}`, tone: "default" };
  if (type === "case_done") {
    const st = s("status");
    const tone: LogTone = st === "passed" ? "ok" : st === "failed" || st === "needs_review" || st === "error" ? "danger" : "warn";
    return { text: `${STATUS_WORD[st] ?? st} ${s("case_id")} (${s("mode")}, ${Math.round(Number(d.duration_s) || 0)}s)`, tone };
  }
  if (type === "done") return { text: "Execution finished", tone: "ok" };
  if (type === "status") return null;
  return toLine(type, d);
}

export function useExecutionEvents(executionId: string | undefined, enabled: boolean) {
  return useEventLog(
    executionId && enabled ? api.execEventsUrl(executionId) : null,
    EXEC_TYPES,
    execLine,
    EXEC_REFRESH,
    [["execution", executionId], ["exec-results", executionId]],
  );
}
