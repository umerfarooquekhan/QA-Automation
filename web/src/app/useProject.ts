import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

/** v1 has no projects: the "current project" is the host of the most recent run. */
export function useProject() {
  const q = useQuery({ queryKey: ["overview", 1], queryFn: () => api.overview(1), staleTime: 15_000 });
  const latest = q.data?.latest_run ?? null;
  return { name: latest?.host ?? null, latestRunId: latest?.id ?? null, isLoading: q.isLoading, isError: q.isError && !q.data,
           refetch: () => void q.refetch() };
}
