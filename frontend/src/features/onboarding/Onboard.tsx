import { useEffect, useState } from "react";
import { api, ApiError } from "@/api/client";
import { Alert, Badge, Spinner } from "@/components/ui/Layout";
import { CheckField, SelectField, TextField } from "@/components/ui/Form";
import { AuthLayout } from "@/features/auth/AuthLayout";

const ENTITY = [["llc", "LLC"], ["corporation", "Corporation"], ["partnership", "Partnership"], ["sole_proprietor", "Sole proprietor"], ["nonprofit", "Non-profit"]];
const INDUSTRY = [["retail", "Retail"], ["professional_services", "Professional services"], ["manufacturing", "Manufacturing"], ["technology", "Technology"], ["healthcare", "Healthcare"], ["nonprofit", "Non-profit"],
  ["cash_intensive", "Restaurants, convenience, car wash"], ["money_services", "Money services"], ["crypto", "Digital assets"], ["gambling", "Gaming"], ["precious_metals", "Precious metals"], ["other", "Other"]];
const PRODUCTS = [["ach_origination", "ACH payments"], ["wire", "Wires"], ["positive_pay", "Positive pay"], ["lockbox", "Lockbox"], ["remote_deposit", "Remote deposit"], ["virtual_accounts", "Virtual accounts"], ["sweeps", "Sweeps"], ["api_access", "API access"]];
const KEY = "onboard-session";

type Saved = { ref: string; code: string };
const load = (): Saved | null => { try { return JSON.parse(sessionStorage.getItem(KEY) || "null"); } catch { return null; } };

/** SAM-141 and SAM-151: a prospect applies without signing in, verifies contact details, adds owners, uploads documents, and follows the same stage view the bank sees (without internal notes or risk reasons). */
export function Onboard() {
  const [saved, setSaved] = useState<Saved | null>(load());
  const [resume, setResume] = useState({ ref: "", code: "" });
  const [err, setErr] = useState<string>("");
  const save = (s: Saved | null) => { setSaved(s); try { s ? sessionStorage.setItem(KEY, JSON.stringify(s)) : sessionStorage.removeItem(KEY); } catch { /* private window: carry on without it */ } };
  return (
    <AuthLayout title="Open a business account" subtitle="Tell us about your business. It takes about ten minutes. You can come back with your reference and access code.">
      {saved ? <Tracker saved={saved} onLeave={() => save(null)} /> : (
        <div className="space-y-6">
          <Apply onStarted={save} />
          <details className="rounded border border-line p-3">
            <summary className="cursor-pointer text-sm font-medium">I already started an application</summary>
            <div className="mt-3 grid gap-2 sm:grid-cols-2">
              <TextField label="Reference" value={resume.ref} onChange={(e) => setResume({ ...resume, ref: e.target.value.toUpperCase() })} />
              <TextField label="Access code" value={resume.code} onChange={(e) => setResume({ ...resume, code: e.target.value })} />
            </div>
            {err && <Alert tone="bad">{err}</Alert>}
            <button className="btn btn-secondary mt-2" onClick={async () => { setErr(""); try { await api.get(`/auth/onboard/${resume.ref}`, undefined, { noAuth: true, headers: { "X-Applicant-Code": resume.code } }); save(resume); } catch (e) { setErr((e as ApiError).message); } }}>Continue</button>
          </details>
        </div>
      )}
    </AuthLayout>
  );
}

