import { useEffect, useMemo, useState } from "react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { AmountField, CheckField, DateField, MultiSelect, SelectField, TextArea, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, KV, Kpi, PageHeader, Skeleton, StatusBadge, Tabs } from "@/components/ui/Layout";
import { Markdown } from "@/components/ui/Misc";
import { Modal } from "@/components/ui/Overlay";
import { fmtDate, fmtDateTime, timeAgo } from "@/lib/dates";
import { toast, useCan } from "@/lib/store";

export function BoCrm() {
  useScreen("bo-crm", "Specialist workspace");
  const can = useCan("bo.crm.act");
  const [queue, setQueue] = useState("");
  const [status, setStatus] = useState("open");
  const [mine, setMine] = useState(false);
  const q = useGet<any>("/bo/crm/cases", { queue: queue || undefined, status: status === "all" ? undefined : status, mine: mine || undefined });
  const [open, setOpen] = useState<string | null>(null);
  const c = useGet<any>(open ? `/bo/crm/cases/${open}` : null);
  const [reply, setReply] = useState("");
  const [internal, setInternal] = useState(false);
  const [st, setSt] = useState("");
  const send = useMut(() => api.post(`/bo/crm/cases/${open}/reply`, { body: reply, internal, status: st || undefined }), { okMessage: "Sent", onOk: () => setReply("") });
  const patch = useMut((v: any) => api.patch(`/bo/crm/cases/${open}`, v), { okMessage: "Case updated" });
  const cs = c.data;
  return (
    <div>
      <PageHeader screenId="bo-crm" title="Specialist workspace" subtitle="Cases from client messages, calls and service requests." />
      <div className="card mb-3 grid gap-3 p-3 sm:grid-cols-4"><SelectField label="Queue" value={queue} placeholder="All queues" onChange={(e) => setQueue(e.target.value)} options={q.data?.queues ?? []} /><SelectField label="Status" value={status} onChange={(e) => setStatus(e.target.value)} options={[{ value: "open", label: "Open" }, { value: "all", label: "All" }, "new", "assigned", "in_progress", "waiting_on_client", "resolved", "closed"]} /><div className="pt-6"><CheckField label="Only mine" checked={mine} onChange={setMine} /></div></div>
      <DataTable columns={[{ key: "case_number", label: "Case", render: (x: any) => <span className="font-medium">{x.case_number}</span> }, { key: "company", label: "Client" }, { key: "subject", label: "Subject" }, { key: "queue", label: "Queue" }, { key: "priority", label: "Priority", render: (x: any) => <Badge tone={x.priority === "high" ? "bad" : "neutral"}>{x.priority}</Badge> }, { key: "status", label: "Status", render: (x: any) => x.status.replace(/_/g, " ") }, { key: "created_at", label: "Opened", render: (x: any) => timeAgo(x.created_at) }]}
        rows={q.data?.items} rowKey={(x: any) => x.case_number} loading={q.isLoading} error={q.error} onRowClick={(x: any) => setOpen(x.case_number)} columnPicker={false} caption="Cases" emptyTitle="No cases" />
      <Modal open={!!open} onClose={() => setOpen(null)} title={cs ? `${cs.case_number} · ${cs.company}` : "Case"} size="xl">
        {!cs ? <Skeleton /> : <div className="grid gap-3 lg:grid-cols-3"><div className="space-y-3 lg:col-span-2"><p className="text-sm font-semibold">{cs.subject}</p>
          {cs.thread && <ul className="space-y-2" aria-label="Conversation">{cs.thread.messages.map((m: any) => <li key={m.id} className={`rounded-lg p-3 text-sm ${m.author_type === "client" ? "bg-surface-alt" : "bg-brand-50"}`}><p className="whitespace-pre-wrap">{m.body}</p><p className="mt-1 text-xs text-ink-muted">{m.author} · {fmtDateTime(m.at)}</p></li>)}</ul>}
          {cs.service_request && <Card title="Service request"><KV items={[["Type", cs.service_request.type_label], ["Reference", cs.service_request.reference], ["Details", JSON.stringify(cs.service_request.details_json ?? cs.service_request.form_json ?? {})]] as any} cols={1} /></Card>}
          {cs.notes?.length > 0 && <Card title="Internal notes"><ul className="text-sm">{cs.notes.map((n: any, i: number) => <li key={i} className="py-1">{n.text}<span className="block text-xs text-ink-muted">{n.by} · {fmtDateTime(n.at)}</span></li>)}</ul></Card>}
          {can && <Card title="Reply"><div className="space-y-2"><TextArea label="Message" value={reply} onChange={(e) => setReply(e.target.value)} rows={4} /><div className="flex flex-wrap items-center gap-3"><CheckField label="Internal note (not shown to the client)" checked={internal} onChange={setInternal} />{!internal && <SelectField label="" aria-label="Set status" value={st} placeholder="Keep status" onChange={(e) => setSt(e.target.value)} options={["in_progress", "waiting_on_client", "resolved"]} />}<button className="btn btn-primary" disabled={!reply.trim() || send.isPending} onClick={() => send.mutate(undefined)}>{internal ? "Add note" : "Send to client"}</button></div></div></Card>}</div>
          <Card title="Case">{can && <div className="space-y-2"><SelectField label="Status" value={cs.status} onChange={(e) => patch.mutate({ status: e.target.value })} options={["new", "assigned", "in_progress", "waiting_on_client", "resolved", "closed"]} /><SelectField label="Priority" value={cs.priority} onChange={(e) => patch.mutate({ priority: e.target.value })} options={["low", "normal", "high"]} /></div>}<KV cols={1} items={[["Queue", cs.queue], ["Source", cs.source_type], ["Opened", fmtDateTime(cs.created_at)], ["Rating", cs.thread?.rating ?? "—"]] as any} /></Card></div>}
      </Modal>
    </div>
  );
}

