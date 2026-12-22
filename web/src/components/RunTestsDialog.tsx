import * as Dialog from "@radix-ui/react-dialog";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Lock, Play, X } from "lucide-react";
import { useState, type ReactNode } from "react";
import { useNavigate } from "react-router";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/field";
import { ErrorState } from "@/components/ui/states";
import { api } from "@/lib/api";
import { useMe } from "@/lib/auth";

type Props = {
  runId: string;
  scope: "plan" | "approved" | "all" | "selected";
  caseUids?: string[];
  count: number;                 // how many test cases this will run
  trigger?: ReactNode;
  open?: boolean;                // controlled use (e.g. opened from the assistant's Run card)
  onOpenChange?: (open: boolean) => void;
};

/** Start an execution: asks for the test account password (kept only while the tests run). */
export function RunTestsDialog({ runId, scope, caseUids, count, trigger, open: openProp, onOpenChange }: Props) {
  const [openState, setOpenState] = useState(false);
  const open = openProp ?? openState;
  const setOpen = (v: boolean) => {
    setOpenState(v);
    onOpenChange?.(v);
  };
  const [password, setPassword] = useState("");
  const [rerecord, setRerecord] = useState(false);
  const [workers, setWorkers] = useState(3);
  const navigate = useNavigate();
  const qc = useQueryClient();
  const run = useQuery({ queryKey: ["run", runId], queryFn: () => api.run(runId), enabled: open });
  const start = useMutation({
    mutationFn: () => api.createExecution(runId, { scope, case_uids: caseUids, password: password || null, rerecord, workers }),
    onSuccess: (ex) => {
      setPassword("");
      setOpen(false);
      qc.invalidateQueries({ queryKey: ["executions"] });
      qc.invalidateQueries({ queryKey: ["me"] }); // the credits this one reserved
      navigate(`/executions/${ex.id}`);
    },
  });
  const user = run.data?.username_masked;
  const me = useMe();
  const credits = me.data?.credits ?? null; // null: no credit limit on this server
  const short = credits !== null && count > credits;

  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      {trigger ? <Dialog.Trigger asChild>{trigger}</Dialog.Trigger> : null}
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-black/40" />
        <Dialog.Content className="fixed top-1/2 left-1/2 z-50 w-[min(520px,92vw)] -translate-x-1/2 -translate-y-1/2 rounded-[var(--radius-card)] border border-line bg-surface p-6">
          <div className="flex items-start justify-between gap-3">
            <div>
              <Dialog.Title className="m-0 text-lg font-[650]">Run {count} test {count === 1 ? "case" : "cases"}</Dialog.Title>
              <Dialog.Description className="mt-1 mb-0 text-[13px] text-muted">
                The first run of a test lets the AI learn the steps and prove the result; later runs replay without the AI.
              </Dialog.Description>
            </div>
            <Dialog.Close asChild>
              <Button variant="ghost" size="icon" aria-label="Close"><X aria-hidden="true" /></Button>
            </Dialog.Close>
          </div>
          <form
            className="mt-5 flex flex-col gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              start.mutate();
            }}
          >
            {user ? (
              <Field label={`Password of the test account (${user})`} hint="Needed for tests that log in or run behind the login. Kept encrypted only while the tests run.">
                {({ id, describedBy }) => (
                  <Input id={id} type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" aria-describedby={describedBy} />
                )}
              </Field>
            ) : run.data ? (
              <p className="m-0 rounded-[var(--radius-control)] border border-banner-line bg-banner-bg px-3 py-2.5 text-[13px] text-banner-fg">
                This run has no test account. Tests that type the test account are not run with empty fields: they come back as
                {" "}<span className="font-[650]">Could not run</span> and cost no credit.
              </p>
            ) : null}
            <Field label="Tests at the same time" hint="Each test gets its own clean browser.">
              {({ id, describedBy }) => (
                <Input id={id} type="number" min={1} max={5} value={workers} onChange={(e) => setWorkers(Math.min(5, Math.max(1, e.target.valueAsNumber || 1)))} aria-describedby={describedBy} className="max-w-[120px]" />
              )}
            </Field>
            <label className="flex cursor-pointer items-start gap-3 text-[13px]">
              <input type="checkbox" checked={rerecord} onChange={(e) => setRerecord(e.target.checked)} className="mt-0.5 size-[18px] shrink-0 cursor-pointer accent-ink" />
              <span><span className="font-[650]">Learn again</span> - forget the saved recordings and let the AI redo every test (slower).</span>
            </label>
            {credits !== null ? (
              <p className={short ? "m-0 text-[13px] font-semibold text-danger-fg" : "m-0 text-[13px] text-muted"} role={short ? "alert" : undefined}>
                {short
                  ? `This needs up to ${count} credits and you have ${credits}. Untick some tests, or run fewer at once.`
                  : `Uses up to ${count} ${count === 1 ? "credit" : "credits"} of your ${credits}. A test that could not run costs nothing.`}
              </p>
            ) : null}
            {start.isError ? <ErrorState error={start.error} /> : null}
            <div className="flex justify-end gap-2.5">
              <Dialog.Close asChild><Button>Cancel</Button></Dialog.Close>
              <Button type="submit" variant="primary" loading={start.isPending} disabled={short}>
                <Play aria-hidden="true" />
                Run tests
              </Button>
            </div>
            <p className="m-0 flex items-center gap-1.5 text-xs text-faint">
              <Lock className="size-3.5" aria-hidden="true" />
              Runs only on the test environment of this run. The AI never sees the password.
            </p>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
