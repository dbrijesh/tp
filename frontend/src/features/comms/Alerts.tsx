import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { CheckField, DateField, MultiSelect, SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, EmptyState, KV, PageHeader, Skeleton, StatusBadge, Tabs } from "@/components/ui/Layout";
import { Drawer, Modal } from "@/components/ui/Overlay";
import { fmtDateTime, timeAgo } from "@/lib/dates";
import { useCan } from "@/lib/store";

export function AlertsCentre() {
  useScreen("alerts", "Alerts centre");
  const nav = useNavigate();
  const [state, setState] = useState("all");
  const [sev, setSev] = useState<string[]>([]);
  const [qs, setQs] = useState("");
  const [from, setFrom] = useState("");
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [open, setOpen] = useState<string | null>(null);
  const [page, setPage] = useState(0);
  const body = { state, severities: sev, q: qs || undefined, date_from: from || undefined, limit: 50, offset: page * 50 };
  const q = useQuery<any>({ queryKey: ["alerts-search", body], queryFn: () => api.post("/alerts/search", body), placeholderData: (p: any) => p });
  const act = useMut((v: { a: string; ids?: string[]; all?: boolean }) => api.post(`/alerts/${v.a}`, { ids: v.ids ?? [], all: !!v.all }), { onOk: () => { setSel(new Set()); q.refetch(); } });
  const detail = useGet<any>(open ? `/alerts/${open}` : null);
  const items: any[] = q.data?.items ?? [];
  return (
    <div>
      <PageHeader screenId="alerts" title="Alerts centre" subtitle={q.data ? `${q.data.total} alerts` : undefined} actions={<><Link className="btn no-underline" to="/alerts/settings">Settings</Link><Link className="btn no-underline" to="/alerts/guide">Guide</Link></>} />
      <Tabs tabs={[{ key: "all", label: "All" }, { key: "unread", label: "Unread" }, { key: "read", label: "Read" }, { key: "archived", label: "Archived" }]} value={state} onChange={(k) => { setState(k); setPage(0); setSel(new Set()); }} />
      <div className="card mb-3 grid gap-3 p-3 sm:grid-cols-4"><TextField label="Search" value={qs} onChange={(e) => { setQs(e.target.value); setPage(0); }} /><MultiSelect label="Severity" value={sev} onChange={(v) => { setSev(v); setPage(0); }} options={["info", "warning", "critical"].map((s) => ({ value: s, label: s }))} /><DateField label="Since" value={from} onChange={setFrom} /></div>
      <div className="mb-2 flex flex-wrap items-center gap-2 text-sm">{sel.size > 0 ? <><strong>{sel.size} selected</strong><button className="btn btn-sm" onClick={() => act.mutate({ a: "mark-read", ids: [...sel] })}>Mark read</button><button className="btn btn-sm" onClick={() => act.mutate({ a: "mark-unread", ids: [...sel] })}>Mark unread</button>{state === "archived" ? <button className="btn btn-sm" onClick={() => act.mutate({ a: "unarchive", ids: [...sel] })}>Restore</button> : <button className="btn btn-sm" onClick={() => act.mutate({ a: "archive", ids: [...sel] })}>Archive</button>}</> : <><button className="btn btn-sm" onClick={() => act.mutate({ a: "mark-read", all: true })}>Mark all read</button>{state !== "archived" && <button className="btn btn-sm" onClick={() => confirm("Archive every alert?") && act.mutate({ a: "archive", all: true })}>Archive all</button>}</>}</div>
      <DataTable columns={[{ key: "title", label: "Alert", render: (a: any) => <span className={a.read ? "" : "font-bold"}>{a.title}</span> }, { key: "severity", label: "Severity", render: (a: any) => <StatusBadge status={a.severity === "critical" ? "critical" : a.severity === "warning" ? "warning" : "info"} /> }, { key: "type_name", label: "Type" }, { key: "created_at", label: "When", render: (a: any) => timeAgo(a.created_at) }]}
        rows={items} rowKey={(a: any) => a.id} loading={q.isLoading} error={q.error} selectable selected={sel} onSelect={setSel} onRowClick={(a: any) => setOpen(a.id)} total={q.data?.total} page={page} pageSize={50} onPage={setPage} columnPicker={false} caption="Alerts" emptyTitle="No alerts" />
      <Drawer open={!!open} onClose={() => { setOpen(null); q.refetch(); }} title={detail.data?.title ?? "Alert"}>
        {detail.data ? <div className="space-y-4"><p className="text-sm">{detail.data.body}</p><p className="text-xs text-ink-muted">{fmtDateTime(detail.data.created_at)} · {detail.data.severity}</p>{detail.data.link && <button className="btn btn-primary" onClick={() => nav(detail.data.link)}>Go to it</button>}
          <Card title="Where it was sent"><ul className="divide-y divide-line text-sm">{detail.data.deliveries.map((d: any, i: number) => <li key={i} className="flex justify-between py-1.5"><span>{d.channel}{d.destination ? ` · ${d.destination}` : ""}</span><span><StatusBadge status={d.status === "sent" || d.status === "delivered" ? "done" : d.status === "failed" ? "failed" : "queued"} /></span></li>)}{detail.data.deliveries.length === 0 && <li className="py-1.5 text-ink-muted">Shown in the app only.</li>}</ul></Card></div> : <Skeleton />}
      </Drawer>
    </div>
  );
}