export function BoBulletins() {
  useScreen("bo-crm", "Bulletins");
  const can = useCan("bo.bulletins.edit");
  const q = useGet<any>("/bo/bulletins");
  const [adding, setAdding] = useState(false);
  const [f, setF] = useState<any>({ title: "", body_md: "", priority: "normal", segments: [], start_at: "", end_at: "", banner: false });
  const add = useMut(() => api.post("/bo/bulletins", { ...f, start_at: f.start_at || undefined, end_at: f.end_at || undefined }), { okMessage: "Published", onOk: () => setAdding(false) });
  const end = useMut((id: string) => api.del(`/bo/bulletins/${id}`), { okMessage: "Ended" });
  return (
    <div>
      <PageHeader screenId="bo-crm" title="Bulletins" subtitle="Announcements for clients, by segment or company." actions={can && <button className="btn btn-primary" onClick={() => setAdding(true)}>New bulletin</button>} />
      <DataTable columns={[{ key: "title", label: "Title", render: (b: any) => <span className="font-medium">{b.title}</span> }, { key: "priority", label: "Priority", render: (b: any) => (b.priority === "important" ? <Badge tone="warn">Important</Badge> : "Normal") }, { key: "start_at", label: "From", render: (b: any) => fmtDate(b.start_at) }, { key: "end_at", label: "Until", render: (b: any) => (b.end_at ? fmtDate(b.end_at) : "Open-ended") }, { key: "read_count", label: "Read by", align: "right" }, { key: "a", label: "", render: (b: any) => can && <button className="btn btn-sm" onClick={() => end.mutate(b.id)}>End now</button> }]} rows={q.data?.items} rowKey={(b: any) => b.id} loading={q.isLoading} columnPicker={false} caption="Bulletins" emptyTitle="No bulletins" />
      <Modal open={adding} onClose={() => setAdding(false)} title="New bulletin" footer={<><button className="btn" onClick={() => setAdding(false)}>Cancel</button><button className="btn btn-primary" disabled={f.title.length < 3 || f.body_md.length < 3} onClick={() => add.mutate(undefined)}>Publish</button></>}>
        <div className="space-y-3"><TextField label="Title" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /><TextArea label="Message (Markdown)" value={f.body_md} onChange={(e) => setF({ ...f, body_md: e.target.value })} rows={5} /><div className="grid gap-3 sm:grid-cols-2"><SelectField label="Priority" value={f.priority} onChange={(e) => setF({ ...f, priority: e.target.value })} options={["normal", "important"]} /><MultiSelect label="Segments (blank = everyone)" value={f.segments} onChange={(v) => setF({ ...f, segments: v })} options={["corporate", "mid_market", "small_business", "public", "healthcare"].map((s) => ({ value: s, label: s }))} /><DateField label="Starts (blank = now)" value={f.start_at} onChange={(v) => setF({ ...f, start_at: v })} /><DateField label="Ends" value={f.end_at} onChange={(v) => setF({ ...f, end_at: v })} /></div><CheckField label="Show as a banner at the top of the app" checked={f.banner} onChange={(v) => setF({ ...f, banner: v })} /></div>
      </Modal>
    </div>
  );
}

