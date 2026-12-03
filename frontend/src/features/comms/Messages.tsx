import { Paperclip } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, BASE } from "@/api/client";
import { useCatalogues, useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { AmountField, SelectField, TextArea, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, EmptyState, ErrorState, PageHeader, Skeleton, StatusBadge, Tabs } from "@/components/ui/Layout";
import { Markdown } from "@/components/ui/Misc";
import { AccountPicker } from "@/components/ui/Pickers";
import { fmtDate, fmtDateTime, timeAgo } from "@/lib/dates";
import { toast, useCan } from "@/lib/store";

interface Att { key: string; name: string; size: number }

function Attachments({ value, onChange }: { value: Att[]; onChange: (a: Att[]) => void }) {
  const ref = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const pick = async (f: File) => { setBusy(true); try { const form = new FormData(); form.append("file", f); const r = await api.upload("/attachments", form); onChange([...value, r]); } catch (e: any) { toast("err", e.message); } finally { setBusy(false); } };
  return (
    <div>
      <input ref={ref} type="file" className="sr-only" aria-label="Attach a file" accept=".pdf,.png,.jpg,.jpeg,.csv" onChange={(e) => e.target.files?.[0] && pick(e.target.files[0])} />
      <button type="button" className="btn btn-sm" disabled={busy} onClick={() => ref.current?.click()}><Paperclip size={14} aria-hidden /> {busy ? "Uploading…" : "Attach a file"}</button>
      <ul className="mt-1 flex flex-wrap gap-1">{value.map((a) => <li key={a.key} className="chip bg-surface-sunken">{a.name}<button className="ml-1" aria-label={`Remove ${a.name}`} onClick={() => onChange(value.filter((x) => x.key !== a.key))}>×</button></li>)}</ul>
      <p className="help-text">PDF, PNG, JPG or CSV, up to 10 MB. Files are kept for 30 days.</p>
    </div>
  );
}

function AttachLinks({ items }: { items: any[] }) {
  if (!items?.length) return null;
  return <ul className="mt-2 flex flex-wrap gap-2 text-xs">{items.map((a) => <li key={a.key}><button className="underline" onClick={() => api.download("/attachments/download", a.name, { key: a.key, name: a.name, expires_at: a.expires_at }).catch((e) => toast("err", e.message))}>{a.name}</button></li>)}</ul>;
}

export function MessageCentre() {
  useScreen("messages", "Message centre");
  const nav = useNavigate();
  const cat = useCatalogues().data;
  const [sp, setSp] = useSearchParams();
  const folder = sp.get("folder") ?? "inbox";
  const [topic, setTopic] = useState("");
  const [qs, setQs] = useState("");
  const counts = useGet<any>("/messages/counts");
  const list = useGet<any>("/messages", { folder, topic: topic || undefined, q: qs || undefined });
  const canWrite = useCan("messages.create");
  return (
    <div>
      <PageHeader screenId="messages" title="Message centre" subtitle="Secure conversations with the bank." actions={<>{canWrite && <Link className="btn btn-primary no-underline" to="/messages/new">New message</Link>}{canWrite && <Link className="btn no-underline" to="/messages/call">Request a call</Link>}<Link className="btn no-underline" to="/messages/requests">Service requests</Link></>} />
      <Tabs tabs={[{ key: "inbox", label: "Inbox" }, { key: "sent", label: "Sent" }, { key: "drafts", label: "Drafts" }, { key: "archived", label: "Archived" }]} value={folder} onChange={(k) => setSp({ folder: k })} counts={{ inbox: counts.data?.unread || undefined, drafts: counts.data?.drafts || undefined }} />
      <div className="card mb-3 grid gap-3 p-3 sm:grid-cols-3"><TextField label="Search" value={qs} onChange={(e) => setQs(e.target.value)} /><SelectField label="Topic" value={topic} placeholder="All topics" onChange={(e) => setTopic(e.target.value)} options={(cat?.misc.message_topics ?? []).map((t: string) => ({ value: t, label: t.replace(/_/g, " ") }))} /></div>
      <DataTable columns={[{ key: "subject", label: "Subject", render: (t: any) => <span className={t.unread ? "font-bold" : ""}>{t.subject}</span> }, { key: "topic", label: "Topic", render: (t: any) => t.topic.replace(/_/g, " ") }, { key: "status", label: "Status", render: (t: any) => <StatusBadge status={t.status === "resolved" ? "done" : t.status === "new" ? "queued" : "running"} /> }, { key: "last_message_at", label: "Last message", render: (t: any) => timeAgo(t.last_message_at) }, { key: "u", label: "", render: (t: any) => (t.unread ? <Badge tone="info">New</Badge> : null) }]}
        rows={list.data?.items} rowKey={(t: any) => t.id} loading={list.isLoading} error={list.error} total={list.data?.total} onRowClick={(t: any) => nav(folder === "drafts" ? `/messages/new?draft=${t.id}` : `/messages/${t.id}`)} columnPicker={false} caption="Messages" emptyTitle="No messages here" />
    </div>
  );
}

export function MessageNew() {
  useScreen("message-new", "New message");
  const nav = useNavigate();
  const cat = useCatalogues().data;
  const [sp] = useSearchParams();
  const draftId = sp.get("draft");
  const [topic, setTopic] = useState(sp.get("topic") ?? "");
  const [subject, setSubject] = useState(sp.get("subject") ?? "");
  const [body, setBody] = useState("");
  const [atts, setAtts] = useState<Att[]>([]);
  const related = sp.get("related_type") ? { type: sp.get("related_type"), id: sp.get("related_id") } : null;
  const existing = useGet<any>(draftId ? `/messages/${draftId}` : null);
  useEffect(() => { const d = existing.data; if (d) { setTopic(d.topic); setSubject(d.subject); setBody(d.messages?.[0]?.body ?? ""); setAtts(d.messages?.[0]?.attachments ?? []); } }, [existing.data]);
  const send = useMut((draft: boolean) => (draftId ? api.put(`/messages/${draftId}/draft`, { topic, subject, body, attachments: atts, related, draft }) : api.post("/messages", { topic, subject, body, attachments: atts, related, draft })), { okMessage: undefined, onOk: (t) => { toast("ok", t.folder === "draft" ? "Draft saved" : "Message sent"); nav(t.folder === "draft" ? "/messages?folder=drafts" : `/messages/${t.id}`); } });
  return (
    <div>
      <PageHeader screenId="message-new" title="New message" subtitle="A specialist replies here. For anything urgent call your relationship manager." back={{ to: "/messages", label: "Messages" }} />
      <Card><div className="space-y-3">
        <div className="grid gap-3 sm:grid-cols-2"><SelectField label="Topic" value={topic} placeholder="Choose a topic" onChange={(e) => setTopic(e.target.value)} options={(cat?.misc.message_topics ?? []).map((t: string) => ({ value: t, label: t.replace(/_/g, " ") }))} required /><TextField label="Subject" value={subject} onChange={(e) => setSubject(e.target.value)} required maxLength={200} /></div>
        {topic === "fraud" && <Alert tone="warn" title="Think someone is stealing from you?">Messages marked fraud go to the front of the queue. If money is leaving now, also call the fraud line.</Alert>}
        {related && <p className="text-sm text-ink-muted">About: {related.type} {related.id}</p>}
        <TextArea label="Message" value={body} onChange={(e) => setBody(e.target.value)} rows={8} required />
        <Attachments value={atts} onChange={setAtts} />
        <div className="flex gap-2"><button className="btn btn-primary" disabled={!topic || subject.length < 2 || !body.trim() || send.isPending} onClick={() => send.mutate(false)}>Send</button><button className="btn" disabled={!topic || subject.length < 2 || !body.trim() || send.isPending} onClick={() => send.mutate(true)}>Save as draft</button></div>
      </div></Card>
    </div>
  );
}

export function MessageThread() {
  const { id = "" } = useParams();
  useScreen("message-thread", "Conversation");
  const q = useGet<any>(`/messages/${id}`);
  const [body, setBody] = useState("");
  const [atts, setAtts] = useState<Att[]>([]);
  const [rating, setRating] = useState(0);
  const [comment, setComment] = useState("");
  const reply = useMut(() => api.post(`/messages/${id}/reply`, { body, attachments: atts }), { okMessage: "Sent", onOk: () => { setBody(""); setAtts([]); } });
  const arch = useMut((undo: boolean) => api.post(`/messages/${id}/archive?undo=${undo}`), { okMessage: "Updated" });
  const rate = useMut(() => api.post(`/messages/${id}/rating`, { rating, comment: comment || undefined }), { okMessage: "Thank you for your feedback" });
  if (q.isLoading) return <Skeleton />;
  if (q.error) return <ErrorState error={q.error} />;
  const t = q.data;
  return (
    <div>
      <PageHeader screenId="message-thread" title={t.subject} subtitle={`${t.topic.replace(/_/g, " ")} · ${t.crm_case_id ?? ""}`} back={{ to: "/messages", label: "Messages" }} actions={<><StatusBadge status={t.status === "resolved" ? "done" : "running"} /><button className="btn btn-sm" onClick={() => arch.mutate(t.archived)}>{t.archived ? "Move to inbox" : "Archive"}</button></>} />
      <ul className="space-y-3" aria-label="Conversation">{t.messages.map((m: any) => <li key={m.id} className={`max-w-3xl rounded-xl p-3 text-sm ${m.author_type === "client" ? "ml-auto bg-brand-50" : "bg-surface-alt"}`}><p className="whitespace-pre-wrap">{m.body}</p><AttachLinks items={m.attachments} /><p className="mt-1 text-xs text-ink-muted">{m.author} · {fmtDateTime(m.at)}</p></li>)}</ul>
      {t.calls?.map((c: any) => <p key={c.id} className="mt-3 text-sm text-ink-soft">Call requested for {c.phone}, {c.preferred_window} ({c.time_zone}).</p>)}
      {t.status === "closed" ? <div className="mt-4"><Alert tone="info">This conversation is closed.</Alert></div> : (
        <Card title="Reply" className="mt-4"><div className="space-y-3"><TextArea label="Your reply" value={body} onChange={(e) => setBody(e.target.value)} rows={4} /><Attachments value={atts} onChange={setAtts} /><button className="btn btn-primary" disabled={!body.trim() || reply.isPending} onClick={() => reply.mutate(undefined)}>Send reply</button></div></Card>)}
      {["resolved", "closed"].includes(t.status) && !t.rating && <Card title="How did we do?" className="mt-4"><div role="radiogroup" aria-label="Rating" className="mb-2 flex gap-1">{[1, 2, 3, 4, 5].map((n) => <button key={n} role="radio" aria-checked={rating === n} className={`btn btn-sm ${rating >= n ? "btn-primary" : ""}`} onClick={() => setRating(n)}>{n} ★</button>)}</div><TextField label="Comment (optional)" value={comment} onChange={(e) => setComment(e.target.value)} /><button className="btn btn-primary mt-2" disabled={!rating} onClick={() => rate.mutate(undefined)}>Send rating</button></Card>}
      {t.rating && <p className="mt-3 text-sm text-ink-muted">You rated this {t.rating} of 5.</p>}
    </div>
  );
}

export function CallRequest() {
  useScreen("call-request", "Request a call");
  const nav = useNavigate();
  const cat = useCatalogues().data;
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const [f, setF] = useState({ phone: "", preferred_window: "", time_zone: tz, topic: "other", note: "" });
  const send = useMut(() => api.post("/call-requests", { ...f, note: f.note || undefined }), { okMessage: "Call requested. A specialist will ring you.", onOk: (r) => nav(`/messages/${r.thread_id}`) });
  return (
    <div>
      <PageHeader screenId="call-request" title="Request a call" subtitle="Tell us when to ring and what it is about." back={{ to: "/messages", label: "Messages" }} />
      <Card><div className="grid max-w-2xl gap-3 sm:grid-cols-2"><TextField label="Phone number with country code" value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} placeholder="+1 555 010 0000" required /><TextField label="Best time" value={f.preferred_window} onChange={(e) => setF({ ...f, preferred_window: e.target.value })} placeholder="Weekdays 2 to 4 pm" required /><TextField label="Time zone" value={f.time_zone} onChange={(e) => setF({ ...f, time_zone: e.target.value })} required /><SelectField label="Topic" value={f.topic} onChange={(e) => setF({ ...f, topic: e.target.value })} options={(cat?.misc.message_topics ?? []).map((t: string) => ({ value: t, label: t.replace(/_/g, " ") }))} /><div className="sm:col-span-2"><TextArea label="Anything we should know?" value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></div></div><button className="btn btn-primary mt-3" disabled={f.phone.length < 8 || f.preferred_window.length < 3 || send.isPending} onClick={() => send.mutate(undefined)}>Request the call</button></Card>
    </div>
  );
}

