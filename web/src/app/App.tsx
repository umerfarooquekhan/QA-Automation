import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Compass } from "lucide-react";
import { Link, Navigate, RouterProvider, createBrowserRouter, useLocation, useRouteError } from "react-router";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState, ErrorState } from "@/components/ui/states";
import { ApiError } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { LoginPage, SignupPage, VerifyEmailNotice, VerifyEmailPage } from "@/pages/AuthPages";
import { CasesIndex } from "@/pages/CasesIndex";
import { ExecutionDetailPage, ExecutionListPage } from "@/pages/ExecutionPages";
import { LiveRunPage } from "@/pages/LiveRunPage";
import { NewRunPage } from "@/pages/NewRunPage";
import { OverviewPage } from "@/pages/OverviewPage";
import { ReportPage, ReportsIndex } from "@/pages/ReportPage";
import { ReviewPage } from "@/pages/ReviewPage";
import { SettingsPage } from "@/pages/SettingsPage";
import { UiGallery } from "@/pages/UiGallery";
import { useHeader } from "./header-context";
import { AppShell } from "./AppShell";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5_000,
      retry: (count, err) => !(err instanceof ApiError && err.status >= 400 && err.status < 500) && count < 2,
    },
  },
});

function NotFound() {
  useHeader([{ label: "Not found" }]);
  return (
    <Card>
      <EmptyState
        icon={Compass}
        title="This page does not exist"
        action={
          <Button variant="primary" asChild>
            <Link to="/">Go to the overview</Link>
          </Button>
        }
      />
    </Card>
  );
}

function RouteError() {
  const error = useRouteError();
  return (
    <div className="p-8">
      <ErrorState error={error instanceof Error ? error : new Error("This screen failed to load.")} onRetry={() => window.location.reload()} />
    </div>
  );
}

/** The app needs a logged-in user when accounts are on (AUTH_REQUIRED=1 on the server). */
function RequireAuth() {
  const me = useMe();
  const { pathname, search } = useLocation();
  if (me.isPending) {
    return <div className="flex min-h-screen items-center justify-center bg-page text-sm text-muted">Loading...</div>;
  }
  if (me.error instanceof ApiError && me.error.status === 401) {
    if (pathname === "/") {
      // a visitor who is not logged in sees the marketing page first; its buttons lead to sign up / log in
      window.location.replace("/landing/");
      return null;
    }
    return <Navigate to={`/login?next=${encodeURIComponent(pathname + search)}`} replace />;
  }
  // Only when we never learned who is logged in. A background refresh that fails (the API restarts, the Wi-Fi
  // blinks) keeps the last answer: taking the whole app away would lose a half-filled form or a live OTP step.
  if (me.error && !me.data) {
    return (
      <div className="p-8">
        <ErrorState error={me.error} onRetry={() => me.refetch()} />
      </div>
    );
  }
  if (me.data?.user && me.data.email_verified === false) {
    return <VerifyEmailNotice email={me.data.user.email} />;
  }
  return <AppShell />;
}

const router = createBrowserRouter([
  { path: "/login", element: <LoginPage />, errorElement: <RouteError /> },
  { path: "/signup", element: <SignupPage />, errorElement: <RouteError /> },
  { path: "/verify-email", element: <VerifyEmailPage />, errorElement: <RouteError /> },
  {
    element: <RequireAuth />,
    errorElement: <RouteError />,
    children: [
      { path: "/", element: <OverviewPage /> },
      { path: "/explore", element: <NewRunPage /> },
      { path: "/runs/:runId", element: <LiveRunPage /> },
      { path: "/runs/:runId/cases", element: <ReviewPage /> },
      { path: "/cases", element: <CasesIndex /> },
      { path: "/execution", element: <ExecutionListPage /> },
      { path: "/executions/:executionId", element: <ExecutionDetailPage /> },
      { path: "/reports", element: <ReportsIndex /> },
      { path: "/reports/:executionId", element: <ReportPage /> },
      { path: "/settings", element: <SettingsPage /> },
      ...(import.meta.env.DEV ? [{ path: "/dev/ui", element: <UiGallery /> }] : []),
      { path: "*", element: <NotFound /> },
    ],
  },
]);

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  );
}