export function BoContent() {
  useScreen("bo-content", "Content editor");
  const can = useCan("bo.content.edit");
  const [status, setStatus] = useState("");
  const [qs, setQs] = useState("");
  const list = useGet<any>("/bo/help/articles", { status: status || undefined, q: qs || undefined });
  const screens = useGet<any>("/meta/screens");
  const [edit, setEdit] = useState<any>(null);
  const art = useGet<any>(edit?.slug && !edit.loaded ? `/bo/help/articles/${edit.slug}` : null);
  useEffect(() => { if (art.data && edit && !edit.loaded) setEdit({ ...art.data, loaded: true, isNew: false }); }, [art.data]); // eslint-disable-line react-hooks/exhaustive-deps
  const save = useMut(() => { const b = { slug: edit.slug, title: edit.title, body_md: edit.body_md, screen_ids: edit.screen_ids ?? [], version_from: edit.version_from ?? "6.17", version_to: edit.version_to || undefined, kind: edit.kind ?? "article" }; return edit.isNew ? api.post("/bo/help/articles", b) : api.put(`/bo/help/articles/${edit.slug}`, b); }, { okMessage: "Saved as a draft", onOk: () => setEdit(null) });
  const publish = useMut((v: { slug: string; publish: boolean }) => api.post(`/bo/help/articles/${v.slug}/publish?publish=${v.publish}`), { okMessage: "Updated" });
  const cov = list.data?.coverage;
  return (
    <div>
      <PageHeader screenId="bo-content" title="Content editor" subtitle="Help articles, FAQs and the glossary, tagged by the screens they explain." actions={can && <button className="btn btn-primary" onClick={() => setEdit({ isNew: true, loaded: true, slug: "", title: "", body_md: "", screen_ids: [], kind: "article", version_from: "6.17" })}>New article</button>} />
      {cov && (cov.screens_without_help.length > 0 || cov.articles_with_unknown_screens.length > 0 ? <div className="mb-3"><Alert tone="warn" title="Help coverage">{cov.screens_without_help.length > 0 && <p>{cov.screens_without_help.length} screens have no published article: {cov.screens_without_help.slice(0, 8).join(", ")}{cov.screens_without_help.length > 8 ? "…" : ""}</p>}{cov.articles_with_unknown_screens.length > 0 && <p>Articles point at screens that no longer exist: {cov.articles_with_unknown_screens.join(", ")}</p>}</Alert></div> : <div className="mb-3"><Alert tone="ok" title="Every screen has a published help article" /></div>)}
      <div className="card mb-3 grid gap-3 p-3 sm:grid-cols-3"><TextField label="Search" value={qs} onChange={(e) => setQs(e.target.value)} /><SelectField label="Status" value={status} placeholder="Any" onChange={(e) => setStatus(e.target.value)} options={["draft", "published"]} /></div>
      <DataTable columns={[{ key: "title", label: "Title", render: (a: any) => <span className="font-medium">{a.title}</span> }, { key: "kind", label: "Type" }, { key: "slug", label: "Slug", render: (a: any) => <span className="font-mono text-xs">{a.slug}</span> }, { key: "screen_ids", label: "Screens", render: (a: any) => (a.screen_ids ?? []).length }, { key: "status", label: "Status", render: (a: any) => <Badge tone={a.status === "published" ? "ok" : "neutral"}>{a.status}</Badge> }, { key: "feedback", label: "Feedback", render: (a: any) => `${a.feedback_up} up · ${a.feedback_down} down` },
        { key: "a", label: "", render: (a: any) => can && <span className="flex gap-1"><button className="btn btn-sm" onClick={(e) => { e.stopPropagation(); setEdit({ slug: a.slug }); }}>Edit</button><button className="btn btn-sm" onClick={(e) => { e.stopPropagation(); publish.mutate({ slug: a.slug, publish: a.status !== "published" }); }}>{a.status === "published" ? "Unpublish" : "Publish"}</button></span> }]} rows={list.data?.items} rowKey={(a: any) => a.slug} loading={list.isLoading} error={list.error} storageKey="bo-content" caption="Articles" emptyTitle="No articles" />
      <Modal open={!!edit} onClose={() => setEdit(null)} title={edit?.isNew ? "New article" : `Edit: ${edit?.title ?? ""}`} size="xl" footer={<><button className="btn" onClick={() => setEdit(null)}>Cancel</button><button className="btn btn-primary" disabled={!edit?.loaded || !edit?.slug || (edit?.title ?? "").length < 3 || (edit?.body_md ?? "").length < 10 || save.isPending} onClick={() => save.mutate(undefined)}>Save draft</button></>}>
        {!edit?.loaded ? <Skeleton /> : <div className="grid gap-3 lg:grid-cols-2"><div className="space-y-3"><div className="grid gap-3 sm:grid-cols-2"><TextField label="Slug" value={edit.slug} onChange={(e) => setEdit({ ...edit, slug: e.target.value })} disabled={!edit.isNew} /><SelectField label="Type" value={edit.kind} onChange={(e) => setEdit({ ...edit, kind: e.target.value })} options={["article", "faq", "glossary"]} /></div><TextField label="Title" value={edit.title} onChange={(e) => setEdit({ ...edit, title: e.target.value })} /><TextArea label="Body (Markdown)" value={edit.body_md} onChange={(e) => setEdit({ ...edit, body_md: e.target.value })} rows={10} /><MultiSelect label="Shown on these screens" value={edit.screen_ids ?? []} onChange={(v) => setEdit({ ...edit, screen_ids: v })} options={(screens.data?.items ?? []).map((s: any) => ({ value: s.screen_id, label: `${s.title} (${s.screen_id})` }))} /><div className="grid gap-3 sm:grid-cols-2"><TextField label="From version" value={edit.version_from ?? ""} onChange={(e) => setEdit({ ...edit, version_from: e.target.value })} /><TextField label="Until version (optional)" value={edit.version_to ?? ""} onChange={(e) => setEdit({ ...edit, version_to: e.target.value })} /></div></div>
          <div><h3 className="mb-1 text-sm font-semibold">Preview</h3><div className="rounded-lg border border-line p-3 text-sm"><Markdown text={edit.body_md || "_Nothing yet_"} /></div>{edit.feedback?.length > 0 && <><h3 className="mb-1 mt-4 text-sm font-semibold">Reader feedback</h3><ul className="text-sm">{edit.feedback.slice(0, 8).map((f: any, i: number) => <li key={i} className="py-0.5">{f.helpful ? "👍" : "👎"} {f.comment}</li>)}</ul></>}</div></div>}
      </Modal>
    </div>
  );
}

