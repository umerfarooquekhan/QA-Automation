import * as Dialog from "@radix-ui/react-dialog";
import { ChevronRight, Menu, X } from "lucide-react";
import { Fragment, useState } from "react";
import { Link, Outlet, ScrollRestoration } from "react-router";
import { AssistantWidget } from "@/components/assistant/AssistantWidget";
import { Button } from "@/components/ui/button";
import { HeaderProvider, useHeaderState } from "./header-context";
import { Sidebar } from "./Sidebar";

function Breadcrumbs() {
  const { crumbs, site } = useHeaderState();
  // Before, this was always the host of the NEWEST run: an old report of site A was shown under site B.
  const all = [{ label: site || "Proofrun", to: "/" }, ...crumbs];
  return (
    <nav aria-label="Breadcrumb" className="min-w-0">
      <ol className="m-0 flex list-none flex-wrap items-center gap-1.5 p-0 text-sm">
        {all.map((c, i) => {
          const last = i === all.length - 1;
          return (
            <Fragment key={`${c.label}-${i}`}>
              {i > 0 ? (
                <li aria-hidden="true" className="inline-flex text-faint">
                  <ChevronRight className="size-3.5" strokeWidth={1.8} />
                </li>
              ) : null}
              <li className={last ? "font-[650] text-ink" : "text-faint"} aria-current={last ? "page" : undefined}>
                {c.to && !last ? (
                  <Link to={c.to} className="text-faint no-underline hover:text-ink">
                    {c.label}
                  </Link>
                ) : (
                  c.label
                )}
              </li>
            </Fragment>
          );
        })}
      </ol>
    </nav>
  );
}

function TopBar({ onMenu }: { onMenu: () => void }) {
  const { right } = useHeaderState();
  return (
    <header className="flex min-h-11 flex-wrap items-center justify-between gap-3 border-b border-line bg-surface px-4 py-3.5 lg:px-8">
      <div className="flex min-w-0 items-center gap-2">
        <Button variant="ghost" size="icon" className="lg:hidden" aria-label="Open navigation" onClick={onMenu}>
          <Menu aria-hidden="true" />
        </Button>
        <Breadcrumbs />
      </div>
      {right ? <div className="flex items-center gap-2.5">{right}</div> : null}
    </header>
  );
}

export function AppShell() {
  const [open, setOpen] = useState(false);
  return (
    <HeaderProvider>
      <a
        href="#main"
        className="sr-only z-50 rounded-[var(--radius-control)] bg-ink px-4 py-3 text-white focus:not-sr-only focus:fixed focus:top-3 focus:left-3"
      >
        Skip to content
      </a>
      <div className="flex min-h-screen bg-page">
        {/* fixed sidebar from 1024px up */}
        <aside className="hidden w-[264px] shrink-0 bg-side lg:block">
          <div className="sticky top-0 h-screen overflow-y-auto">
            <Sidebar />
          </div>
        </aside>

        {/* below 1024px: the same sidebar in a drawer */}
        <Dialog.Root open={open} onOpenChange={setOpen}>
          <Dialog.Portal>
            <Dialog.Overlay className="fixed inset-0 z-40 bg-black/40 lg:hidden" />
            <Dialog.Content className="fixed inset-y-0 left-0 z-50 w-[264px] max-w-[85vw] overflow-y-auto lg:hidden" aria-describedby={undefined}>
              <Dialog.Title className="sr-only">Navigation</Dialog.Title>
              <Sidebar onNavigate={() => setOpen(false)} />
              <Dialog.Close asChild>
                <Button variant="ghost" size="icon" aria-label="Close navigation" className="absolute top-[18px] right-2 text-white hover:bg-side-active">
                  <X aria-hidden="true" />
                </Button>
              </Dialog.Close>
            </Dialog.Content>
          </Dialog.Portal>
        </Dialog.Root>

        <div className="flex min-w-0 flex-1 flex-col">
          <TopBar onMenu={() => setOpen(true)} />
          <main id="main" tabIndex={-1} className="box-border flex flex-col gap-[22px] px-4 pt-7 pb-24 outline-none lg:px-8">
            <Outlet />
          </main>
        </div>
      </div>
      <AssistantWidget />
      <ScrollRestoration />
    </HeaderProvider>
  );
}