function Apply({ onStarted }: { onStarted: (s: Saved) => void }) {
  const [f, setF] = useState<any>({ legal_name: "", ein: "", entity_type: "llc", state: "", address: "", website: "", industry: "retail", contact_name: "", contact_email: "", contact_phone: "", products: [], ach: "", wire: "" });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  const toggle = (p: string) => setF({ ...f, products: f.products.includes(p) ? f.products.filter((x: string) => x !== p) : [...f.products, p] });
  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setErr(""); setBusy(true);
    try {
      const body = { ...f, monthly_volumes: { ach: Number(f.ach || 0), wire: Number(f.wire || 0) }, signers: [{ name: f.contact_name, email: f.contact_email }] };
      const r = await api.post<any>("/auth/onboard/start", body, { noAuth: true });
      onStarted({ ref: r.reference, code: r.access_code });
    } catch (x) { setErr((x as ApiError).message); } finally { setBusy(false); }
  };
  return (
    <form onSubmit={submit} className="space-y-3" aria-label="Application">
      <div className="grid gap-3 sm:grid-cols-2">
        <TextField label="Legal business name" required value={f.legal_name} onChange={set("legal_name")} />
        <TextField label="EIN" required value={f.ein} onChange={set("ein")} help="Nine digits, with or without the dash." />
        <SelectField label="Entity type" value={f.entity_type} onChange={set("entity_type")} options={ENTITY.map(([v, l]) => ({ value: v, label: l }))} />
        <TextField label="State of formation" required value={f.state} onChange={set("state")} help="Two letters, like DE." maxLength={2} />
        <TextField label="Business address" required value={f.address} onChange={set("address")} />
        <TextField label="Website" value={f.website} onChange={set("website")} />
        <SelectField label="Industry" value={f.industry} onChange={set("industry")} options={INDUSTRY.map(([v, l]) => ({ value: v, label: l }))} />
        <div />
        <TextField label="Expected monthly ACH volume (USD)" value={f.ach} onChange={set("ach")} inputMode="numeric" />
        <TextField label="Expected monthly wire volume (USD)" value={f.wire} onChange={set("wire")} inputMode="numeric" />
        <TextField label="Your name" required value={f.contact_name} onChange={set("contact_name")} />
        <TextField label="Your email" required type="email" value={f.contact_email} onChange={set("contact_email")} />
        <TextField label="Your mobile phone" required value={f.contact_phone} onChange={set("contact_phone")} />
      </div>
      <fieldset><legend className="mb-1 text-sm font-medium">Products you want</legend>
        <div className="grid gap-1 sm:grid-cols-4">{PRODUCTS.map(([v, l]) => <CheckField key={v} label={l} checked={f.products.includes(v)} onChange={() => toggle(v)} />)}</div>
      </fieldset>
      {err && <Alert tone="bad">{err}</Alert>}
      <button className="btn btn-primary" disabled={busy}>{busy ? "Sending" : "Start my application"}</button>
    </form>
  );
}

