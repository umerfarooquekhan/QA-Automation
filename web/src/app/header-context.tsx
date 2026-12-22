import { createContext, useContext, useLayoutEffect, useState, type ReactNode } from "react";

export type Crumb = { label: string; to?: string };
type HeaderState = { crumbs: Crumb[]; right?: ReactNode; site?: string | null };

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

/** Pages declare their breadcrumb and an optional right-side element. site: the host of the site this page is
 *  about (a run, a test plan, a report); pages about no particular site leave it out. */
export function useHeader(crumbs: Crumb[], right?: ReactNode, deps: unknown[] = [], site?: string | null) {
  const ctx = useContext(Ctx);
  useLayoutEffect(() => {
    ctx?.set({ crumbs, right, site });
    // every page has its own tab title ("Test plan · Proofrun"): several tabs and the browser history stay readable
    const page = crumbs[crumbs.length - 1]?.label;
    document.title = page ? `${page} · Proofrun` : "Proofrun";
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(crumbs), site, ...deps]);
}
