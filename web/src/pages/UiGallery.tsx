/* Dev-only page (/dev/ui): every base component in one place, to check the design system. */
import { CircleCheck, CircleX, Download, Pause, Play, Plus, TriangleAlert, Clock, X } from "lucide-react";
import { useState } from "react";
import { useHeader } from "@/app/header-context";
import { Button } from "@/components/ui/button";
import { Card, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Field, Input, Select, Textarea } from "@/components/ui/field";
import { Pill } from "@/components/ui/pill";
import { Progress } from "@/components/ui/progress";
import { EmptyState, ErrorState, Skeleton, Spinner } from "@/components/ui/states";
import { SwitchRow } from "@/components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { PageHeader } from "@/components/ui/page-header";

export function UiGallery() {
  useHeader([{ label: "Design system" }], <Pill tone="warn" icon={TriangleAlert}>Dev only</Pill>);
  const [on, setOn] = useState(true);
  const [off, setOff] = useState(false);
  const [checked, setChecked] = useState(true);
  return (
    <>
      <PageHeader title="Design system" subtitle="Base components and tokens." actions={<Button variant="primary"><Plus aria-hidden="true" />Primary</Button>} />
      <Card padding="lg">
        <CardTitle>Buttons</CardTitle>
        <div className="mt-4 flex flex-wrap gap-2.5">
          <Button variant="primary"><Play aria-hidden="true" />Start exploration</Button>
          <Button variant="secondary"><Download aria-hidden="true" />Export CSV</Button>
          <Button variant="danger"><X aria-hidden="true" />Stop run</Button>
          <Button variant="ghost">Ghost</Button>
          <Button variant="primary" loading>Saving</Button>
          <Button disabled><Play aria-hidden="true" />Continue to execution (Phase 2)</Button>
        </div>
      </Card>
      <Card padding="lg">
        <CardTitle>Status pills (icon + text)</CardTitle>
        <div className="mt-4 flex flex-wrap gap-2">
          <Pill tone="ok" icon={CircleCheck}>Finished</Pill>
          <Pill tone="warn" icon={TriangleAlert}>Waiting for you</Pill>
          <Pill tone="danger" icon={CircleX}>Failed</Pill>
          <Pill tone="info" icon={Clock}>Queued</Pill>
          <Pill tone="neutral" icon={Pause}>Page limit reached</Pill>
          <Pill tone="info">dom_fact</Pill>
          <Pill tone="ok">convention</Pill>
          <Pill tone="warn">assumed</Pill>
        </div>
      </Card>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card padding="lg">
          <CardTitle>Fields</CardTitle>
          <div className="mt-4 flex flex-col gap-4">
            <Field label="Landing or login URL" hint="The agent finds the login page from here.">
              {({ id, describedBy }) => <Input id={id} aria-describedby={describedBy} type="url" defaultValue="http://127.0.0.1:8800/" />}
            </Field>
            <Field label="Password" error="Give both username and password, or neither.">
              {({ id, describedBy, invalid }) => <Input id={id} type="password" aria-describedby={describedBy} aria-invalid={invalid} />}
            </Field>
            <Field label="Business context (optional)">
              {({ id }) => <Textarea id={id} rows={3} defaultValue="Back-office app for a small shop." />}
            </Field>
            <Field label="Source">
              {({ id }) => (
                <Select id={id} defaultValue="">
                  <option value="">All sources</option>
                  <option>dom_fact</option>
                </Select>
              )}
            </Field>
          </div>
        </Card>
        <Card padding="lg">
          <CardTitle>Toggles, checkbox, progress, tabs</CardTitle>
          <div className="mt-4 flex flex-col gap-1.5">
            <SwitchRow checked={on} onCheckedChange={setOn} label="Look at screenshots" description="Reads what a user sees, in addition to the page structure." />
            <SwitchRow checked={off} onCheckedChange={setOff} label="Open menus that need a click" description="Never clicks logout, delete or pay." />
          </div>
          <div className="mt-2 flex items-center">
            <Checkbox checked={checked} onCheckedChange={setChecked} label="Select TC_SIGN_IN_001" />
            <span>Checkbox (44px target)</span>
          </div>
          <div className="mt-4">
            <div className="mb-2 flex justify-between text-[13px]"><span className="font-[650]">7 of 30 pages</span><span className="text-muted">23% of the page limit</span></div>
            <Progress value={7} max={30} label="Pages explored" />
          </div>
          <Tabs defaultValue="review" className="mt-4 rounded-[var(--radius-card)] border border-line">
            <TabsList>
              <TabsTrigger value="all" count={60}>All</TabsTrigger>
              <TabsTrigger value="review" count={14}>Needs review</TabsTrigger>
              <TabsTrigger value="ready" count={46}>Ready</TabsTrigger>
            </TabsList>
            <TabsContent value="all" className="p-5">All cases</TabsContent>
            <TabsContent value="review" className="p-5">Cases that need review</TabsContent>
            <TabsContent value="ready" className="p-5">Ready cases</TabsContent>
          </Tabs>
        </Card>
      </div>
      <Card padding="lg">
        <CardTitle>States</CardTitle>
        <div className="mt-4 flex flex-col gap-4">
          <Spinner />
          <Skeleton className="h-10" />
          <ErrorState error={new Error("Can not reach the server. Is the API running?")} onRetry={() => undefined} />
          <EmptyState icon={Clock} title="Nothing here yet">Empty-state text.</EmptyState>
        </div>
      </Card>
      <Card tone="warn" padding="md">
        <div className="flex items-start gap-3 text-sm text-banner-fg">
          <TriangleAlert className="mt-0.5 size-4 shrink-0 text-banner-icon" aria-hidden="true" />
          <span><span className="font-[650]">Warning banner.</span> Used for human steps and review hints.</span>
        </div>
      </Card>
    </>
  );
}
