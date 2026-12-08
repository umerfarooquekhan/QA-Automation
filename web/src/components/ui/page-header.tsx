import type { ReactNode } from "react";

/** Serif page title (Instrument Serif 38px), subtitle, actions on the right. */
export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        <h1 className="m-0 font-serif text-[38px] leading-[1.1] font-normal tracking-[-0.01em] text-ink">{title}</h1>
        {subtitle ? <p className="mt-1.5 mb-0 text-sm text-muted">{subtitle}</p> : null}
      </div>
      {actions ? <div className="flex flex-wrap gap-2.5">{actions}</div> : null}
    </div>
  );
}
