import { useState } from "react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { CheckField, SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, PageHeader, Skeleton, Tabs } from "@/components/ui/Layout";
import { useStore, toast } from "@/lib/store";
import { fmtDateTime } from "@/lib/dates";
import { reloadMe } from "@/lib/session";

export default function Profile() {
  useScreen("profile-devices", "Devices and sessions");
  const me = useStore((s) => s.session?.user);
  const [tab, setTab] = useState("devices");
  const devices = useGet<any>("/me/devices");
  const sessions = useGet<any>("/me/sessions");
  const hist = useGet<any>(tab === "history" ? "/me/login-history" : null);
  const factors = useGet<any>(tab === "security" ? "/auth/mfa/factors" : null);
  const [p, setP] = useState<Record<string, any>>({});
  const val = (k: string, d: any = "") => (k in p ? p[k] : (me as any)?.[k] ?? (me as any)?.prefs?.[k] ?? d);
  const rm = useMut((id: string) => api.del(`/me/devices/${id}`), { okMessage: "Device removed" });
  const revoke = useMut(() => api.post("/me/sessions/revoke-others"), { onOk: (r) => toast("ok", `${r.revoked} other session(s) signed out`) });
  const save = useMut(() => api.patch("/me/preferences", p), { okMessage: "Saved", onOk: async () => { setP({}); await reloadMe(); } });
  const rmFactor = useMut((id: string) => api.del(`/auth/mfa/factors/${id}`), { okMessage: "Removed" });
  return (
    <div>
      <PageHeader screenId="profile-devices" title="Devices and sessions" subtitle="See where you are signed in and sign out anything you do not recognise." />
      <Tabs tabs={[{ key: "devices", label: "Devices and sessions" }, { key: "history", label: "Sign-in history" }, { key: "security", label: "Second factors" }, { key: "prefs", label: "Preferences" }]} value={tab} onChange={setTab} />
      {tab === "devices" && <div className="space-y-4">
        <Card title="Devices" pad={false}><DataTable columns={[{ key: "label", label: "Device", render: (d: any) => <span>{d.label}{d.current && <Badge tone="ok">This device</Badge>}</span> }, { key: "first_seen", label: "First seen", render: (d: any) => fmtDateTime(d.first_seen) }, { key: "last_seen", label: "Last seen", render: (d: any) => fmtDateTime(d.last_seen) }, { key: "trusted", label: "Trusted", render: (d: any) => (d.trusted ? "Yes" : "No") }, { key: "a", label: "", render: (d: any) => !d.current && <button className="btn btn-sm" onClick={() => rm.mutate(d.id)}>Sign out and forget</button> }]} rows={devices.data?.items} rowKey={(d: any) => d.id} loading={devices.isLoading} columnPicker={false} caption="Devices" emptyTitle="No devices" /></Card>
        <Card title="Active sessions" actions={<button className="btn btn-sm" onClick={() => revoke.mutate(undefined)}>Sign out all others</button>} pad={false}><DataTable columns={[{ key: "created_at", label: "Started", render: (s: any) => <span>{fmtDateTime(s.created_at)}{s.current && <Badge tone="ok">This session</Badge>}</span> }, { key: "ip", label: "IP address" }, { key: "geo", label: "Where", render: (s: any) => s.geo?.city ?? s.geo?.country ?? "—" }, { key: "last_seen_at", label: "Last active", render: (s: any) => fmtDateTime(s.last_seen_at) }]} rows={sessions.data?.items} rowKey={(s: any) => s.id} loading={sessions.isLoading} columnPicker={false} caption="Sessions" /></Card></div>}
      {tab === "history" && <DataTable columns={[{ key: "at", label: "When", render: (l: any) => fmtDateTime(l.at) }, { key: "outcome", label: "Result" }, { key: "ip", label: "IP address" }, { key: "geo", label: "Where", render: (l: any) => l.geo?.city ?? l.geo?.country ?? "—" }, { key: "new_device", label: "", render: (l: any) => (l.new_device ? <Badge tone="warn">New device</Badge> : null) }]} rows={hist.data?.items} rowKey={(l: any) => l.id} loading={hist.isLoading} columnPicker={false} caption="Sign-in history for 90 days" emptyTitle="No history" />}
      {tab === "security" && (factors.isLoading ? <Skeleton /> : <Card title="Your second factors"><ul className="divide-y divide-line text-sm">{(factors.data?.items ?? []).map((f: any) => <li key={f.id} className="flex items-center justify-between py-2"><span>{f.label ?? f.type} <Badge>{f.type}</Badge></span><button className="btn btn-sm" onClick={() => confirm("Remove this factor?") && rmFactor.mutate(f.id)}>Remove</button></li>)}{(factors.data?.items ?? []).length === 0 && <li className="py-2 text-ink-muted">None enrolled.</li>}</ul><p className="mt-3 text-xs text-ink-muted">Ask your administrator to reset a lost authenticator.</p></Card>)}
      {tab === "prefs" && <Card title="Preferences" actions={<button className="btn btn-primary btn-sm" disabled={!Object.keys(p).length || save.isPending} onClick={() => save.mutate(undefined)}>Save</button>}>
        <div className="grid gap-3 sm:grid-cols-2"><TextField label="Display name" value={val("display_name")} onChange={(e) => setP({ ...p, display_name: e.target.value })} /><SelectField label="Landing page" value={val("landing_page", "dashboard")} onChange={(e) => setP({ ...p, landing_page: e.target.value })} options={["dashboard", "accounts", "payments", "transactions"]} /><SelectField label="Date format" value={val("date_format", "MMM d, yyyy")} onChange={(e) => setP({ ...p, date_format: e.target.value })} options={["MMM d, yyyy", "yyyy-MM-dd", "dd/MM/yyyy", "MM/dd/yyyy"]} /><SelectField label="Number format" value={val("number_format", "1,234.56")} onChange={(e) => setP({ ...p, number_format: e.target.value })} options={["1,234.56", "1.234,56", "1 234,56"]} /><SelectField label="Density" value={val("density", "comfortable")} onChange={(e) => setP({ ...p, density: e.target.value })} options={["comfortable", "compact"]} /><div className="space-y-2 pt-6"><CheckField label="Show debits as negative numbers" checked={!!val("debits_negative", true)} onChange={(v) => setP({ ...p, debits_negative: v })} /><CheckField label="Show debits in red" checked={!!val("debits_red", true)} onChange={(v) => setP({ ...p, debits_red: v })} /></div></div>
        <Alert tone="info" title="Changing your email or mobile">That needs a fresh verification code, and your contacts are alerted.</Alert></Card>}
    </div>
  );
}