function Tracker({ saved, onLeave }: { saved: Saved; onLeave: () => void }) {
  const hdr = { noAuth: true, headers: { "X-Applicant-Code": saved.code } };
  const [v, setV] = useState<any>(null);
  const [err, setErr] = useState("");
  const [codes, setCodes] = useState({ email: "", phone: "" });
  const [owner, setOwner] = useState({ name: "", ownership_pct: "", is_control_person: false, id_number: "", dob: "" });
  const [owners, setOwners] = useState<any[]>([]);
  const [files, setFiles] = useState<Record<string, string>>({});
  const refresh = async () => { try { setV(await api.get<any>(`/auth/onboard/${saved.ref}`, undefined, hdr)); } catch (e) { setErr((e as ApiError).message); } };
  useEffect(() => { refresh(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const act = async (fn: () => Promise<any>) => { setErr(""); try { await fn(); await refresh(); } catch (e) { setErr((e as ApiError).message); } };
  if (!v) return err ? <Alert tone="bad">{err}</Alert> : <Spinner />;
  return (
    <div className="space-y-4">
      <Alert tone="info" title={`Your reference is ${saved.ref}`}>Keep this access code safe: <b className="font-mono">{saved.code}</b>. You need both to come back.</Alert>
      <ol className="flex flex-wrap gap-2" aria-label="Stages">
        {v.stages.map((s: any) => <li key={s.id}><Badge tone={s.state === "done" ? "ok" : s.state === "current" ? "info" : "neutral"}>{s.label}</Badge></li>)}
      </ol>
      <p className="text-sm" role="status">{v.status === "declined" ? "We could not approve this application. Please contact us." : v.status === "activated" ? "Your account is open." : v.next_step}</p>
      {err && <Alert tone="bad">{err}</Alert>}
      {v.stage === "application" && (
        <div className="space-y-4">
          <section aria-label="Verify contact details" className="space-y-2">
            <h2 className="text-base font-semibold">1. Confirm your email and phone</h2>
            <p className="text-sm text-ink-muted">We sent a six-digit code to each. In the demo, open the dev mailbox and SMS outbox to read them.</p>
            {(["email", "phone"] as const).map((ch) => (
              <div key={ch} className="flex items-end gap-2">
                <TextField label={ch === "email" ? "Email code" : "Phone code"} value={codes[ch]} onChange={(e) => setCodes({ ...codes, [ch]: e.target.value })} disabled={v.contact_verified?.[ch]} className="max-w-xs" />
                {v.contact_verified?.[ch] ? <Badge tone="ok">Confirmed</Badge> : <>
                  <button className="btn btn-secondary" onClick={() => act(() => api.post(`/auth/onboard/${saved.ref}/verify`, { channel: ch, code: codes[ch] }, hdr))}>Confirm</button>
                  <button className="btn btn-ghost" onClick={() => act(() => api.post(`/auth/onboard/${saved.ref}/code`, { channel: ch }, hdr))}>Send a new code</button></>}
              </div>
            ))}
          </section>
          <section aria-label="Owners" className="space-y-2">
            <h2 className="text-base font-semibold">2. Owners and control person</h2>
            <p className="text-sm text-ink-muted">Add everyone who owns 25% or more, and one person who controls the business (this can be the same person).</p>
            <ul className="text-sm">{owners.map((o, i) => <li key={i}>{o.name}: {o.ownership_pct}%{o.is_control_person ? ", control person" : ""} {o.id_number ? `(ID ${o.id_number})` : ""}</li>)}</ul>
            <div className="grid gap-2 sm:grid-cols-3">
              <TextField label="Full name" value={owner.name} onChange={(e) => setOwner({ ...owner, name: e.target.value })} />
              <TextField label="Ownership %" value={owner.ownership_pct} onChange={(e) => setOwner({ ...owner, ownership_pct: e.target.value })} inputMode="numeric" />
              <TextField label="Date of birth" type="date" value={owner.dob} onChange={(e) => setOwner({ ...owner, dob: e.target.value })} />
              <TextField label="ID number" value={owner.id_number} onChange={(e) => setOwner({ ...owner, id_number: e.target.value })} help="Shown masked after you add it." />
              <CheckField label="Control person" checked={owner.is_control_person} onChange={(c) => setOwner({ ...owner, is_control_person: c })} />
            </div>
            <button className="btn btn-secondary" onClick={() => act(async () => { const o = await api.post(`/auth/onboard/${saved.ref}/owners`, { ...owner, ownership_pct: Number(owner.ownership_pct || 0) }, hdr); setOwners([...owners, o]); setOwner({ name: "", ownership_pct: "", is_control_person: false, id_number: "", dob: "" }); })}>Add owner</button>
          </section>
          <button className="btn btn-primary" onClick={() => act(() => api.post(`/auth/onboard/${saved.ref}/submit`, {}, hdr))}>Submit my application</button>
        </div>
      )}
      {v.documents.length > 0 && (
        <section aria-label="Documents" className="space-y-2">
          <h2 className="text-base font-semibold">Documents we need</h2>
          <ul className="divide-y divide-line">
            {v.documents.map((d: any) => (
              <li key={d.id} className="flex flex-wrap items-center gap-2 py-2">
                <span className="min-w-[14rem] flex-1 text-sm">{d.label}{d.required ? "" : " (optional)"}</span>
                <Badge tone={d.status === "accepted" ? "ok" : d.status === "rejected" ? "bad" : d.status === "uploaded" ? "info" : "neutral"}>{d.status}</Badge>
                {d.reason && <span className="text-sm text-bad">{d.reason}</span>}
                {(d.status === "requested" || d.status === "rejected") && <>
                  <input aria-label={`File for ${d.label}`} type="file" accept=".pdf,.png,.jpg,.jpeg" onChange={(e) => setFiles({ ...files, [d.id]: e.target.files?.[0]?.name || "" })} />
                  <button className="btn btn-secondary" disabled={!files[d.id]} onClick={() => act(() => api.post(`/auth/onboard/${saved.ref}/documents/${d.id}/upload`, { filename: files[d.id] }, hdr))}>Upload</button></>}
              </li>
            ))}
          </ul>
        </section>
      )}
      <button className="btn btn-ghost" onClick={onLeave}>Leave this application</button>
    </div>
  );
}
