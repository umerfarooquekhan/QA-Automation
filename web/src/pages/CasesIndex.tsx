import { Compass } from "lucide-react";
import { Link, Navigate } from "react-router";
import { useHeader } from "@/app/header-context";
import { useProject } from "@/app/useProject";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState, ErrorState, Spinner } from "@/components/ui/states";
import { PageHeader } from "@/components/ui/page-header";

/** "Test cases" in the sidebar opens the review of the most recent run. */
export function CasesIndex() {
  useHeader([{ label: "Test cases" }]);
  const project = useProject();
  if (project.isLoading) return <Spinner />;
  // a failed request is not "no test cases yet": say so and let the user try again
  if (project.isError) return <ErrorState error={new Error("Your test plans could not be loaded.")} onRetry={() => project.refetch()} />;
  if (project.latestRunId) return <Navigate to={`/runs/${project.latestRunId}/cases`} replace />;
  return (
    <>
      <PageHeader title="Test cases" />
      <Card>
        <EmptyState
          icon={Compass}
          title="No test cases yet"
          action={
            <Button variant="primary" asChild>
              <Link to="/explore">Explore a site</Link>
            </Button>
          }
        >
          Explore a site first; the agent writes test cases for every page it opens.
        </EmptyState>
      </Card>
    </>
  );
}
