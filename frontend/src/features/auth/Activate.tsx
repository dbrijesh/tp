import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, ApiError } from "@/api/client";
import { Alert, Spinner } from "@/components/ui/Layout";
import { CheckField, SelectField, TextField } from "@/components/ui/Form";
import { Stepper } from "@/components/ui/Misc";
import { AuthLayout } from "@/features/auth/AuthLayout";
import { landingFor } from "@/features/auth/Login";
import { applySessionPayload } from "@/lib/session";
import { useStore } from "@/lib/store";

const rules = (p: string) => [
  { ok: p.length >= 12, text: "At least 12 characters" }, { ok: /[a-z]/.test(p) && /[A-Z]/.test(p), text: "Upper and lower case letters" }, { ok: /\d/.test(p), text: "A number" }, { ok: /[^A-Za-z0-9]/.test(p), text: "A symbol" },
];

/** First-login wizard (AUTH-04): password, MFA enrolment, security phrase, landing page, terms. */
export function Activate() {
  const [sp] = useSearchParams();
  const nav = useNavigate();
  const [setup, setSetup] = useState<string | null>(sp.get("setup"));
  const [info, setInfo] = useState<any>(null);
  const [mfa, setMfa] = useState<any>(null);
  const [step, setStep] = useState(0);
  const [f, setF] = useState({ pw: "", pw2: "", phrase: "", landing: "dashboard", terms: false, code: "" });
  const [err, setErr] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    (async () => {
      try {
        let t = setup;
        if (!t && sp.get("token")) { const d = await api.post("/auth/activate", { token: sp.get("token") }, { noAuth: true }); t = d.setup_token; setInfo(d); setSetup(t); }
        if (t) setMfa(await api.get("/auth/first-login/mfa-setup", { setup_token: t }, { noAuth: true }));
      } catch (e) { setErr(e as ApiError); }
    })();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const ok = rules(f.pw).every((r) => r.ok) && f.pw === f.pw2;
  async function finish() {
    setBusy(true); setErr(null);
    try {
      const d = await api.post("/auth/first-login/complete", { setup_token: setup, new_password: f.pw, security_phrase: f.phrase, landing_page: f.landing, accept_terms: f.terms, totp_secret: mfa.secret, totp_code: f.code.replace(/\s/g, ""), fp: localStorage.getItem("fp") }, { noAuth: true });
      await applySessionPayload(d); nav(landingFor(useStore.getState().session), { replace: true });
    } catch (e) { setErr(e as ApiError); } finally { setBusy(false); }
  }

  if (err && !mfa) return <AuthLayout title="This link cannot be used"><Alert tone="bad">{err.message}</Alert></AuthLayout>;
  if (!mfa) return <AuthLayout title="Setting things up"><Spinner /></AuthLayout>;
  return (
    <AuthLayout title={`Welcome${info?.display_name ? ", " + info.display_name.split(" ")[0] : ""}`} subtitle="Three quick steps to secure your access.">
      <Stepper steps={["Password", "Authenticator", "Preferences"]} current={step} />
      {step === 0 && (
        <div className="space-y-4">
          <TextField label="New password" type="password" autoComplete="new-password" value={f.pw} onChange={(e) => setF({ ...f, pw: e.target.value })} />
          <ul className="space-y-1 text-xs" aria-label="Password rules">{rules(f.pw).map((r) => <li key={r.text} className={r.ok ? "text-ok" : "text-ink-muted"}>{r.ok ? "✓" : "•"} {r.text}</li>)}</ul>
          <TextField label="Confirm password" type="password" autoComplete="new-password" value={f.pw2} onChange={(e) => setF({ ...f, pw2: e.target.value })} error={f.pw2 && f.pw !== f.pw2 ? "The passwords do not match" : undefined} />
          <button className="btn btn-primary w-full" disabled={!ok} onClick={() => setStep(1)}>Continue</button>
        </div>
      )}
      {step === 1 && (
        <div className="space-y-4">
          <p className="text-sm">Scan this code with an authenticator app, then enter the 6-digit code it shows.</p>
          <div className="mx-auto w-44 rounded-lg border border-line p-2" role="img" aria-label="QR code for your authenticator app" dangerouslySetInnerHTML={{ __html: mfa.qr_svg }} />
          <p className="text-center text-xs text-ink-muted">Cannot scan? Enter this key: <code className="font-mono">{mfa.secret}</code></p>
          <p className="help-text">Demo: the current code is also at <a href="/dev/tokens" target="_blank" rel="noreferrer">/dev/tokens</a> once you finish.</p>
          <TextField label="Code from the app" inputMode="numeric" maxLength={8} value={f.code} onChange={(e) => setF({ ...f, code: e.target.value.replace(/[^\d ]/g, "") })} />
          <div className="flex gap-2"><button className="btn" onClick={() => setStep(0)}>Back</button><button className="btn btn-primary flex-1" disabled={f.code.replace(/\s/g, "").length < 6} onClick={() => setStep(2)}>Continue</button></div>
        </div>
      )}
      {step === 2 && (
        <div className="space-y-4">
          <TextField label="Security phrase" value={f.phrase} onChange={(e) => setF({ ...f, phrase: e.target.value })} help="Shown after you sign in so you know the page is genuine. Choose something only you know." />
          <SelectField label="Where should we take you after sign-in?" value={f.landing} onChange={(e) => setF({ ...f, landing: e.target.value })} options={[{ value: "dashboard", label: "Dashboard" }, { value: "accounts", label: "Accounts" }, { value: "payments", label: "Payment centre" }, { value: "approvals", label: "Approvals" }]} />
          <CheckField checked={f.terms} onChange={(v) => setF({ ...f, terms: v })} label="I accept the terms of use (version 2026.1)" />
          {err && <Alert tone="bad" title={err.message} />}
          <div className="flex gap-2"><button className="btn" onClick={() => setStep(1)}>Back</button><button className="btn btn-primary flex-1" disabled={busy || f.phrase.length < 3 || !f.terms} onClick={finish}>{busy ? "Finishing…" : "Finish and sign in"}</button></div>
        </div>
      )}
    </AuthLayout>
  );
}
