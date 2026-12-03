import { useMemo, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, ApiError } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { AmountField, CheckField, MultiSelect, SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, ErrorState, KV, PageHeader, Skeleton, StatusBadge, Tabs } from "@/components/ui/Layout";
import { Stepper } from "@/components/ui/Misc";
import { Modal } from "@/components/ui/Overlay";
import { fmtDate, fmtDateTime } from "@/lib/dates";
import { toast, useCan } from "@/lib/store";

/** Admin changes go to a second administrator unless dual administration is off; say so in plain words. */
const sent = (r: any) => (r?.status === "pending" || r?.pending ? "Sent for approval by a second administrator." : "Done.");

export function AdminUsers() {
  useScreen("admin-users", "Users");
  const nav = useNavigate();
  const can = useCan("admin.users.edit");
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [role, setRole] = useState("");
  const roles = useGet<any>("/admin/roles");
  const list = useGet<any>("/admin/users", { q, status, role, limit: 200 });
  return (
    <div>
      <PageHeader screenId="admin-users" title="Users" subtitle="People in your company who can sign in." actions={can && <Link className="btn btn-primary no-underline" to="/admin/users/new">Add user</Link>} />
      <div className="card mb-3 grid gap-3 p-3 sm:grid-cols-3"><TextField label="Search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name, user ID or email" /><SelectField label="Status" value={status} placeholder="Any" onChange={(e) => setStatus(e.target.value)} options={["active", "pending_activation", "suspended", "locked"]} /><SelectField label="Role" value={role} placeholder="Any" onChange={(e) => setRole(e.target.value)} options={(roles.data?.items ?? []).map((r: any) => r.name)} /></div>
      <DataTable columns={[{ key: "display_name", label: "Name", render: (u: any) => <span className="font-medium">{u.display_name}</span> }, { key: "login_id", label: "User ID" }, { key: "roles", label: "Roles", render: (u: any) => u.roles.map((r: any) => r.name).join(", ") }, { key: "status", label: "Status", render: (u: any) => <span className="flex gap-1"><StatusBadge status={u.status} />{u.locked && <Badge tone="bad">Locked</Badge>}</span> }, { key: "last_login_at", label: "Last sign-in", render: (u: any) => fmtDateTime(u.last_login_at) }]}
        rows={list.data?.items} rowKey={(u: any) => u.id} loading={list.isLoading} error={list.error} onRowClick={(u: any) => nav(`/admin/users/${u.id}`)} total={list.data?.total} storageKey="admin-users" caption="Users" emptyTitle="No users match" />
    </div>
  );
}

