import { TriangleAlert } from "lucide-react";
import { Link } from "react-router";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";

/** Why a run explored so little: its start page was a login page and it had no test account. */
export function LoginWallNote() {
  return (
    <Card tone="warn" padding="sm" role="status">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 flex-[1_1_420px] items-start gap-2.5 text-[13px] text-banner-fg">
          <TriangleAlert className="mt-0.5 size-4 shrink-0 text-banner-icon" aria-hidden="true" />
          <span>
            <span className="font-[650]">Only the pages in front of the login were explored.</span> This site starts with a login page and the run had no test account.
            Tests that type the test account can not run either. Explore again with a test account to reach the rest of the site.
          </span>
        </div>
        <Button asChild>
          <Link to="/explore">Explore with a test account</Link>
        </Button>
      </div>
    </Card>
  );
}