export function BoConfig() {
  useScreen("bo-config", "Configuration");
  const can = useCan("bo.ops.config");
  const canCfg = useCan("bo.config.edit");
  const [tab, setTab] = useState("cutoffs");
  const cut = useGet<any>(tab === "cutoffs" ? "/bo/config/cutoffs" : null);
  const fees = useGet<any>(tab === "fees" ? "/bo/config/fees" : null);
  const spreads = useGet<any>(tab === "fx" ? "/bo/config/fx-spreads" : null);
  const nets = useGet<any>(tab === "fx" ? "/bo/config/network-limits" : null);
  const brand = useGet<any>(tab === "brand" && canCfg ? "/bo/config/brand" : null);
  const kinds = useGet<any>(tab === "reference" && canCfg ? "/bo/reference" : null);
  const [kind, setKind] = useState("country");
  const ref = useGet<any>(tab === "reference" && canCfg ? `/bo/reference/${kind}` : null, { limit: 200 });
  const cal = useGet<any>(tab === "calendar" ? "/bo/config/calendars/USD-FED/holidays" : null, { year: new Date().getFullYear() });
  const [edit, setEdit] = useState<any>(null);
  const [hol, setHol] = useState({ date: "", name: "" });
  const [b, setB] = useState<any>(null);
  const saveCut = useMut(() => api.put("/bo/config/cutoffs", edit), { okMessage: "Cut-off saved", onOk: () => setEdit(null) });
  const saveFee = useMut((v: { id: string; fee: string }) => api.put(`/bo/config/fees/${v.id}`, { fee: v.fee }), { okMessage: "Fee saved" });
  const saveSpread = useMut((v: { tier: string; bps: number }) => api.put(`/bo/config/fx-spreads/${v.tier}`, { spread_bps: v.bps }), { okMessage: "Spread saved" });
  const saveNet = useMut((v: { n: string; l: string }) => api.put(`/bo/config/network-limits/${v.n}`, { limit: v.l }), { okMessage: "Limit saved" });
  const addHol = useMut(() => api.post("/bo/config/calendars/USD-FED/holidays", hol), { okMessage: "Holiday added", onOk: () => setHol({ date: "", name: "" }) });
  const delHol = useMut((d: string) => api.del(`/bo/config/calendars/USD-FED/holidays/${d}`), { okMessage: "Removed" });
  const saveBrand = useMut(() => api.put("/bo/config/brand", { name: b.name, logo_url: b.logo_url || undefined, primary_color: b.primary_color, login_message: b.login_message || undefined }), { okMessage: "Brand saved" });
  useEffect(() => { if (brand.data && !b) setB({ ...brand.data }); }, [brand.data]); // eslint-disable-line react-hooks/exhaustive-deps
  const [fv, setFv] = useState<Record<string, string>>({});
  return (
    <div>
      <PageHeader screenId="bo-config" title="Configuration" subtitle="Cut-offs, calendars, fees, FX, brand and reference data. Every change is audited." />
      <Tabs tabs={[{ key: "cutoffs", label: "Cut-offs" }, { key: "calendar", label: "Holidays" }, { key: "fees", label: "Fees" }, { key: "fx", label: "FX and network limits" }, { key: "brand", label: "Brand" }, { key: "reference", label: "Reference data" }]} value={tab} onChange={setTab} />
      {tab === "cutoffs" && <DataTable columns={[{ key: "rail", label: "Rail" }, { key: "product", label: "Product" }, { key: "label", label: "Label" }, { key: "time", label: "Cut-off" }, { key: "tz", label: "Time zone" }, { key: "calendar_code", label: "Calendar" }, { key: "a", label: "", render: (c: any) => can && <button className="btn btn-sm" onClick={() => setEdit({ rail: c.rail, product: c.product, time: c.time, tz: c.tz, calendar_code: c.calendar_code, label: c.label })}>Change</button> }]} rows={cut.data?.items} rowKey={(c: any) => c.id} loading={cut.isLoading} error={cut.error} columnPicker={false} caption="Cut-offs" />}
      {tab === "calendar" && <><Card title="Add a holiday (US Federal calendar)" className="mb-3"><div className="grid gap-3 sm:grid-cols-4"><DateField label="Date" value={hol.date} onChange={(v) => setHol({ ...hol, date: v })} /><TextField label="Name" value={hol.name} onChange={(e) => setHol({ ...hol, name: e.target.value })} /><button className="btn btn-primary mt-6" disabled={!can || !hol.date || hol.name.length < 2} onClick={() => addHol.mutate(undefined)}>Add</button></div></Card><DataTable columns={[{ key: "date", label: "Date", render: (h: any) => fmtDate(h.date) }, { key: "name", label: "Holiday" }, { key: "a", label: "", render: (h: any) => can && <button className="btn btn-sm" onClick={() => delHol.mutate(h.date)}>Remove</button> }]} rows={cal.data?.items} rowKey={(h: any) => h.date} loading={cal.isLoading} columnPicker={false} caption="Holidays" /></>}
      {tab === "fees" && <DataTable columns={[{ key: "rail", label: "Rail" }, { key: "tier", label: "Tier" }, { key: "product", label: "Product" }, { key: "description", label: "Description" }, { key: "fee", label: "Fee", align: "right", render: (f: any) => <span className="flex items-center justify-end gap-1"><input aria-label={`Fee for ${f.rail} ${f.tier} ${f.product}`} className="input !w-24 !min-h-0 !py-1 text-right" value={fv[f.id] ?? f.fee} disabled={!can} onChange={(e) => setFv({ ...fv, [f.id]: e.target.value })} />{can && fv[f.id] !== undefined && fv[f.id] !== String(f.fee) && <button className="btn btn-sm" onClick={() => saveFee.mutate({ id: f.id, fee: fv[f.id] })}>Save</button>}</span> }]} rows={fees.data?.items} rowKey={(f: any) => f.id} loading={fees.isLoading} columnPicker={false} caption="Fees" maxHeight="65vh" />}
      {tab === "fx" && <div className="grid gap-3 lg:grid-cols-2"><Card title="FX spread by client tier (basis points)"><ul className="divide-y divide-line text-sm">{spreads.data?.items.map((s: any) => <li key={s.tier} className="flex items-center justify-between py-2"><span>{s.tier}</span><span className="flex items-center gap-1"><input aria-label={`Spread for ${s.tier}`} type="number" className="input !w-24 !min-h-0 !py-1 text-right" value={fv[`s-${s.tier}`] ?? s.spread_bps} disabled={!can} onChange={(e) => setFv({ ...fv, [`s-${s.tier}`]: e.target.value })} />{can && fv[`s-${s.tier}`] !== undefined && <button className="btn btn-sm" onClick={() => saveSpread.mutate({ tier: s.tier, bps: Number(fv[`s-${s.tier}`]) })}>Save</button>}</span></li>)}</ul></Card>
        <Card title="Instant payment network limits"><ul className="divide-y divide-line text-sm">{nets.data?.items.map((n: any) => <li key={n.network} className="flex items-center justify-between py-2"><span>{n.network}</span><span className="flex items-center gap-1"><input aria-label={`Limit for ${n.network}`} className="input !w-32 !min-h-0 !py-1 text-right" value={fv[`n-${n.network}`] ?? n.limit} disabled={!can} onChange={(e) => setFv({ ...fv, [`n-${n.network}`]: e.target.value })} />{can && fv[`n-${n.network}`] !== undefined && <button className="btn btn-sm" onClick={() => saveNet.mutate({ n: n.network, l: fv[`n-${n.network}`] })}>Save</button>}</span></li>)}</ul></Card></div>}
      {tab === "brand" && (!canCfg ? <Alert tone="warn" title="No access">You need configuration access.</Alert> : !b ? <Skeleton /> : <Card title="Brand"><div className="grid gap-3 sm:grid-cols-2"><TextField label="Bank name" value={b.name} onChange={(e) => setB({ ...b, name: e.target.value })} /><TextField label="Primary colour" value={b.primary_color} onChange={(e) => setB({ ...b, primary_color: e.target.value })} help="Six-digit hex such as #54B848. Text on it must stay readable." /><TextField label="Logo address" value={b.logo_url ?? ""} onChange={(e) => setB({ ...b, logo_url: e.target.value })} /><TextField label="Sign-in message" value={b.login_message ?? ""} onChange={(e) => setB({ ...b, login_message: e.target.value })} /></div><button className="btn btn-primary mt-3" onClick={() => saveBrand.mutate(undefined)}>Save brand</button></Card>)}
      {tab === "reference" && (!canCfg ? <Alert tone="warn" title="No access">You need configuration access.</Alert> : <div className="grid gap-3 lg:grid-cols-4"><Card title="Tables" pad={false}><ul className="divide-y divide-line text-sm">{kinds.data?.kinds.map((k: any) => <li key={k.kind}><button className={`flex w-full justify-between px-4 py-2 ${kind === k.kind ? "bg-brand-50" : "hover:bg-surface-alt"}`} onClick={() => setKind(k.kind)}><span>{k.kind.replace(/_/g, " ")}</span><span className="text-ink-muted">{k.count}</span></button></li>)}</ul></Card><div className="lg:col-span-3"><DataTable columns={kind === "bank_directory" ? [{ key: "identifier", label: "Identifier" }, { key: "type", label: "Type" }, { key: "name", label: "Name" }, { key: "country", label: "Country" }] : [{ key: "code", label: "Code" }, { key: "name", label: "Name" }, { key: "group", label: "Group" }]} rows={ref.data?.items} rowKey={(r: any) => (r.identifier ?? r.code) + (r.type ?? "")} loading={ref.isLoading} columnPicker={false} caption="Reference data" maxHeight="65vh" /></div></div>)}
      <Modal open={!!edit} onClose={() => setEdit(null)} title={`Cut-off: ${edit?.rail ?? ""} ${edit?.product ?? ""}`} size="sm" footer={<><button className="btn" onClick={() => setEdit(null)}>Cancel</button><button className="btn btn-primary" onClick={() => saveCut.mutate(undefined)}>Save</button></>}>{edit && <div className="space-y-3"><TextField label="Cut-off time" type="time" value={edit.time} onChange={(e) => setEdit({ ...edit, time: e.target.value })} /><TextField label="Time zone" value={edit.tz} onChange={(e) => setEdit({ ...edit, tz: e.target.value })} /><SelectField label="Calendar" value={edit.calendar_code} onChange={(e) => setEdit({ ...edit, calendar_code: e.target.value })} options={cut.data?.calendars ?? []} /></div>}</Modal>
    </div>
  );
}

