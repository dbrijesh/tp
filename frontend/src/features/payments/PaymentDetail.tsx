import { CheckCircle2, Circle, Clock } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DateField, TextArea, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, ErrorState, KV, PageHeader, Skeleton, StatusBadge, Tabs } from "@/components/ui/Layout";
import { Money } from "@/components/ui/Money";
import { Confirm, Modal } from "@/components/ui/Overlay";
import { fmtMoney } from "@/lib/money";
import { fmtDate, fmtDateTime } from "@/lib/dates";
import { toast } from "@/lib/store";

type Act = "approve" | "reject" | "cancel" | "recall" | "reverse" | "delete" | "release" | "redate" | "copy" | "submit";
const ASK_REASON: Act[] = ["reject", "cancel", "recall", "reverse"];

export default function PaymentDetail() {
  const { id = "" } = useParams();
  const nav = useNavigate();
  useScreen("payment-detail", "Payment");
  const q = useGet<any>(`/payments/${id}`);
  const [tab, setTab] = useState("details");
  const [ask, setAsk] = useState<Act | null>(null);
  const [reason, setReason] = useState("");
  const [newDate, setNewDate] = useState("");
  const [repair, setRepair] = useState(false);
  const gpi = useGet<any>(tab === "gpi" ? `/payments/${id}/gpi` : null);
  const noc = useGet<any>(q.data?.rail === "ach_credit" ? `/payments/${id}/noc` : null, undefined, { retry: false });
  const run = useMut(async (a: Act) => {
    switch (a) {
      case "delete": await api.del(`/payments/${id}`); nav("/payments"); return null;
      case "copy": { const p = await api.post(`/payments/${id}/copy`); nav(`/payments/new?edit=${p.id}`); return p; }
      case "redate": return api.post(`/payments/${id}/redate`, { value_date: newDate });
      case "release": case "submit": return api.post(`/payments/${id}/${a}`, {});
      default: return api.post(`/payments/${id}/${a}`, { reason: reason || undefined });
    }
  }, { okMessage: undefined, onOk: () => { setAsk(null); setReason(""); toast("ok", "Done"); } });
  if (q.isLoading) return <Skeleton rows={8} />;
  if (q.error) return <ErrorState error={q.error} retry={() => q.refetch()} />;
  const p = q.data;
  const acts: string[] = p.actions ?? [];
  const btn = (a: Act, label: string, cls = "btn") => acts.includes(a) && <button className={cls} onClick={() => (ASK_REASON.includes(a) || a === "delete" || a === "redate" ? setAsk(a) : run.mutate(a))} disabled={run.isPending}>{label}</button>;
  const needsReason = ask === "reverse";
  return (
    <div>
      <PageHeader screenId="payment-detail" title={p.reference} subtitle={`${p.type_label} · ${p.subtype_label ?? ""}`} back={{ to: "/payments", label: "Payment centre" }}
        actions={<>
          {btn("approve", "Approve", "btn btn-primary")}{btn("reject", "Reject")}{btn("submit", "Submit for approval", "btn btn-primary")}{acts.includes("edit") && <Link className="btn no-underline" to={`/payments/new?edit=${p.id}`}>Edit</Link>}
          {acts.includes("repair") && <button className="btn" onClick={() => setRepair(true)}>Repair</button>}{btn("release", "Release", "btn btn-primary")}{btn("redate", "Re-date")}{btn("copy", "Copy")}{btn("recall", "Recall")}{btn("reverse", "Reverse")}{btn("cancel", "Cancel payment")}{btn("delete", "Delete draft")}
          {acts.includes("advice") && <button className="btn" onClick={() => api.blobUrl(`/payments/${id}/advice`).then((u) => window.open(u, "_blank")).catch((e) => toast("err", e.message))}>Advice (PDF)</button>}
        </>} />
      <div className="mb-4 flex flex-wrap items-center gap-3"><StatusBadge status={p.status} />{p.hold?.type && <Badge tone="warn">Hold: {p.hold.type.replace(/_/g, " ")}</Badge>}<span className="text-2xl font-semibold tabular-nums"><Money value={p.amount} ccy={p.currency} /></span>{p.fx_rate && <span className="text-sm text-ink-muted">debit {fmtMoney(p.debit_amount, p.debit_currency)} at {Number(p.fx_rate).toFixed(4)}</span>}</div>
      {p.status_reason && <div className="mb-3"><Alert tone={["REJECTED_BY_BANK", "FORMAT_REJECTED", "RETURNED"].includes(p.status) ? "bad" : "info"} title="Why this status">{p.status_reason}</Alert></div>}
      {p.format_errors?.length > 0 && <div className="mb-3"><Alert tone="bad" title="The bank could not process the file format">{p.format_errors.map((e: any, i: number) => <p key={i}>{e.field ? `${e.field}: ` : ""}{e.message ?? String(e)}</p>)}</Alert></div>}
      {p.payee?.in_cool_off && <div className="mb-3"><Alert tone="warn" title="Payee in cool-off">Bank details for {p.payee.name} changed recently. Cool-off ends {fmtDateTime(p.payee.cool_off_until)}.</Alert></div>}
      {p.risk?.summary && <div className="mb-3"><Alert tone={p.risk.band === "low" ? "info" : "warn"} title={`Risk: ${p.risk.band}`}>{p.risk.summary}</Alert></div>}
      <Tabs tabs={[{ key: "details", label: "Details" }, { key: "timeline", label: "Timeline" }, { key: "approval", label: "Approval" }, ...(p.rail === "wire_intl" ? [{ key: "gpi", label: "Track (gpi)" }] : [])]} value={tab} onChange={setTab} />
      {tab === "details" && (
        <div className="grid gap-3 lg:grid-cols-2">
          <Card title="Payment"><KV items={[["Reference", p.reference], ["Rail", p.rail.replace(/_/g, " ")], ["Value date", fmtDate(p.value_date)], ["Effective date", fmtDate(p.effective_date)], ["Debit account", p.debit_account ? <Link key="d" to={`/accounts/${p.debit_account.id}`}>{p.debit_account.label} ••••{p.debit_account.last4}</Link> : "—"], ...(p.credit_account ? [["Credit account", <Link key="c" to={`/accounts/${p.credit_account.id}`}>{p.credit_account.label}</Link>] as [string, any]] : []),
            ["Fee", p.fee_amount ? fmtMoney(p.fee_amount, p.fee_currency ?? "USD") : "None"], ["Customer reference", p.customer_reference], ["Remittance", p.remittance_text], ["Created by", p.created_by_name], ["Purpose code", p.purpose_code], ["Charges", p.charges]] as any} /></Card>
          <Card title="Beneficiary"><KV items={[["Name", p.payee_name], ["Type", p.beneficiary?.type], ["Country", p.beneficiary?.bank_country ?? p.country], ["Bank", p.beneficiary?.bank_name], ["Account", p.beneficiary?.number_masked], ["Routing", p.beneficiary?.routing_number], ["BIC", p.beneficiary?.bic], ["IBAN", p.beneficiary?.iban], ...(p.payee ? [["Verification", p.payee.verification ?? "not checked"] as [string, any]] : [])] as any} />{p.payee && <p className="mt-2 text-sm"><Link to={`/payees/${p.payee.id}`}>Open payee</Link></p>}</Card>
          <Card title="Network references"><KV items={[["UETR", p.uetr], ["IMAD", p.imad], ["OMAD", p.omad], ["ACH trace", p.trace_number], ["SEC code", p.sec_code], ["ISO message ID", p.iso_message_id]] as any} />{p.message_available && <button className="btn btn-sm mt-3" onClick={() => api.download(`/payments/${id}/message`, `${p.reference}.txt`).catch((e) => toast("err", e.message))}>Download the {p.message_kind ?? "outbound"} message</button>}</Card>
          {p.addenda?.length > 0 && <Card title="Addenda">{p.addenda.map((a: any, i: number) => <div key={i}><p className="text-sm font-semibold">{a.type}</p><KV items={Object.entries(a.fields).filter(([, v]) => typeof v !== "object").map(([k, v]) => [k.replace(/_/g, " "), String(v)]) as any} cols={2} /></div>)}</Card>}
          {noc.data && <Card title="Notification of change"><p className="text-sm">{noc.data.code}: {noc.data.description}</p>{!noc.data.applied && noc.data.payee_id && <button className="btn btn-sm mt-2" onClick={() => api.post(`/payments/${id}/noc/apply`).then(() => { toast("ok", "Payee change sent for approval"); noc.refetch(); }).catch((e) => toast("err", e.message))}>Update the payee</button>}</Card>}
        </div>
      )}
      {tab === "timeline" && (
        <Card title="What happened"><ol className="relative ml-2 border-l border-line">{p.events.map((e: any, i: number) => (
          <li key={i} className="mb-4 ml-4"><span className="absolute -left-[7px] mt-1 h-3 w-3 rounded-full bg-brand-500 ring-2 ring-surface" aria-hidden />
            <p className="text-sm font-medium"><StatusBadge status={e.to} /> <span className="ml-2 font-normal text-ink-muted">{fmtDateTime(e.at)} · {e.actor}</span></p>{e.reason && <p className="mt-0.5 text-sm text-ink-soft">{e.reason}</p>}</li>))}</ol></Card>
      )}
      {tab === "approval" && (p.approval ? (
        <Card title={`Approval ${p.approval.status}`}>
          {p.approval_rule && <p className="mb-3 text-sm text-ink-muted">Rule: {p.approval_rule}{p.separate_release ? " · a separate person releases it after approval" : ""}</p>}
          <ol className="space-y-2">{p.approval.levels.map((l: any, i: number) => <li key={i} className="flex items-start gap-3 text-sm">{l.done ? <CheckCircle2 size={18} className="text-ok" aria-label="done" /> : i === p.approval.current_level ? <Clock size={18} className="text-warn" aria-label="waiting" /> : <Circle size={18} className="text-ink-muted" aria-label="not started" />}
            <span><strong>{l.name}</strong> · {l.k} needed<span className="block text-xs text-ink-muted">{l.done ? `Approved by ${l.approved_by.join(", ")}` : `Eligible: ${l.eligible.slice(0, 5).join(", ")}${l.eligible.length > 5 ? "…" : ""}`}</span></span></li>)}</ol>
          {p.approval.actions.length > 0 && <ul className="mt-4 divide-y divide-line border-t border-line text-sm">{p.approval.actions.map((a: any, i: number) => <li key={i} className="py-2"><strong>{a.user}</strong> {a.action}d · {fmtDateTime(a.at)}{a.reason && <span className="block text-ink-soft">“{a.reason}”</span>}</li>)}</ul>}
        </Card>) : <Alert tone="info">This payment has not been sent for approval yet.</Alert>)}
      {tab === "gpi" && <Card title="SWIFT gpi tracker">{gpi.isLoading ? <Skeleton rows={3} /> : gpi.data && <>
        <p className="mb-3 text-sm">UETR <span className="font-mono">{gpi.data.uetr}</span> · <StatusBadge status={gpi.data.status === "ACCC" ? "COMPLETED" : "SCHEDULED"} /> {gpi.data.net_credited && <span className="ml-2">Beneficiary received {fmtMoney(gpi.data.net_credited, gpi.data.currency)} after {fmtMoney(gpi.data.fees_deducted, gpi.data.currency)} in fees.</span>}</p>
        <ol className="space-y-2 text-sm">{gpi.data.events.map((e: any, i: number) => <li key={i} className="rounded-lg bg-surface-alt p-2"><strong>{e.bank}</strong> <span className="text-ink-muted">({e.bic}) · {e.status} · {fmtDateTime(e.at)}</span>{e.note && <p>{e.note}</p>}</li>)}{gpi.data.events.length === 0 && <li className="text-ink-muted">No bank has reported yet.</li>}</ol></>}</Card>}
      <Modal open={!!ask} onClose={() => setAsk(null)} title={ask === "delete" ? "Delete this draft?" : ask === "redate" ? "Choose a new value date" : `${ask ? ask[0].toUpperCase() + ask.slice(1) : ""} payment`} size="sm"
        footer={<><button className="btn" onClick={() => setAsk(null)}>Back</button><button className={`btn ${ask === "reject" || ask === "cancel" || ask === "delete" ? "btn-danger" : "btn-primary"}`} disabled={run.isPending || (needsReason && reason.trim().length < 3) || (ask === "redate" && !newDate)} onClick={() => ask && run.mutate(ask)}>Confirm</button></>}>
        {ask === "redate" ? <DateField label="New value date" value={newDate} onChange={setNewDate} /> : ask === "delete" ? <p className="text-sm">The draft will be removed. This cannot be undone.</p> : <TextArea label={needsReason ? "Reason (required)" : "Reason (optional)"} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300} />}
      </Modal>
      <RepairModal open={repair} onClose={() => setRepair(false)} id={id} p={p} />
    </div>
  );
}