export function AlertSubscriptions() {
  useScreen("alert-subscriptions", "Alert subscriptions");
  const can = useCan("alerts.subscribe");
  const q = useGet<any>("/alert-types");
  const [edit, setEdit] = useState<any>(null);
  const save = useMut(() => api.put(`/alert-subscriptions/${edit.code}`, { enabled: edit.enabled, channels: edit.channels, params: edit.params, quiet_hours: edit.quiet ? { start: edit.qstart, end: edit.qend } : null }), { okMessage: "Saved", onOk: () => setEdit(null) });
  const open = (t: any) => { const s = t.subscription; setEdit({ code: t.code, name: t.name, schema: t.params_schema ?? {}, enabled: s?.enabled ?? false, channels: s?.channels?.length ? s.channels : ["in_app"], params: s?.params ?? {}, quiet: !!s?.quiet_hours, qstart: s?.quiet_hours?.start ?? "22:00", qend: s?.quiet_hours?.end ?? "07:00", mandatory: t.mandatory || s?.mandatory }); };
  const [cat, setCat] = useState("");
  const cats = q.data?.categories ?? [];
  const shown = cats.filter((c: any) => !cat || c.category === cat);
  return (
    <div>
      <PageHeader screenId="alert-subscriptions" title="Alert subscriptions" subtitle="Choose which alerts you get and how." actions={<Link className="btn no-underline" to="/alerts/contacts">Contact points</Link>} />
      <div className="mb-3 w-64"><SelectField label="Category" value={cat} placeholder="All" onChange={(e) => setCat(e.target.value)} options={cats.map((c: any) => c.category)} /></div>
      {q.isLoading ? <Skeleton /> : shown.map((c: any) => (
        <Card key={c.category} title={c.category} className="mb-3" pad={false}>
          <ul className="divide-y divide-line">{c.types.map((t: any) => (
            <li key={t.code} className="flex items-center justify-between gap-3 px-4 py-2.5 text-sm"><span className="min-w-0"><span className="font-medium">{t.name}</span> {t.mandatory && <Badge tone="warn">Mandatory</Badge>}<span className="block text-xs text-ink-muted">{t.description}</span></span>
              <span className="flex items-center gap-2 shrink-0">{t.subscription?.enabled ? <Badge tone="ok">On · {(t.subscription.channels ?? []).join(", ")}</Badge> : <Badge>Off</Badge>}{can && <button className="btn btn-sm" onClick={() => open(t)}>Set up</button>}</span></li>))}</ul></Card>))}
      <Modal open={!!edit} onClose={() => setEdit(null)} title={edit?.name ?? ""} footer={<><button className="btn" onClick={() => setEdit(null)}>Cancel</button><button className="btn btn-primary" disabled={save.isPending} onClick={() => save.mutate(undefined)}>Save</button></>}>
        {edit && <div className="space-y-3"><CheckField label="Send me this alert" checked={edit.enabled} onChange={(v) => setEdit({ ...edit, enabled: v })} disabled={edit.mandatory} help={edit.mandatory ? "This alert is mandatory and cannot be switched off." : undefined} />
          <fieldset><legend className="label">How</legend><div className="flex flex-wrap gap-4">{(q.data?.channels ?? []).map((ch: string) => <CheckField key={ch} label={ch.replace(/_/g, " ")} checked={edit.channels.includes(ch)} onChange={(v) => setEdit({ ...edit, channels: v ? [...edit.channels, ch] : edit.channels.filter((x: string) => x !== ch) })} />)}</div></fieldset>
          {Object.entries(edit.schema).map(([k, spec]: any) => <TextField key={k} label={spec.label ?? k} type={spec.type === "number" ? "number" : "text"} value={edit.params[k] ?? ""} onChange={(e) => setEdit({ ...edit, params: { ...edit.params, [k]: e.target.value } })} />)}
          <CheckField label="Quiet hours (hold non-critical alerts)" checked={edit.quiet} onChange={(v) => setEdit({ ...edit, quiet: v })} />{edit.quiet && <div className="grid grid-cols-2 gap-3"><TextField label="From" type="time" value={edit.qstart} onChange={(e) => setEdit({ ...edit, qstart: e.target.value })} /><TextField label="To" type="time" value={edit.qend} onChange={(e) => setEdit({ ...edit, qend: e.target.value })} /></div>}</div>}
      </Modal>
    </div>
  );
}