export function ServiceRequests() {
  useScreen("service-requests", "Service requests");
  const can = useCan("service_requests.create");
  const cat = useGet<any>("/service-requests/catalog");
  const list = useGet<any>("/service-requests");
  const [type, setType] = useState("");
  const [form, setForm] = useState<Record<string, any>>({});
  const [atts, setAtts] = useState<Att[]>([]);
  const [open, setOpen] = useState<any>(null);
  const [errs, setErrs] = useState<Record<string, string>>({});
  const t = cat.data?.types.find((x: any) => x.type === type);
  const create = useMut(() => api.post("/service-requests", { request_type: type, form, attachments: atts }), { quiet: true, okMessage: "Request sent", onOk: (r) => { setType(""); setForm({}); setAtts([]); setOpen(r); setErrs({}); } });
  const submit = () => create.mutate(undefined, { onError: (e: any) => { setErrs(e.fields ?? {}); toast("err", e.message); } });
  return (
    <div>
      <PageHeader screenId="service-requests" title="Service requests" subtitle="Order checks, add a service, change signers and more. Each request has a target response time." />
      <div className="grid gap-3 lg:grid-cols-3">
        <Card title="New request" className="lg:col-span-1">{!can ? <p className="text-sm text-ink-muted">You cannot create requests.</p> : <div className="space-y-3">
          <SelectField label="What do you need?" value={type} placeholder="Choose" onChange={(e) => { setType(e.target.value); setForm({}); setErrs({}); }} options={(cat.data?.types ?? []).map((x: any) => ({ value: x.type, label: x.label }))} />
          {t && <>{t.sla_hours && <p className="text-xs text-ink-muted">Target response: {t.sla_hours} hours</p>}
            {t.fields.map((f: any) => f.type === "select" ? <SelectField key={f.key} label={f.label} value={form[f.key] ?? ""} placeholder="Choose" onChange={(e) => setForm({ ...form, [f.key]: e.target.value })} options={f.options} required={f.required} error={errs[f.key]} /> : f.type === "textarea" ? <TextArea key={f.key} label={f.label} value={form[f.key] ?? ""} onChange={(e) => setForm({ ...form, [f.key]: e.target.value })} required={f.required} error={errs[f.key]} /> : f.type === "account" ? <AccountPicker key={f.key} label={f.label} value={form[f.key] ?? ""} onChange={(id) => setForm({ ...form, [f.key]: id })} required={f.required} error={errs[f.key]} /> : <TextField key={f.key} label={f.label} type={f.type === "number" ? "number" : "text"} min={f.min} max={f.max} value={form[f.key] ?? ""} onChange={(e) => setForm({ ...form, [f.key]: e.target.value })} required={f.required} error={errs[f.key]} />)}
            <Attachments value={atts} onChange={setAtts} /><button className="btn btn-primary w-full" disabled={create.isPending} onClick={submit}>Send request</button></>}</div>}</Card>
        <div className="lg:col-span-2"><DataTable columns={[{ key: "reference", label: "Reference" }, { key: "type_label", label: "Request" }, { key: "status", label: "Status", render: (r: any) => <span className="flex items-center gap-1"><StatusBadge status={r.status === "resolved" || r.status === "closed" ? "done" : r.status === "new" ? "queued" : "running"} />{r.overdue && <Badge tone="bad">Overdue</Badge>}</span> }, { key: "created_at", label: "Opened", render: (r: any) => fmtDate(r.created_at) }]}
          rows={list.data?.items} rowKey={(r: any) => r.id} loading={list.isLoading} error={list.error} onRowClick={(r: any) => setOpen(r)} columnPicker={false} caption="Service requests" emptyTitle="No requests yet" /></div>
      </div>
      {open && <Modal2 r={open} onClose={() => setOpen(null)} />}
    </div>
  );
}
import { Modal } from "@/components/ui/Overlay";
function Modal2({ r, onClose }: { r: any; onClose: () => void }) {
  return (
    <Modal open onClose={onClose} title={`${r.type_label} · ${r.reference}`} size="sm">
      <ol className="space-y-2" aria-label="Progress">{r.tracker.map((s: any) => <li key={s.step} className="flex items-center gap-2 text-sm"><span className={`h-3 w-3 rounded-full ${s.done ? "bg-brand-500" : "bg-surface-sunken ring-1 ring-line"}`} aria-hidden /><span className={s.done ? "font-medium" : "text-ink-muted"}>{s.step.replace(/_/g, " ")}</span>{s.done && <span className="sr-only">done</span>}</li>)}</ol>
      {r.sla_due_at && <p className="mt-3 text-xs text-ink-muted">Target date {fmtDateTime(r.sla_due_at)}</p>}
      {r.crm_case_id && <p className="mt-1 text-xs text-ink-muted">Case {r.crm_case_id}</p>}
    </Modal>
  );
}