export function BoHealth() {
  useScreen("bo-health", "System health");
  const q = useGet<any>("/bo/health", undefined, { refetchInterval: 5000 });
  const jobs = useGet<any>("/bo/health/jobs", { status: "failed" });
  const d = q.data;
  return (
    <div>
      <PageHeader screenId="bo-health" title="System health" subtitle="Refreshes every five seconds." />
      {q.isLoading ? <Skeleton /> : d && <>
        <div className="mb-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4"><Kpi label="Requests served" value={d.api.requests} /><Kpi label="Average response" value={d.api.avg_latency_ms != null ? `${d.api.avg_latency_ms} ms` : "—"} /><Kpi label="Server errors" value={d.api.errors_5xx} tone={d.api.errors_5xx ? "bad" : "ok"} /><Kpi label="Live connections" value={d.websocket_connections} /></div>
        <div className="grid gap-3 lg:grid-cols-3"><Card title="Background jobs"><KV cols={2} items={[["Queued", d.jobs.queued], ["Running", d.jobs.running], ["Done", d.jobs.done], ["Failed", d.jobs.failed]] as any} /></Card><Card title="Scheduler"><ul className="text-sm">{Object.entries(d.scheduler ?? {}).map(([k, v]: any) => <li key={k} className="flex justify-between py-0.5"><span>{k.replace(/_/g, " ")}</span><span className="text-ink-muted">{typeof v === "object" ? (v.last_run ? timeAgo(v.last_run) : "not yet run") : String(v)}</span></li>)}</ul></Card><Card title="Simulator and data"><KV cols={1} items={[["Demo clock", fmtDateTime(d.simulator.clock_now)], ["Clock frozen", d.simulator.clock_frozen ? "Yes" : "No"], ["Last balance load", fmtDateTime(d.last_balance_load)], ["Last outbound file", fmtDateTime(d.last_outbound_file)], ["Users / companies", `${d.database.users} / ${d.database.companies}`]] as any} /></Card></div></>}
      <h2 className="mb-2 mt-6">Failed jobs</h2>
      <DataTable columns={[{ key: "kind", label: "Job" }, { key: "created_at", label: "When", render: (j: any) => fmtDateTime(j.created_at) }, { key: "error", label: "Error" }, { key: "attempts", label: "Attempts", align: "right" }]} rows={jobs.data?.items} rowKey={(j: any) => j.id} loading={jobs.isLoading} columnPicker={false} caption="Failed jobs" emptyTitle="No failed jobs" />
    </div>
  );
}

