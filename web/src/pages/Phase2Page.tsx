import { FileText, Play } from "lucide-react";
import { useHeader } from "@/app/header-context";
import { Card } from "@/components/ui/card";
import { Pill } from "@/components/ui/pill";
import { EmptyState } from "@/components/ui/states";
import { PageHeader } from "@/components/ui/page-header";

const COPY = {
  execution: { title: "Execution", icon: Play, text: "Playwright runs your test plan on staging." },
  reports: { title: "Reports", icon: FileText, text: "Pass / fail with evidence for every test case." },
};

export function Phase2Page({ kind }: { kind: keyof typeof COPY }) {
  const c = COPY[kind];
  useHeader([{ label: c.title }], <Pill>Phase 2</Pill>);
  return (
    <>
      <PageHeader title={c.title} subtitle="Coming in Phase 2." />
      <Card>
        <EmptyState icon={c.icon} title="Coming soon">
          {c.text} Until then, open the test plan to run tests or export them as CSV.
        </EmptyState>
      </Card>
    </>
  );
}
