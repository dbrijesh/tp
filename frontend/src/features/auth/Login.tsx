import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, ApiError } from "@/api/client";
import { Alert } from "@/components/ui/Layout";
import { TextField } from "@/components/ui/Form";
import { AuthLayout, useBrand } from "@/features/auth/AuthLayout";
import { applySessionPayload } from "@/lib/session";
import { useStore } from "@/lib/store";

/** crypto.randomUUID only exists on HTTPS and localhost; the demo can be served over plain HTTP, so build the ID from getRandomValues (available everywhere). */
const uuid = () => { const b = new Uint8Array(16); if (globalThis.crypto?.getRandomValues) globalThis.crypto.getRandomValues(b); else b.forEach((_, i) => { b[i] = Math.floor(Math.random() * 256); }); return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join(""); };
const fp = () => { try { let v = localStorage.getItem("fp"); if (!v) { v = uuid(); localStorage.setItem("fp", v); } return v; } catch { return uuid(); } };

export function landingFor(s: ReturnType<typeof useStore.getState>["session"]): string {
  if (!s) return "/login";
  if (s.user.user_type === "bank") return "/backoffice";
  const lp = s.user.landing_page || "dashboard";
  return lp === "dashboard" ? "/" : lp.startsWith("/") ? lp : `/${lp}`;
}

export function Login({ staff = false }: { staff?: boolean }) {
  const nav = useNavigate();
  const [sp] = useSearchParams();
  const [step, setStep] = useState<"creds" | "mfa">("creds");
  const [company, setCompany] = useState(sp.get("company") ?? "");
  const [user, setUser] = useState("");
  const [pw, setPw] = useState("");
  const [code, setCode] = useState("");
  const [mfa, setMfa] = useState<{ token: string; methods: string[] } | null>(null);
  const [method, setMethod] = useState<string>("totp");
  const [err, setErr] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const noCodes = useBrand().data?.mfa_required === false;

  async function submitCreds(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setErr(null);
    try {
      const d = await api.post(staff ? "/auth/bo/login" : "/auth/login", { company_id: staff ? null : company.trim(), login_id: user.trim(), password: pw, fp: fp() }, { noAuth: true });
      if (d.first_login_required) { nav(`/activate?setup=${encodeURIComponent(d.setup_token)}`); return; }
      if (d.mfa_required) { setMfa({ token: d.mfa_token, methods: d.methods ?? ["totp"] }); setMethod((d.methods ?? ["totp"])[0]); setStep("mfa"); return; }
      await applySessionPayload(d); nav(landingFor(useStore.getState().session), { replace: true });
    } catch (x) { setErr(x as ApiError); } finally { setBusy(false); }
  }

  async function submitCode(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setErr(null);
    try {
      const d = await api.post("/auth/mfa/verify", { mfa_token: mfa!.token, code: code.replace(/\s/g, ""), method }, { noAuth: true });
      await applySessionPayload(d);
      nav(sp.get("next") || landingFor(useStore.getState().session), { replace: true });
    } catch (x) { setErr(x as ApiError); setCode(""); } finally { setBusy(false); }
  }

  const sessionExpired = sp.get("expired");
  return (
    <AuthLayout title={step === "creds" ? (staff ? "Staff sign-in" : "Sign in") : "Verify it is you"} subtitle={step === "creds" ? (staff ? "Use your staff user ID and password." : "Enter your company ID, user ID and password.") : "Enter the 6-digit code from your authenticator, token or passkey."} staff={staff}>
      {sessionExpired && <div className="mb-4"><Alert tone="info" title="You were signed out">Your session timed out. Sign in again to continue.</Alert></div>}
      {step === "creds" ? (
        <form onSubmit={submitCreds} className="space-y-4" noValidate>
          {!staff && <TextField label="Company ID" value={company} onChange={(e) => setCompany(e.target.value)} autoComplete="organization" autoFocus required placeholder="for example northwind" />}
          <TextField label="User ID" value={user} onChange={(e) => setUser(e.target.value)} autoComplete="username" required autoFocus={staff} />
          <TextField label="Password" type="password" value={pw} onChange={(e) => setPw(e.target.value)} autoComplete="current-password" required />
          {err && <Alert tone="bad" title={err.message}>{err.code === "ACCOUNT_LOCKED" ? "Wait a few minutes or ask your administrator to unlock you." : undefined}</Alert>}
          <button className="btn btn-primary w-full" disabled={busy || !user || !pw || (!staff && !company)}>{busy ? "Signing in…" : "Continue"}</button>
          <div className="flex justify-between text-sm">{!staff ? <Link to="/forgot-password">Forgot your password?</Link> : <span />}<Link to={staff ? "/login" : "/backoffice/login"}>{staff ? "Client sign-in" : "Bank staff sign-in"}</Link></div>
          {!noCodes && <p className="help-text">Demo: create users with <code>scripts/seed</code>. The one-time code is shown at <Link to="/dev/tokens">/dev/tokens</Link>.</p>}
        </form>
      ) : (
        <form onSubmit={submitCode} className="space-y-4">
          {mfa && mfa.methods.length > 1 && (
            <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Verification method">
              {mfa.methods.map((m) => <button type="button" key={m} role="radio" aria-checked={method === m} className={`btn btn-sm ${method === m ? "btn-primary" : ""}`} onClick={() => setMethod(m)}>{({ totp: "Authenticator app", hw_token: "Hardware token", email_otp: "Email code", webauthn: "Passkey" } as any)[m] ?? m}</button>)}
            </div>
          )}
          <TextField label="Verification code" inputMode="numeric" autoComplete="one-time-code" autoFocus maxLength={8} value={code} onChange={(e) => setCode(e.target.value.replace(/[^\d ]/g, ""))} required help="Codes change every 30 seconds." />
          {err && <Alert tone="bad" title={err.message} />}
          <div className="flex gap-2"><button type="button" className="btn" onClick={() => { setStep("creds"); setErr(null); }}>Back</button><button className="btn btn-primary flex-1" disabled={busy || code.replace(/\s/g, "").length < 6}>{busy ? "Verifying…" : "Verify and sign in"}</button></div>
        </form>
      )}
    </AuthLayout>
  );
}
