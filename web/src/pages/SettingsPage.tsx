import { useQuery } from "@tanstack/react-query";
import { CircleCheck, CircleX } from "lucide-react";
import { useHeader } from "@/app/header-context";
import { Card, CardTitle } from "@/components/ui/card";
import { Pill } from "@/components/ui/pill";
import { ErrorState, Skeleton } from "@/components/ui/states";
import { PageHeader } from "@/components/ui/page-header";
import { api, type Health } from "@/lib/api";

const ROWS: { key: keyof Health; label: string; fix: string }[] = [
  { key: "mongo", label: "MongoDB", fix: "Start MongoDB, or check MONGODB_URI in .env." },
  { key: "worker_online", label: "Worker", fix: "Start it with: python -m api.worker" },
  { key: "llm_key_configured", label: "AI key (DeepSeek)", fix: "Set DEEPSEEK_API_KEY in .env." },
  { key: "secret_key_configured", label: "Password encryption key", fix: "Set APP_SECRET_KEY in .env (see .env.example)." },
];

export function SettingsPage() {
  useHeader([{ label: "Settings" }]);
  const q = useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 10_000 });
  return (
    <>
      <PageHeader title="Settings" subtitle="System status of this workspace." />
      <Card padding="lg" className="max-w-2xl">
        <CardTitle>System status</CardTitle>
        <div className="mt-3">
          {q.isError ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : null}
          {q.isLoading ? <Skeleton className="h-40" /> : null}
          {q.data
            ? ROWS.map((r) => {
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
    </>
  );
}