export function UserDetail() {
  const { id = "" } = useParams();
  useScreen("admin-user-detail", "User");
  const can = useCan("admin.users.edit");
  const q = useGet<any>(`/admin/users/${id}`);
  const roles = useGet<any>("/admin/roles");
  const [tab, setTab] = useState("profile");
  const [edit, setEdit] = useState<any>(null);
  const sessions = useGet<any>(tab === "sessions" ? `/admin/users/${id}/sessions` : null);
  const act = useMut((a: string) => api.post(`/admin/users/${id}/${a}`), { onOk: (r) => toast("ok", sent(r)) });
  const del = useMut(() => api.del(`/admin/users/${id}`), { onOk: (r) => toast("ok", sent(r)) });
  const save = useMut(() => api.patch(`/admin/users/${id}`, edit), { onOk: (r) => { toast("ok", sent(r)); setEdit(null); } });
  if (q.isLoading) return <Skeleton />;
  if (q.error) return <ErrorState error={q.error} />;
  const u = q.data;
  return (
    <div>
      <PageHeader screenId="admin-user-detail" title={u.display_name} subtitle={`${u.login_id} · ${u.email ?? ""}`} back={{ to: "/admin/users", label: "Users" }}
        actions={can && <><button className="btn" onClick={() => setEdit({ display_name: u.display_name, email: u.email ?? "", mobile: u.mobile ?? "", role_ids: u.roles.map((r: any) => r.id) })}>Edit</button><button className="btn" onClick={() => act.mutate("reset-password")}>Reset password</button><button className="btn" onClick={() => act.mutate("reset-mfa")}>Reset MFA</button>{u.locked && <button className="btn" onClick={() => act.mutate("unlock")}>Unlock</button>}{u.status === "suspended" ? <button className="btn" onClick={() => act.mutate("unsuspend")}>Unsuspend</button> : <button className="btn" onClick={() => act.mutate("suspend")}>Suspend</button>}<button className="btn btn-danger" onClick={() => confirm(`Delete ${u.display_name}?`) && del.mutate(undefined)}>Delete</button></>} />
      <div className="mb-3 flex gap-2"><StatusBadge status={u.status} />{u.locked && <Badge tone="bad">Locked</Badge>}{u.can_grant && <Badge tone="info">Can grant</Badge>}</div>
      <Tabs tabs={[{ key: "profile", label: "Profile and roles" }, { key: "access", label: "Effective access" }, { key: "limits", label: "Limits" }, { key: "signins", label: "Sign-ins and devices" }, { key: "sessions", label: "Sessions" }]} value={tab} onChange={setTab} />
      {tab === "profile" && <Card><KV items={[["User ID", u.login_id], ["Name", u.display_name], ["Email", u.email], ["Mobile", u.mobile], ["Time zone", u.timezone], ["Roles", u.roles.map((r: any) => r.name).join(", ") || "None"], ["Extra permissions", u.direct_permissions.length ? u.direct_permissions.join(", ") : "None"], ["MFA", u.mfa.map((m: any) => m.label ?? m.type).join(", ") || "Not enrolled"]] as any} /></Card>}
      {tab === "access" && <Card title={`${u.effective_permissions.length} permissions`}><ul className="columns-1 gap-6 text-xs sm:columns-2 lg:columns-3">{u.effective_permissions.map((p: string) => <li key={p} className="py-0.5 font-mono">{p}</li>)}</ul>{Object.keys(u.account_authority).length > 0 && <><h3 className="mb-1 mt-4 text-sm font-semibold">Limited to specific accounts</h3><ul className="text-sm">{Object.entries(u.account_authority).map(([k, v]: any) => <li key={k}><span className="font-mono text-xs">{k}</span>: {v.length} account(s)</li>)}</ul></>}</Card>}
      {tab === "limits" && <DataTable columns={[{ key: "rail", label: "Rail" }, { key: "sec_code", label: "SEC" }, { key: "per_txn", label: "Per transaction", align: "right" }, { key: "daily", label: "Daily", align: "right" }, { key: "weekly", label: "Weekly", align: "right" }, { key: "monthly", label: "Monthly", align: "right" }]} rows={u.limits} rowKey={(l: any) => l.id} columnPicker={false} caption="User limits" emptyTitle="No personal limits (company limits apply)" />}
      {tab === "signins" && <div className="grid gap-3 lg:grid-cols-2"><DataTable columns={[{ key: "at", label: "When", render: (l: any) => fmtDateTime(l.at) }, { key: "outcome", label: "Result" }, { key: "ip", label: "IP" }, { key: "new_device", label: "", render: (l: any) => (l.new_device ? <Badge tone="warn">New device</Badge> : null) }]} rows={u.logins} rowKey={(l: any) => String(l.at) + l.outcome} columnPicker={false} caption="Sign-in history" /><DataTable columns={[{ key: "label", label: "Device" }, { key: "last_seen", label: "Last seen", render: (d: any) => fmtDateTime(d.last_seen) }]} rows={u.devices} rowKey={(d: any) => d.label + d.last_seen} columnPicker={false} caption="Devices" emptyTitle="No devices" /></div>}
      {tab === "sessions" && <DataTable columns={[{ key: "created_at", label: "Started", render: (s: any) => fmtDateTime(s.created_at) }, { key: "ip", label: "IP" }, { key: "risk_score", label: "Risk", align: "right" }, { key: "revoked_at", label: "Ended", render: (s: any) => (s.revoked_at ? fmtDateTime(s.revoked_at) : <Badge tone="ok">Active</Badge>) }]} rows={sessions.data?.items} rowKey={(s: any) => s.id} loading={sessions.isLoading} columnPicker={false} caption="Sessions" emptyTitle="No sessions" />}
      <Modal open={!!edit} onClose={() => setEdit(null)} title="Edit user" footer={<><button className="btn" onClick={() => setEdit(null)}>Cancel</button><button className="btn btn-primary" onClick={() => save.mutate(undefined)} disabled={save.isPending}>Send for approval</button></>}>
        {edit && <div className="grid gap-3"><TextField label="Name" value={edit.display_name} onChange={(e) => setEdit({ ...edit, display_name: e.target.value })} /><TextField label="Email" value={edit.email} onChange={(e) => setEdit({ ...edit, email: e.target.value })} /><TextField label="Mobile" value={edit.mobile} onChange={(e) => setEdit({ ...edit, mobile: e.target.value })} /><MultiSelect label="Roles" value={edit.role_ids} onChange={(v) => setEdit({ ...edit, role_ids: v })} options={(roles.data?.items ?? []).map((r: any) => ({ value: r.id, label: r.name }))} /><p className="text-xs text-ink-muted">Changes are reviewed by a second administrator before they take effect.</p></div>}
      </Modal>
    </div>
  );
}