function RepairModal({ open, onClose, id, p }: { open: boolean; onClose: () => void; id: string; p: any }) {
  const [c, setC] = useState<Record<string, string>>({});
  const m = useMut(() => api.post(`/payments/${id}/repair`, { changes: Object.fromEntries(Object.entries(c).filter(([, v]) => v)) }), { okMessage: "Repaired. You can submit it again.", onOk: onClose });
  const f = (k: string, label: string, cur?: string) => <TextField key={k} label={label} placeholder={cur ?? ""} value={c[k] ?? ""} onChange={(e) => setC({ ...c, [k]: e.target.value })} />;
  return (
    <Modal open={open} onClose={onClose} title="Repair payment" footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn btn-primary" onClick={() => m.mutate(undefined)}>Save repair</button></>}>
      <p className="mb-3 text-sm text-ink-soft">Only fill in what needs to change. {p.format_errors?.[0]?.message ?? ""}</p>
      <div className="grid gap-3 sm:grid-cols-2">{f("routing_number", "Routing number", p.beneficiary?.routing_number)}{f("bic", "BIC", p.beneficiary?.bic)}{f("iban", "IBAN")}{f("bank_name", "Bank name", p.beneficiary?.bank_name)}{f("remittance_text", "Remittance", p.remittance_text)}{f("purpose_code", "Purpose code", p.purpose_code)}</div>
    </Modal>
  );
}

export const _pd = { Confirm };
