import type { LucideIcon } from "lucide-react";
import type { HTMLAttributes } from "react";
import { cn } from "@/lib/cn";

export type Tone = "ok" | "warn" | "danger" | "info" | "neutral";

const tones: Record<Tone, string> = {
  ok: "bg-ok-bg text-ok-fg",
  warn: "bg-warn-bg text-warn-fg",
  danger: "bg-danger-bg text-danger-fg",
  info: "bg-info-bg text-info-fg",
  neutral: "bg-neutral-bg text-neutral-fg",
};

type PillProps = HTMLAttributes<HTMLSpanElement> & { tone?: Tone; icon?: LucideIcon };

/** Small rounded label. For a status, always pass an icon too: colour must never be the only signal. */
export function Pill({ tone = "neutral", icon: Icon, className, children, ...props }: PillProps) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-[5px] whitespace-nowrap rounded-full px-[9px] py-[3px] text-xs leading-[1.3] font-semibold",
        tones[tone],
        className,
      )}
      {...props}
    >
      {Icon ? <Icon className="size-[13px] shrink-0" strokeWidth={1.8} aria-hidden="true" /> : null}
      {children}
    </span>
  );
}
