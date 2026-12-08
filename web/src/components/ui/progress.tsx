import { cn } from "@/lib/cn";

type Props = { value: number; max: number; label: string; size?: "md" | "sm"; barClassName?: string };

/** Accessible progress bar (role=progressbar). Value is clamped to 0..max. */
export function Progress({ value, max, label, size = "md", barClassName }: Props) {
  const pct = max > 0 ? Math.min(100, Math.max(0, (value / max) * 100)) : 0;
  const h = size === "md" ? "h-2.5" : "h-2";
  return (
    <div role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={max} aria-valuenow={value} className={cn(h, "rounded-full bg-track")}>
      <div className={cn(h, "rounded-full bg-ink transition-[width]", barClassName)} style={{ width: `${pct}%` }} />
    </div>
  );
}
