import { Onboard } from "@/features/onboarding/Onboard";
import { Suspense, useEffect, useState } from "react";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { setSignedOutHandler, refreshSession } from "@/api/client";
import { AppShell } from "@/app/AppShell";
import { ROUTES } from "@/app/routes";
import { Alert, Skeleton, Spinner } from "@/components/ui/Layout";
import { Activate } from "@/features/auth/Activate";
import { Forgot, Reset } from "@/features/auth/ForgotReset";
import { Login } from "@/features/auth/Login";
import { Mailbox, SmsOutbox, TokenViewer } from "@/features/dev/DevTools";
import { Authenticator } from "@/features/dev/Authenticator";
import { useStore } from "@/lib/store";

const qc = new QueryClient({ defaultOptions: { queries: { retry: (n, e: any) => n < 1 && (e?.status ?? 500) >= 500, refetchOnWindowFocus: false } } });

function Guard({ any, staff, children }: { any?: string[]; staff?: boolean; children: JSX.Element }) {
  const s = useStore((x) => x.session);
  const booted = useStore((x) => x.booted);
  const loc = useLocation();
  if (!booted || (s && !s.ent)) return <div className="p-8"><Spinner label="Loading your access" /></div>;
  if (!s) return <Navigate to={`${staff ? "/backoffice/login" : "/login"}?next=${encodeURIComponent(loc.pathname + loc.search)}`} replace />;
  const isStaff = s.user.user_type === "bank";
  if (staff && !isStaff) return <Navigate to="/" replace />;
  if (!staff && isStaff) return <Navigate to="/backoffice" replace />;
  if (any && !any.some((p) => s.ent?.permissions.includes(p))) {
    return <div className="mx-auto max-w-lg p-8"><Alert tone="warn" title="You do not have access to this screen">Ask your company administrator to add the access you need.</Alert></div>;
  }
  return children;
}

function Shell({ staff }: { staff?: boolean }) {
  return <Guard staff={staff}><AppShell staff={staff} /></Guard>;
}

export default function App() {
  const [ready, setReady] = useState(false);
  useEffect(() => {
    setSignedOutHandler(() => { if (!location.pathname.startsWith("/login") && !location.pathname.startsWith("/backoffice/login")) location.assign("/login?expired=1"); });
    (async () => { if (!useStore.getState().session) await refreshSession(); useStore.getState().setBooted(); setReady(true); })();
  }, []);
  if (!ready) return <div className="p-8"><Spinner label="Starting" /></div>;
  return (
    <QueryClientProvider client={qc}>
      <BrowserRouter>
        <Suspense fallback={<div className="p-6"><Skeleton /></div>}>
          <Routes>
            <Route path="/login" element={<Login />} />
            <Route path="/backoffice/login" element={<Login staff />} />
            <Route path="/activate" element={<Activate />} />
            <Route path="/onboard" element={<Onboard />} />
            <Route path="/forgot-password" element={<Forgot />} />
            <Route path="/reset" element={<Reset />} />
            <Route path="/dev/tokens" element={<TokenViewer />} />
            <Route path="/dev/mailbox" element={<Mailbox />} />
            <Route path="/dev/authenticator" element={<Authenticator />} />
            <Route path="/dev/sms" element={<SmsOutbox />} />
            <Route element={<Shell />}>
              {ROUTES.filter((r) => !r.staff).map((r) => <Route key={r.path} path={r.path} element={<Guard any={r.any}><r.el /></Guard>} />)}
            </Route>
            <Route element={<Shell staff />}>
              {ROUTES.filter((r) => r.staff).map((r) => <Route key={r.path} path={r.path} element={<Guard staff any={r.any}><r.el /></Guard>} />)}
            </Route>
            <Route path="*" element={<div className="p-10 text-center"><h1>Page not found</h1><p className="mt-2"><a href="/">Go to the dashboard</a></p></div>} />
          </Routes>
        </Suspense>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
