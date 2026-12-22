import { useQuery } from "@tanstack/react-query";
import { CircleCheck, CircleX } from "lucide-react";
import { useHeader } from "@/app/header-context";
import { Card, CardTitle } from "@/components/ui/card";
import { Pill } from "@/components/ui/pill";
import { ErrorState, Skeleton } from "@/components/ui/states";
import { PageHeader } from "@/components/ui/page-header";
import { api, type Health } from "@/lib/api";
import { useMe } from "@/lib/auth";

// Only the operator of the server sees these rows (the API sends the values to nobody else).
const ROWS: { key: keyof Health; label: string; fix: string }[] = [
  { key: "mongo", label: "Database", fix: "Start MongoDB, or check MONGODB_URI in .env." },
  { key: "worker_online", label: "Worker", fix: "Start it with: python -m api.worker" },
  { key: "llm_key_configured", label: "AI key", fix: "Set the AI key in .env (see .env.example)." },
  { key: "secret_key_configured", label: "Password encryption key", fix: "Set APP_SECRET_KEY in .env (see .env.example)." },
];

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line py-3 first:border-t-0">
      <div className="text-[13px] text-muted">{label}</div>
      <div className="min-w-0 text-right font-semibold break-words">{children}</div>
    </div>
  );
}

function AccountCard() {
  const me = useMe();
  const user = me.data?.user;
  return (
    <Card padding="lg" className="max-w-2xl">
      <CardTitle>Account</CardTitle>
      <div className="mt-3">
        {me.isLoading ? <Skeleton className="h-28" /> : null}
        {me.data && user ? (
          <>
            <Row label="Name">{user.name || "—"}</Row>
            <Row label="Email">{user.email}</Row>
            <Row label="Credits left">{me.data.credits ?? 0}</Row>
            <p className="mt-3 mb-0 text-[13px] text-muted">1 credit = 1 page explored or 1 test run. Credits a run does not use come back when it ends.</p>
          </>
        ) : null}
        {me.data && !user ? <p className="m-0 text-[13px] text-muted">Accounts are turned off on this server: there is one workspace and no credit limit.</p> : null}
      </div>
    </Card>
  );
}

function SystemStatusCard() {
  const q = useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 10_000 });
  return (
    <Card padding="lg" className="max-w-2xl">
      <CardTitle>System status</CardTitle>
      <p className="mt-1.5 mb-0 text-[13px] text-muted">Only you see this: you run this server.</p>
      <div className="mt-3">
        {q.isError ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : null}
        {q.isLoading ? <Skeleton className="h-40" /> : null}
        {q.data
          ? ROWS.filter((r) => q.data[r.key] !== undefined).map((r) => {
              const ok = q.data[r.key];
              return (
                <div key={r.key} className="flex flex-wrap items-center justify-between gap-3 border-t border-line py-3 first:border-t-0">
                  <div>
                    <div className="font-semibold">{r.label}</div>
                    {!ok ? <div className="text-[13px] text-muted">{r.fix}</div> : null}
                  </div>
                  {ok ? <Pill tone="ok" icon={CircleCheck}>Ready</Pill> : <Pill tone="danger" icon={CircleX}>Not ready</Pill>}
                </div>
              );
            })
          : null}
      </div>
    </Card>
  );
}

export function SettingsPage() {
  useHeader([{ label: "Settings" }]);
  const me = useMe();
  return (
    <>
      <PageHeader title="Settings" subtitle="Your account and credits." />
      <AccountCard />
      {me.data?.is_operator ? <SystemStatusCard /> : null}
    </>
  );
}