export function ContactPoints() {
  useScreen("contact-points", "Contact points");
  const can = useCan("alerts.contacts");
  const q = useGet<any>("/contact-points");
  const [type, setType] = useState("email");
  const [value, setValue] = useState("");
  const [verify, setVerify] = useState<any>(null);
  const [code, setCode] = useState("");
  const add = useMut(() => api.post("/contact-points", { type, value }), { onOk: (r) => { setValue(""); if (!r.verified) setVerify(r); } });
  const ver = useMut(() => api.post(`/contact-points/${verify.id}/verify`, { code }), { okMessage: "Verified", onOk: () => { setVerify(null); setCode(""); } });
  const resend = useMut((id: string) => api.post(`/contact-points/${id}/resend`), { okMessage: "A new code was sent" });
  const del = useMut((id: string) => api.del(`/contact-points/${id}`), { okMessage: "Removed" });
  return (
    <div>
      <PageHeader screenId="contact-points" title="Contact points" subtitle="Where your alerts can go. Each one is verified with a code. Adding or removing one alerts you." back={{ to: "/alerts/settings", label: "Subscriptions" }} />
      <Alert tone="info" title="Demo codes">Verification codes appear in the <Link to="/dev/mailbox">demo mailbox</Link> and <Link to="/dev/sms">SMS outbox</Link>.</Alert>
      {can && <Card title="Add a contact" className="my-3"><div className="grid gap-3 sm:grid-cols-4"><SelectField label="Type" value={type} onChange={(e) => setType(e.target.value)} options={["email", "sms", "voice", "push", "webhook"]} /><div className="sm:col-span-2"><TextField label={type === "email" ? "Email address" : type === "webhook" ? "URL" : "Phone with country code"} value={value} onChange={(e) => setValue(e.target.value)} /></div><button className="btn btn-primary mt-6" disabled={value.length < 3 || add.isPending} onClick={() => add.mutate(undefined)}>Add</button></div></Card>}
      <DataTable columns={[{ key: "type", label: "Type" }, { key: "value", label: "Contact" }, { key: "verified", label: "Status", render: (c: any) => (c.verified ? <Badge tone="ok">Verified</Badge> : <Badge tone="warn">Needs code</Badge>) }, { key: "a", label: "", render: (c: any) => can && <span className="flex gap-1">{!c.verified && <><button className="btn btn-sm" onClick={() => setVerify(c)}>Enter code</button><button className="btn btn-sm" onClick={() => resend.mutate(c.id)}>Resend</button></>}<button className="btn btn-sm" onClick={() => confirm("Remove this contact?") && del.mutate(c.id)}>Remove</button></span> }]}
        rows={q.data?.items} rowKey={(c: any) => c.id} loading={q.isLoading} columnPicker={false} caption="Contacts" emptyTitle="No contacts yet" />
      {q.data?.profile && <p className="mt-3 text-sm text-ink-muted">From your profile: {q.data.profile.email}{q.data.profile.mobile ? ` · ${q.data.profile.mobile}` : ""}</p>}
      <Modal open={!!verify} onClose={() => setVerify(null)} title="Enter the code" size="sm" footer={<><button className="btn" onClick={() => setVerify(null)}>Later</button><button className="btn btn-primary" disabled={code.length < 4 || ver.isPending} onClick={() => ver.mutate(undefined)}>Verify</button></>}><TextField label={`Code sent to ${verify?.value ?? ""}`} inputMode="numeric" value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} /></Modal>
    </div>
  );
}

export function AlertsGuide() {
  useScreen("alerts-guide", "Alerts guide");
  const q = useGet<any>("/alert-guide");
  const [f, setF] = useState("");
  const items = useMemo(() => (q.data?.items ?? []).filter((i: any) => !f || `${i.name} ${i.category} ${i.what_triggers_it}`.toLowerCase().includes(f.toLowerCase())), [q.data, f]);
  return (
    <div>
      <PageHeader screenId="alerts-guide" title="Alerts guide" subtitle="What each alert means and how we suggest you set it." back={{ to: "/alerts", label: "Alerts" }} />
      <div className="mb-3 w-72"><TextField label="Find an alert" value={f} onChange={(e) => setF(e.target.value)} /></div>
      {q.isLoading ? <Skeleton /> : items.length === 0 ? <EmptyState title="Nothing matches" /> : <div className="grid gap-3 lg:grid-cols-2">{items.map((i: any) => (
        <Card key={i.code} title={i.name} actions={<Badge tone={i.severity === "critical" ? "bad" : i.severity === "warning" ? "warn" : "info"}>{i.severity}</Badge>}>
          <KV cols={1} items={[["What triggers it", i.what_triggers_it], ["Our suggestion", i.recommended_setting], ["Can you switch it off?", i.can_switch_off ? "Yes" : "No, it is a required security alert"], ["Settings you can change", i.settings.join(", ") || "None"]] as any} />
          <p className="mt-2 text-sm"><Link to={i.academy_link}>Learn more in the Academy</Link></p></Card>))}</div>}
    </div>
  );
}
