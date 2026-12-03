import { useEffect, useState } from "react";
import { api, ApiError, setStepUpHandler } from "@/api/client";
import { Alert } from "@/components/ui/Layout";
import { TextField } from "@/components/ui/Form";
import { Modal } from "@/components/ui/Overlay";

/** Step-up MFA (AUTH-03): any request answered with STEP_UP_REQUIRED opens this dialog; on success the request is retried with the token. */
export function StepUpHost() {
  const [pending, setPending] = useState<{ id: string; resolve: (t: string | null) => void } | null>(null);
  const [code, setCode] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setStepUpHandler((id) => new Promise((resolve) => { setCode(""); setErr(null); setPending({ id, resolve }); }));
    return () => setStepUpHandler(null);
  }, []);
  const close = (t: string | null) => { pending?.resolve(t); setPending(null); };
  async function submit() {
    if (!pending) return;
    setBusy(true); setErr(null);
    try { const d = await api.post(`/auth/step-up/${pending.id}`, { code: code.replace(/\s/g, "") }); close(d.step_up_token); }
    catch (e) { setErr((e as ApiError).message); setCode(""); } finally { setBusy(false); }
  }
  return (
    <Modal open={!!pending} onClose={() => close(null)} title="Confirm it is you" size="sm"
      footer={<><button className="btn" onClick={() => close(null)}>Cancel</button><button className="btn btn-primary" disabled={busy || code.replace(/\s/g, "").length < 6} onClick={submit}>{busy ? "Checking…" : "Confirm"}</button></>}>
      <form onSubmit={(e) => { e.preventDefault(); submit(); }} className="space-y-3">
        <p className="text-sm text-ink-soft">This action needs an extra check. Enter the 6-digit code from your authenticator or token.</p>
        <TextField label="Verification code" inputMode="numeric" autoComplete="one-time-code" maxLength={8} autoFocus value={code} onChange={(e) => setCode(e.target.value.replace(/[^\d ]/g, ""))} />
        {err && <Alert tone="bad" title={err} />}
      </form>
    </Modal>
  );
}
