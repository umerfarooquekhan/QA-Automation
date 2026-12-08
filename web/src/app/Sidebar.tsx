import { Check, Compass, Coins, House, ListChecks, LogOut, Play, FileText, Settings, type LucideIcon } from "lucide-react";
import { Link, useLocation } from "react-router";
import { api } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { cn } from "@/lib/cn";
import { useProject } from "./useProject";

type NavItem = { to: string; label: string; icon: LucideIcon; phase2?: boolean; match: (path: string) => boolean };

const NAV: NavItem[] = [
  { to: "/", label: "Overview", icon: House, match: (p) => p === "/" },
  { to: "/explore", label: "Explore a site", icon: Compass, match: (p) => p === "/explore" || /^\/runs\/[^/]+\/?$/.test(p) },
  { to: "/cases", label: "Test cases", icon: ListChecks, match: (p) => p === "/cases" || /^\/runs\/[^/]+\/cases/.test(p) },
  { to: "/execution", label: "Execution", icon: Play, match: (p) => p.startsWith("/execution") },
  { to: "/reports", label: "Reports", icon: FileText, match: (p) => p.startsWith("/reports") },
  { to: "/settings", label: "Settings", icon: Settings, match: (p) => p.startsWith("/settings") },
];

const USER_NAME = (import.meta.env.VITE_USER_NAME as string | undefined)?.trim() || "";

function initials(name: string) {
  const parts = name.split(/\s+/).filter(Boolean);
  return (parts.length > 1 ? parts[0][0] + parts[1][0] : name.slice(0, 2)).toUpperCase();
}

export function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  const { pathname } = useLocation();
  const project = useProject();
  const me = useMe();
  const user = me.data?.user ?? null;
  const logout = async () => {
    try {
      await api.logout();
    } finally {
      window.location.assign("/login");
    }
  };

  return (
    <div className="on-dark flex h-full flex-col gap-5 bg-side px-3 py-[18px] text-white">
      <Link to="/" onClick={onNavigate} className="flex min-h-11 items-center gap-2.5 rounded-[var(--radius-control)] px-2.5 text-white no-underline">
        <span className="flex size-8 items-center justify-center rounded-[9px] bg-white text-side">
          <Check className="size-[19px]" strokeWidth={1.8} aria-hidden="true" />
        </span>
        <span className="text-lg font-bold tracking-[-0.02em]">QA Platform</span>
      </Link>

      <nav aria-label="Main" className="flex flex-col gap-1">
        {NAV.map((item) => {
          const active = item.match(pathname);
          const Icon = item.icon;
          return (
            <Link
              key={item.to}
              to={item.to}
              onClick={onNavigate}
              aria-current={active ? "page" : undefined}
              className={cn(
                "flex min-h-11 items-center gap-3 rounded-[var(--radius-control)] px-3 text-sm no-underline hover:brightness-110",
                active ? "bg-side-active font-semibold text-white" : "font-medium text-side-text hover:bg-side-card",
              )}
            >
              <Icon className="size-[18px] shrink-0" strokeWidth={1.8} aria-hidden="true" />
              <span className="flex-1">{item.label}</span>
              {item.phase2 ? (
                <span className="rounded-full border border-side-badge-line px-2 py-0.5 text-[11px] font-semibold text-side-soft">Phase 2</span>
              ) : null}
            </Link>
          );
        })}
      </nav>

      <div className="px-2.5 text-xs font-semibold tracking-[0.04em] text-side-muted uppercase">Current project</div>
      <div className="-mt-3 flex flex-col gap-2 rounded-xl border border-side-line bg-side-card p-3">
        <div className="truncate text-sm font-[650]" title={project.name ?? undefined}>
          {project.isLoading ? "Loading..." : project.name ?? "No runs yet"}
        </div>
        <div>
          <span className="inline-flex items-center gap-[5px] rounded-full bg-side-ok-bg px-[9px] py-[3px] text-xs font-semibold text-side-ok-fg">
            <Check className="size-3" strokeWidth={2} aria-hidden="true" />
            Staging only
          </span>
        </div>
      </div>

      <div className="flex flex-col gap-2 rounded-xl border border-side-line p-3.5">
        <div className="text-[13px] font-[650]">Safe by design</div>
        <div className="text-xs leading-normal text-side-soft">
          The agent only observes. It never submits, deletes or buys anything while exploring.
        </div>
      </div>

      {user ? (
        <div className="mt-auto flex flex-col gap-3 border-t border-side-line pt-3.5">
          <div className="flex items-center gap-2 rounded-[var(--radius-control)] bg-side-card px-3 py-2.5 text-[13px]" title="1 credit = 1 page explored or 1 test run">
            <Coins className="size-4 text-side-soft" strokeWidth={1.8} aria-hidden="true" />
            <span className="font-[650]">{me.data?.credits ?? 0}</span>
            <span className="text-side-muted">credits left</span>
          </div>
          <div className="flex items-center gap-2.5">
            <div className="flex size-9 shrink-0 items-center justify-center rounded-[var(--radius-control)] bg-avatar-bg text-[13px] font-bold text-avatar-fg" aria-hidden="true">
              {initials(user.name || user.email)}
            </div>
            <div className="min-w-0 flex-1">
              <div className="truncate text-[13px] font-[650]">{user.name || user.email}</div>
              <div className="truncate text-xs text-side-muted">{user.email}</div>
            </div>
            <button
              type="button"
              onClick={logout}
              aria-label="Log out"
              title="Log out"
              className="flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-[var(--radius-control)] border-0 bg-transparent text-side-soft hover:bg-side-active hover:text-white"
            >
              <LogOut className="size-4" strokeWidth={1.8} aria-hidden="true" />
            </button>
          </div>
        </div>
      ) : (
        <div className="mt-auto flex items-center gap-2.5 border-t border-side-line pt-3.5">
          <div className="flex size-9 items-center justify-center rounded-[var(--radius-control)] bg-avatar-bg text-[13px] font-bold text-avatar-fg" aria-hidden="true">
            {USER_NAME ? initials(USER_NAME) : "QA"}
          </div>
          <div>
            <div className="text-[13px] font-[650]">{USER_NAME || "Local workspace"}</div>
            <div className="text-xs text-side-muted">My workspace</div>
          </div>
        </div>
      )}
    </div>
  );
}
