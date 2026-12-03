import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, ApiError } from "@/api/client";
import { Alert } from "@/components/ui/Layout";
import { TextField } from "@/components/ui/Form";
import { AuthLayout } from "@/features/auth/AuthLayout";

export function Forgot() {
  const [company, setCompany] = useState("");
  const [user, setUser] = useState("");
  const [done, setDone] = useState(false);
  const [err, setErr] = useState<ApiError | null>(null);
  return (
    <AuthLayout title="Forgot your password?" subtitle="We will email a reset link to the address on your profile.">
      {done ? <Alert tone="ok" title="Check your email">If the details match a user, a reset link is on its way. In the demo, open <Link to="/dev/mail">the demo mailbox</Link>.</Alert> : (
        <form className="space-y-4" onSubmit={async (e) => { e.preventDefault(); try { await api.post("/auth/password/forgot", { company_id: company.trim(), login_id: user.trim() }, { noAuth: true }); setDone(true); } catch (x) { setErr(x as ApiError); } }}>
          <TextField label="Company ID" value={company} onChange={(e) => setCompany(e.target.value)} required />
          <TextField label="User ID" value={user} onChange={(e) => setUser(e.target.value)} required />
          {err && <Alert tone="bad" title={err.message} />}
          <button className="btn btn-primary w-full" disabled={!company || !user}>Send reset link</button>
          <p className="text-sm"><Link to="/login">Back to sign in</Link></p>
        </form>
      )}
    </AuthLayout>
  );
}

export function Reset() {
  const [sp] = useSearchParams();
  const nav = useNavigate();
  const [pw, setPw] = useState("");
  const [code, setCode] = useState("");
  const [err, setErr] = useState<ApiError | null>(null);
  return (
    <AuthLayout title="Choose a new password" subtitle="Confirm with a verification code from your authenticator.">
      <form className="space-y-4" onSubmit={async (e) => { e.preventDefault(); try { await api.post("/auth/password/reset", { token: sp.get("token"), new_password: pw, mfa_code: code }, { noAuth: true }); nav("/login"); } catch (x) { setErr(x as ApiError); } }}>
        <TextField label="New password" type="password" autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} help="At least 12 characters with upper and lower case, a number and a symbol." error={err?.fields.new_password} />
        <TextField label="Verification code" inputMode="numeric" maxLength={8} value={code} onChange={(e) => setCode(e.target.value.replace(/[^\d ]/g, ""))} />
        {err && !err.fields.new_password && <Alert tone="bad" title={err.message} />}
        <button className="btn btn-primary w-full" disabled={pw.length < 12 || code.length < 6}>Set password</button>
      </form>
    </AuthLayout>
  );
}
