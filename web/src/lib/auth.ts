import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

/** Who is logged in and the workspace's credits. 401 = nobody (the error, not a redirect, on the auth pages). */
export function useMe() {
  return useQuery({ queryKey: ["me"], queryFn: api.me, staleTime: 10_000, refetchInterval: 30_000, retry: false });
}
