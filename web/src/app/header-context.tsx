import { createContext, useContext, useLayoutEffect, useState, type ReactNode } from "react";

export type Crumb = { label: string; to?: string };
type HeaderState = { crumbs: Crumb[]; right?: ReactNode };

const Ctx = createContext<{ state: HeaderState; set: (s: HeaderState) => void } | null>(null);

export function HeaderProvider({ children }: { children: ReactNode }) {
  const [state, set] = useState<HeaderState>({ crumbs: [] });
  return <Ctx.Provider value={{ state, set }}>{children}</Ctx.Provider>;
}

export function useHeaderState() {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("HeaderProvider missing");
  return ctx.state;
}

/** Pages declare their breadcrumb (after the project name) and an optional right-side element. */
export function useHeader(crumbs: Crumb[], right?: ReactNode, deps: unknown[] = []) {
  const ctx = useContext(Ctx);
  useLayoutEffect(() => {
    ctx?.set({ crumbs, right });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(crumbs), ...deps]);
}
