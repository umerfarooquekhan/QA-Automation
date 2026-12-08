import type { HTMLAttributes } from "react";
import { cn } from "@/lib/cn";

type CardProps = HTMLAttributes<HTMLElement> & { tone?: "default" | "warn"; padding?: "none" | "sm" | "md" | "lg" };

const pad = { none: "p-0", sm: "p-[18px]", md: "p-5", lg: "p-[22px]" };

/** White card, 1px border, 16px radius, no heavy shadow. Rendered as <section>. */
export function Card({ className, tone = "default", padding = "md", ...props }: CardProps) {
  return (
    <section
      className={cn(
        "box-border rounded-[var(--radius-card)] border",
        tone === "warn" ? "border-banner-line bg-banner-bg" : "border-line bg-surface",
        pad[padding],
        className,
      )}
      {...props}
    />
  );
}

export function CardTitle({ className, as: Tag = "h2", ...props }: HTMLAttributes<HTMLHeadingElement> & { as?: "h2" | "h3" }) {
  return <Tag className={cn("m-0 text-[15px] font-[650] tracking-[-0.01em] text-ink", className)} {...props} />;
}
