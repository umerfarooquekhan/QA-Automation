import { cn } from "@/lib/cn";

/**
 * The assistant's mark: an ink tile with a four-point spark (the AI) and a green tick (a verified result).
 * Flat colours only, so it stays sharp from 20px up to 64px.
 */
export function AssistantLogo({ size = 32, className, ring = false }: { size?: number; className?: string; ring?: boolean }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 40 40"
      role="img"
      aria-label="Proofrun assistant"
      className={cn("shrink-0", className)}
    >
      <rect x="0" y="0" width="40" height="40" rx="12" fill="var(--color-ink)" />
      {ring ? <rect x="1.5" y="1.5" width="37" height="37" rx="10.5" fill="none" stroke="var(--color-side-line)" strokeWidth="1" /> : null}
      {/* main spark */}
      <path
        d="M17 7.5 C17.9 13.6 19.4 15.1 25.5 16 C19.4 16.9 17.9 18.4 17 24.5 C16.1 18.4 14.6 16.9 8.5 16 C14.6 15.1 16.1 13.6 17 7.5 Z"
        fill="#ffffff"
      />
      {/* small spark */}
      <path d="M29 7 C29.35 9.4 29.95 10 32.3 10.35 C29.95 10.7 29.35 11.3 29 13.7 C28.65 11.3 28.05 10.7 25.7 10.35 C28.05 10 28.65 9.4 29 7 Z" fill="#ffffff" fillOpacity="0.72" />
      {/* verified tick */}
      <circle cx="28.5" cy="28.5" r="6.5" fill="var(--color-side-ok-fg)" />
      <path d="M25.6 28.6 L27.7 30.7 L31.5 26.6" fill="none" stroke="var(--color-ink)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