export function Bulletins() {
  useScreen("bulletins", "Bulletins");
  const q = useGet<any>("/bulletins");
  const read = useMut((id: string) => api.post(`/bulletins/${id}/read`), { invalidate: [["/bulletins"]], quiet: true });
  return (
    <div>
      <PageHeader screenId="bulletins" title="Bulletins" subtitle="Announcements from the bank." />
      {q.isLoading ? <Skeleton /> : q.data.items.length === 0 ? <EmptyState title="No bulletins right now" /> : <ul className="space-y-3">{q.data.items.map((b: any) => (
        <li key={b.id}><Card title={<span className="flex items-center gap-2">{b.title}{b.priority === "important" && <Badge tone="warn">Important</Badge>}{!b.read && <Badge tone="info">New</Badge>}</span>} actions={!b.read && <button className="btn btn-sm" onClick={() => read.mutate(b.id)}>Mark as read</button>}><div className="prose-sm text-sm"><Markdown text={b.body_md} /></div><p className="mt-2 text-xs text-ink-muted">From {fmtDate(b.start_at)}{b.end_at ? ` to ${fmtDate(b.end_at)}` : ""}</p></Card></li>))}</ul>}
      <div className="sr-only"><AmountField label="x" value="" onChange={() => undefined} /><span>{BASE}</span></div>
    </div>
  );
}