export function UserWizard() {
  useScreen("admin-user-wizard", "Add user");
  const nav = useNavigate();
  const [sp] = useSearchParams();
  const roles = useGet<any>("/admin/roles");
  const clone = useGet<any>(sp.get("clone") ? `/admin/users/${sp.get("clone")}/clone-template` : null);
  const [step, setStep] = useState(0);
  const [f, setF] = useState<any>({ login_id: "", display_name: "", email: "", mobile: "", role_ids: [], timezone: "America/New_York", per_txn: "", daily: "" });
  const [err, setErr] = useState<ApiError | null>(null);
  const [applied, setApplied] = useState(false);
  if (clone.data && !applied) { setF((x: any) => ({ ...x, role_ids: clone.data.role_ids })); setApplied(true); }
  const create = useMut(() => api.post("/admin/users", { login_id: f.login_id, display_name: f.display_name, email: f.email || undefined, mobile: f.mobile || undefined, role_ids: f.role_ids, timezone: f.timezone, limits: f.per_txn || f.daily ? [{ rail: "*", per_txn: f.per_txn || undefined, daily: f.daily || undefined }] : [] }), { quiet: true, onOk: (r) => { toast("ok", `User submitted. ${sent(r)}`); nav("/admin/users"); } });
  const go = () => { setErr(null); create.mutate(undefined, { onError: (e) => setErr(e as ApiError) }); };
  const ok0 = /^[A-Za-z0-9._-]{3,40}$/.test(f.login_id) && f.display_name.trim().length >= 2;
  return (
    <div>
      <PageHeader screenId="admin-user-wizard" title="Add user" subtitle="The user gets an invitation to set a password and enrol a second factor." back={{ to: "/admin/users", label: "Users" }} />
      <Stepper steps={["Who", "Access", "Limits", "Review"]} current={step} />
      <Card className="mt-3">
        {err && <div className="mb-3"><Alert tone="bad" title="This user could not be added">{err.message}</Alert></div>}
        {step === 0 && <div className="grid gap-3 sm:grid-cols-2"><TextField label="User ID" value={f.login_id} onChange={(e) => setF({ ...f, login_id: e.target.value })} help="Letters, numbers, dot, dash and underscore" required /><TextField label="Full name" value={f.display_name} onChange={(e) => setF({ ...f, display_name: e.target.value })} required /><TextField label="Email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /><TextField label="Mobile" value={f.mobile} onChange={(e) => setF({ ...f, mobile: e.target.value })} /></div>}
        {step === 1 && <div><MultiSelect label="Roles" value={f.role_ids} onChange={(v) => setF({ ...f, role_ids: v })} options={(roles.data?.items ?? []).map((r: any) => ({ value: r.id, label: `${r.name} (${r.permissions.length} permissions)` }))} placeholder="Choose roles" /><p className="mt-2 text-sm text-ink-soft">You can give someone only what you hold yourself, unless you are marked as able to grant.</p></div>}
        {step === 2 && <div className="grid gap-3 sm:grid-cols-2"><AmountField label="Per-transaction limit (all rails)" value={f.per_txn} onChange={(v) => setF({ ...f, per_txn: v })} /><AmountField label="Daily limit (all rails)" value={f.daily} onChange={(v) => setF({ ...f, daily: v })} /><p className="text-sm text-ink-muted sm:col-span-2">Limits can never be above the company limits set by the bank. Leave blank to use the company limits.</p></div>}
        {step === 3 && <KV items={[["User ID", f.login_id], ["Name", f.display_name], ["Email", f.email || "—"], ["Roles", (roles.data?.items ?? []).filter((r: any) => f.role_ids.includes(r.id)).map((r: any) => r.name).join(", ") || "None"], ["Per-transaction limit", f.per_txn || "Company limit"], ["Daily limit", f.daily || "Company limit"]] as any} />}
        <div className="mt-4 flex justify-between"><button className="btn" disabled={step === 0} onClick={() => setStep(step - 1)}>Back</button>{step < 3 ? <button className="btn btn-primary" disabled={step === 0 && !ok0} onClick={() => setStep(step + 1)}>Next</button> : <button className="btn btn-primary" disabled={create.isPending} onClick={go}>Submit for approval</button>}</div>
      </Card>
    </div>
  );
}

export function Roles() {
  useScreen("admin-roles", "Roles");
  const can = useCan("admin.roles.edit");
  const q = useGet<any>("/admin/roles");
  const tree = useGet<any>(can ? "/admin/permissions" : null);
  const [edit, setEdit] = useState<any>(null);
  const [open, setOpen] = useState<string | null>(null);
  const save = useMut(() => (edit.id ? api.patch(`/admin/roles/${edit.id}`, { name: edit.name, description: edit.description, permissions: edit.permissions }) : api.post("/admin/roles", { name: edit.name, description: edit.description, permissions: edit.permissions })), { onOk: (r) => { toast("ok", sent(r)); setEdit(null); } });
  const del = useMut((id: string) => api.del(`/admin/roles/${id}`), { onOk: (r) => toast("ok", sent(r)) });
  const toggle = (p: string) => setEdit({ ...edit, permissions: edit.permissions.includes(p) ? edit.permissions.filter((x: string) => x !== p) : [...edit.permissions, p] });
  return (
    <div>
      <PageHeader screenId="admin-roles" title="Roles" subtitle="Standard roles are fixed. Copy one to make your own." actions={can && <button className="btn btn-primary" onClick={() => setEdit({ name: "", description: "", permissions: [] })}>New role</button>} />
      <DataTable columns={[{ key: "name", label: "Role", render: (r: any) => <span className="font-medium">{r.name}{r.is_system && <Badge>Standard</Badge>}</span> }, { key: "description", label: "Description" }, { key: "user_count", label: "Users", align: "right" }, { key: "permissions", label: "Permissions", align: "right", render: (r: any) => r.permissions.length },
        { key: "a", label: "", render: (r: any) => <span className="flex gap-1"><button className="btn btn-sm" onClick={() => setOpen(r.id)}>View</button>{can && <button className="btn btn-sm" onClick={() => setEdit({ name: r.is_system ? `${r.name} (copy)` : r.name, description: r.description, permissions: r.permissions, id: r.is_system ? undefined : r.id })}>{r.is_system ? "Copy" : "Edit"}</button>}{can && !r.is_system && <button className="btn btn-sm" onClick={() => confirm(`Delete ${r.name}?`) && del.mutate(r.id)}>Delete</button>}</span> }]}
        rows={q.data?.items} rowKey={(r: any) => r.id} loading={q.isLoading} error={q.error} columnPicker={false} caption="Roles" emptyTitle="No roles" />
      <Modal open={!!open} onClose={() => setOpen(null)} title={q.data?.items.find((r: any) => r.id === open)?.name ?? ""} size="lg"><ul className="columns-1 gap-6 text-xs sm:columns-2">{q.data?.items.find((r: any) => r.id === open)?.permissions.map((p: string) => <li key={p} className="py-0.5 font-mono">{p}</li>)}</ul></Modal>
      <Modal open={!!edit} onClose={() => setEdit(null)} title={edit?.id ? "Edit role" : "New role"} size="xl" footer={<><button className="btn" onClick={() => setEdit(null)}>Cancel</button><button className="btn btn-primary" disabled={!edit?.name || edit?.name.length < 2 || !edit?.permissions.length || save.isPending} onClick={() => save.mutate(undefined)}>Send for approval</button></>}>
        {edit && <div className="space-y-3"><div className="grid gap-3 sm:grid-cols-2"><TextField label="Role name" value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /><TextField label="Description" value={edit.description ?? ""} onChange={(e) => setEdit({ ...edit, description: e.target.value })} /></div>
          <p className="text-sm text-ink-soft">{edit.permissions.length} permissions chosen</p>
          <div className="max-h-[50vh] space-y-2 overflow-auto">{(tree.data?.services ?? []).filter((s: any) => s.enabled).map((s: any) => <details key={s.code} className="rounded-lg border border-line p-2"><summary className="cursor-pointer text-sm font-medium">{s.name} <span className="text-xs text-ink-muted">({s.permissions.filter((p: any) => edit.permissions.includes(p.code)).length}/{s.permissions.length})</span></summary><div className="mt-2 grid gap-1 sm:grid-cols-2">{s.permissions.map((p: any) => <CheckField key={p.code} label={<span><span className="font-mono text-xs">{p.code}</span><span className="block text-xs text-ink-muted">{p.description}</span></span>} checked={edit.permissions.includes(p.code)} onChange={() => toggle(p.code)} />)}</div></details>)}</div></div>}
      </Modal>
    </div>
  );
}

export function Matrix() {
  useScreen("admin-matrix", "Entitlements matrix");
  const can = useCan("admin.entitlements.edit");
  const [q, setQ] = useState("");
  const [service, setService] = useState("");
  const m = useGet<any>("/admin/entitlements", { q, service });
  const roles = useGet<any>("/admin/roles");
  const [edit, setEdit] = useState<any>(null);
  const [diff, setDiff] = useState<any>(null);
  const body = { changes: edit ? [{ user_id: edit.id, grant: [], revoke: [], role_ids: edit.role_ids }] : [] };
  const preview = useMut(() => api.post("/admin/entitlements/preview", body), { onOk: setDiff, invalidate: [] });
  const apply = useMut(() => api.patch("/admin/entitlements", body), { onOk: (r) => { toast("ok", sent(r)); setEdit(null); setDiff(null); } });
  const services = (m.data?.services ?? []).filter((s: any) => s.enabled);
  return (
    <div>
      <PageHeader screenId="admin-matrix" title="Entitlements matrix" subtitle="Who can do what, in one grid. Numbers are the permissions each person holds in each service." />
      <div className="card mb-3 grid gap-3 p-3 sm:grid-cols-3"><TextField label="Find a user" value={q} onChange={(e) => setQ(e.target.value)} /><SelectField label="Service" value={service} placeholder="All services" onChange={(e) => setService(e.target.value)} options={services.map((s: any) => ({ value: s.code, label: s.name }))} /></div>
      {m.isLoading ? <Skeleton /> : (
        <div className="card overflow-auto"><table className="w-full text-sm"><caption className="sr-only">Entitlements by user and service</caption><thead><tr><th className="sticky left-0 bg-surface-alt p-2 text-left">User</th>{services.map((s: any) => <th key={s.code} scope="col" className="whitespace-nowrap bg-surface-alt p-2 text-left text-xs font-semibold">{s.name}</th>)}{can && <th className="bg-surface-alt p-2" />}</tr></thead>
          <tbody>{m.data.users.map((u: any) => <tr key={u.id} className="border-t border-line"><th scope="row" className="sticky left-0 bg-surface p-2 text-left font-normal"><Link to={`/admin/users/${u.id}`}>{u.display_name}</Link><span className="block text-xs text-ink-muted">{u.roles.join(", ")}</span></th>{services.map((s: any) => { const n = u.by_service[s.code]?.length ?? 0; return <td key={s.code} className={`p-2 text-center tabular-nums ${n ? "" : "text-ink-muted"}`}>{n || "—"}</td>; })}{can && <td className="p-2"><button className="btn btn-sm" onClick={() => setEdit({ id: u.id, name: u.display_name, role_ids: (roles.data?.items ?? []).filter((r: any) => u.roles.includes(r.name)).map((r: any) => r.id) })}>Change roles</button></td>}</tr>)}</tbody></table></div>)}
      <Modal open={!!edit} onClose={() => { setEdit(null); setDiff(null); }} title={`Change roles: ${edit?.name ?? ""}`} footer={<><button className="btn" onClick={() => { setEdit(null); setDiff(null); }}>Cancel</button>{!diff ? <button className="btn btn-primary" onClick={() => preview.mutate(undefined)}>Preview the change</button> : <button className="btn btn-primary" onClick={() => apply.mutate(undefined)} disabled={apply.isPending}>Send for approval</button>}</>}>
        {edit && <><MultiSelect label="Roles" value={edit.role_ids} onChange={(v) => { setEdit({ ...edit, role_ids: v }); setDiff(null); }} options={(roles.data?.items ?? []).map((r: any) => ({ value: r.id, label: r.name }))} />{diff && <div className="mt-3 rounded-lg bg-surface-alt p-3 text-sm"><p className="font-semibold">What changes</p><p>Roles before: {diff.diff[0].roles_before.length}, after: {diff.diff[0].roles_after.length}. Permissions today: {diff.diff[0].permissions_before}.</p></div>}</>}
      </Modal>
    </div>
  );
}

export function Limits() {
  useScreen("admin-limits", "Limits");
  const can = useCan("admin.limits.edit");
  const q = useGet<any>("/admin/limits");
  const users = useGet<any>("/admin/users", { limit: 200 });
  const [edit, setEdit] = useState<any>(null);
  const save = useMut(() => api.put("/admin/limits", { user_id: edit.user_id, limits: [{ rail: edit.rail, per_txn: edit.per_txn || undefined, daily: edit.daily || undefined }] }), { onOk: (r) => { toast("ok", sent(r)); setEdit(null); } });
  return (
    <div>
      <PageHeader screenId="admin-limits" title="Limits" subtitle="Company limits are set by the bank. You can set lower limits for people." actions={can && <button className="btn btn-primary" onClick={() => setEdit({ user_id: "", rail: "*", per_txn: "", daily: "" })}>Set a user limit</button>} />
      <DataTable columns={[{ key: "scope_name", label: "Applies to" }, { key: "rail", label: "Rail" }, { key: "sec_code", label: "SEC" }, { key: "per_txn", label: "Per transaction", align: "right" }, { key: "daily", label: "Daily", align: "right" }, { key: "weekly", label: "Weekly", align: "right" }, { key: "monthly", label: "Monthly", align: "right" }]}
        rows={q.data?.items} rowKey={(l: any) => l.id} loading={q.isLoading} error={q.error} storageKey="admin-limits" caption="Limits" emptyTitle="No limits" />
      <Modal open={!!edit} onClose={() => setEdit(null)} title="Set a user limit" size="sm" footer={<><button className="btn" onClick={() => setEdit(null)}>Cancel</button><button className="btn btn-primary" disabled={!edit?.user_id || save.isPending} onClick={() => save.mutate(undefined)}>Send for approval</button></>}>
        {edit && <div className="space-y-3"><SelectField label="User" value={edit.user_id} placeholder="Choose" onChange={(e) => setEdit({ ...edit, user_id: e.target.value })} options={(users.data?.items ?? []).map((u: any) => ({ value: u.id, label: u.display_name }))} /><SelectField label="Rail" value={edit.rail} onChange={(e) => setEdit({ ...edit, rail: e.target.value })} options={[{ value: "*", label: "All rails" }, "ach_credit", "ach_debit", "wire_domestic", "wire_intl", "instant", "book", "check"]} /><AmountField label="Per transaction" value={edit.per_txn} onChange={(v) => setEdit({ ...edit, per_txn: v })} /><AmountField label="Daily" value={edit.daily} onChange={(v) => setEdit({ ...edit, daily: v })} /></div>}
      </Modal>
    </div>
  );
}

export const _u = { useMemo, fmtDate };