export function BoAudit() {
  useScreen("bo-health", "Global audit");
  const [f, setF] = useState({ action: "", object_type: "", actor_type: "", date_from: "" });
  const [rows, setRows] = useState<any[] | null>(null);
  const [more, setMore] = useState<number | null>(null);
  const verify = useMut(() => api.get("/bo/audit/verify"), { onOk: (r) => toast(r.ok ? "ok" : "err", r.ok ? `Verified ${r.checked ?? ""} events: no gaps or edits.` : `Chain broken at ${r.broken_at ?? "?"}.`), invalidate: [] });
  const search = useMut((before?: number) => api.post("/bo/audit/search", { action: f.action || undefined, object_type: f.object_type || undefined, actor_type: f.actor_type || undefined, date_from: f.date_from || undefined, limit: 100, before_seq: before }), { invalidate: [], onOk: (r, ) => { setRows((prev) => (search.variables ? [...(prev ?? []), ...r.items] : r.items)); setMore(r.next_before_seq ?? (r.more ? r.items[r.items.length - 1]?.seq : null)); } });
  useEffect(() => { search.mutate(undefined); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div>
      <PageHeader screenId="bo-health" title="Global audit" subtitle="Every event across every client, newest first." actions={<button className="btn" onClick={() => verify.mutate(undefined)}>Verify integrity</button>} />
      <div className="card mb-3 grid gap-3 p-3 sm:grid-cols-5"><TextField label="Action (use * as a wildcard)" value={f.action} onChange={(e) => setF({ ...f, action: e.target.value })} placeholder="bo.*" /><TextField label="Object type" value={f.object_type} onChange={(e) => setF({ ...f, object_type: e.target.value })} /><SelectField label="Actor" value={f.actor_type} placeholder="Anyone" onChange={(e) => setF({ ...f, actor_type: e.target.value })} options={["user", "bank", "system", "api"]} /><DateField label="Since" value={f.date_from} onChange={(v) => setF({ ...f, date_from: v })} /><button className="btn btn-primary mt-6" onClick={() => search.mutate(undefined)}>Search</button></div>
      <DataTable columns={[{ key: "seq", label: "#", align: "right" }, { key: "at", label: "When", render: (e: any) => fmtDateTime(e.at) }, { key: "company", label: "Client", render: (e: any) => e.company ?? "—" }, { key: "actor_type", label: "By" }, { key: "action", label: "Action", render: (e: any) => <span className="font-mono text-xs">{e.action}</span> }, { key: "object_type", label: "On" }, { key: "outcome", label: "Outcome", render: (e: any) => <Badge tone={e.outcome === "success" ? "ok" : "bad"}>{e.outcome}</Badge> }]}
        rows={rows ?? []} rowKey={(e: any) => String(e.seq)} loading={rows === null} cursorMode hasMore={!!more} onMore={() => search.mutate(more ?? undefined)} columnPicker={false} caption="Audit events" emptyTitle="No events match" maxHeight="65vh" />
    </div>
  );
}

export function BoDev() {
  useScreen("bo-dev", "Simulator control panel");
  const can = useCan("bo.dev.simulator");
  const q = useGet<any>("/dev/simulator", undefined, { refetchInterval: 5000 });
  const [params, setParams] = useState("{}");
  const [res, setRes] = useState<any>(null);
  const [hours, setHours] = useState("1");
  const run = useMut((scenario: string) => api.post("/dev/simulator/run", { scenario, params: JSON.parse(params || "{}") }), { quiet: true, onOk: setRes, invalidate: [] });
  const go = (s: string) => { try { JSON.parse(params || "{}"); } catch { toast("err", "Parameters must be valid JSON."); return; } run.mutate(s, { onError: (e: any) => toast("err", e.message) }); };
  const clock = useMut((v: { action: string; hours?: number }) => api.post("/dev/simulator/clock", v), { onOk: (r) => toast("ok", `Demo clock is now ${fmtDateTime(r.now)}`) });
  const d = q.data;
  return (
    <div>
      <PageHeader screenId="bo-dev" title="Simulator control panel" subtitle="Move the demo clock and trigger scenarios on demand. Demo environments only." />
      {!can && <Alert tone="warn" title="Read only">You do not have simulator access.</Alert>}
      {q.isLoading ? <Skeleton /> : d && <>
        <div className="mb-3 grid gap-3 lg:grid-cols-3"><Card title="Demo clock"><KV cols={1} items={[["Now", fmtDateTime(d.clock.now)], ["Bank time", d.clock.bank_time], ["Business date", d.clock.business_date]] as any} />{can && <div className="mt-3 flex flex-wrap items-end gap-2"><TextField label="Hours" type="number" className="w-24" value={hours} onChange={(e) => setHours(e.target.value)} /><button className="btn" onClick={() => clock.mutate({ action: "advance_hours", hours: Number(hours) })}>Advance</button><button className="btn" onClick={() => clock.mutate({ action: "reset" })}>Reset</button></div>}</Card>
          <Card title="FX rates (mid)"><ul className="grid grid-cols-2 gap-x-4 text-sm">{Object.entries(d.fx).map(([k, v]: any) => <li key={k} className="flex justify-between"><span>{k}</span><span className="tabular-nums">{v}</span></li>)}</ul></Card>
          <Card title="Scenario parameters"><TextArea label="JSON (optional)" value={params} onChange={(e) => setParams(e.target.value)} rows={4} help='For example {"company": "northwind"} where a scenario supports it.' /></Card></div>
        <div className="grid gap-3 lg:grid-cols-2">{d.groups.map((g: any) => <Card key={g.name} title={g.name}><ul className="flex flex-wrap gap-2">{g.scenarios.map((s: any) => <li key={s.key}><button className="btn btn-sm" disabled={!can || run.isPending} onClick={() => go(s.key)}>{s.label}</button></li>)}</ul></Card>)}</div>
        {res && <Card title={`Result: ${res.scenario}`} className="mt-3"><pre className="max-h-72 overflow-auto text-xs">{JSON.stringify(res.result ?? res, null, 1)}</pre></Card>}</>}
    </div>
  );
}

export const _s = { useMemo, AmountField, MultiSelect, StatusBadge };
