import { Flag, ImageIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { Badge, KV, Skeleton, StatusBadge, Tabs, ErrorState } from "@/components/ui/Layout";
import { Money } from "@/components/ui/Money";
import { Drawer, Modal } from "@/components/ui/Overlay";
import { TextArea, TextField } from "@/components/ui/Form";
import { useCan } from "@/lib/store";
import { fmtDate, fmtDateTime } from "@/lib/dates";

const SHOW: [string, string][] = [["posted_date", "Posted date"], ["value_date", "Value date"], ["rail", "Rail"], ["rail_subtype", "Rail sub-type"], ["sec_code", "SEC code"], ["bank_ref", "Bank reference"], ["customer_ref", "Customer reference"], ["end_to_end_id", "End-to-end ID"],
  ["uetr", "UETR"], ["trace_number", "Trace number"], ["batch_number", "Batch"], ["ach_company_name", "ACH company"], ["ach_company_id", "ACH company ID"], ["ach_entry_desc", "Entry description"], ["check_number", "Check number"], ["lockbox_number", "Lockbox"],
  ["deposit_ticket", "Deposit ticket"], ["counterparty_name", "Counterparty"], ["counterparty_bank", "Counterparty bank"], ["counterparty_country", "Country"], ["category", "Category"], ["file_name", "Source file"], ["source_format", "Source format"]];

/** TXN-05: every field, BAI2 code, addenda, remittance, images, related payment and dispute. */
export function TransactionDrawer({ id, onClose }: { id: string; onClose: () => void }) {
  const t = useGet<any>(`/transactions/${id}`);
  const canEdit = useCan("transactions.edit");
  const canDispute = useCan("transactions.dispute");
  const [tab, setTab] = useState("details");
  const [note, setNote] = useState("");
  const [dispute, setDispute] = useState(false);
  const [reason, setReason] = useState("");
  const [side, setSide] = useState<"front" | "back">("front");
  const addNote = useMut(() => api.post(`/transactions/${id}/notes`, { body: note }), { okMessage: "Note added", invalidate: [[`/transactions/${id}`]], onOk: () => setNote("") });
  const flag = useMut(() => api.post(`/transactions/${id}/flag`), { invalidate: [[`/transactions/${id}`]] });
  const open = useMut(() => api.post(`/transactions/${id}/dispute`, { reason }), { okMessage: "Service request opened", onOk: () => setDispute(false) });
  const d = t.data;
  return (
    <Drawer open onClose={onClose} title="Transaction detail" width="max-w-2xl">
      {t.isLoading ? <Skeleton rows={6} /> : t.error ? <ErrorState error={t.error} /> : (
        <div className="space-y-4">
          <div className="flex items-start justify-between gap-3">
            <div><p className="text-lg font-semibold">{d.description}</p><p className="text-sm text-ink-muted">{d.account} · {fmtDate(d.posted_date)}</p></div>
            <div className="text-right"><p className="text-2xl font-semibold"><Money value={d.amount} ccy={d.currency} dc={d.dc} /></p><StatusBadge status={d.status} /></div>
          </div>
          <Tabs tabs={[{ key: "details", label: "Details" }, { key: "addenda", label: "Addenda and remittance" }, ...(d.has_image ? [{ key: "image", label: "Image" }] : []), { key: "notes", label: `Notes (${d.notes.length})` }]} value={tab} onChange={setTab} />
          {tab === "details" && (
            <>
              <KV items={[["BAI2 code", `${d.bai.code} · ${d.bai.description}`], ["BAI2 group", d.bai.group], ["Amount in USD", <Money key="b" value={d.base_amount} ccy="USD" />], ...SHOW.filter(([k]) => d[k]).map(([k, l]) => [l, String(d[k])] as [string, string]),
                ["Tags", (d.tags ?? []).length ? d.tags.map((x: string) => <Badge key={x}>{x}</Badge>) : "None"], ["Reconciled", d.reconciled ? "Yes" : "No"]] as any} />
              {d.related_payment && <p className="text-sm">Related payment: <Link to={d.related_payment.link}>open the payment</Link></p>}
            </>
          )}
          {tab === "addenda" && (
            <div className="space-y-3 text-sm"><div><p className="text-xs font-semibold text-ink-muted">Addenda</p><p className="whitespace-pre-wrap">{d.addenda_text || "None"}</p></div><div><p className="text-xs font-semibold text-ink-muted">Remittance</p><p className="whitespace-pre-wrap">{d.remittance_text || "None"}</p></div></div>
          )}
          {tab === "image" && (
            <div><div className="mb-2 flex gap-2"><button className={`btn btn-sm ${side === "front" ? "btn-primary" : ""}`} onClick={() => setSide("front")}>Front</button><button className={`btn btn-sm ${side === "back" ? "btn-primary" : ""}`} onClick={() => setSide("back")}>Back</button></div>
              <AuthImage path={`/transactions/${id}/images`} query={{ side }} alt={`Check or deposit image, ${side}`} /></div>
          )}
          {tab === "notes" && (
            <div className="space-y-3">{d.notes.map((n: any) => <div key={n.id} className="rounded-lg bg-surface-alt p-3 text-sm"><p>{n.body}</p><p className="mt-1 text-xs text-ink-muted">{n.author} · {fmtDateTime(n.at)}</p></div>)}
              {d.notes.length === 0 && <p className="text-sm text-ink-muted">No notes yet.</p>}
              {canEdit && <div className="flex gap-2"><div className="flex-1"><TextField label="Add a note" value={note} onChange={(e) => setNote(e.target.value)} /></div><button className="btn btn-primary mt-6" disabled={!note.trim()} onClick={() => addNote.mutate(undefined)}>Add</button></div>}</div>
          )}
          <div className="flex flex-wrap gap-2 border-t border-line pt-3">
            {canEdit && <button className="btn" onClick={() => flag.mutate(undefined)}><Flag size={14} aria-hidden /> {d.flagged ? "Remove flag" : "Flag"}</button>}
            {canDispute && <button className="btn" onClick={() => setDispute(true)}>Dispute or ask the bank</button>}
            {d.has_image && <button className="btn" onClick={() => setTab("image")}><ImageIcon size={14} aria-hidden /> View image</button>}
          </div>
          <Modal open={dispute} onClose={() => setDispute(false)} title="Ask the bank about this transaction" size="sm" footer={<><button className="btn" onClick={() => setDispute(false)}>Cancel</button><button className="btn btn-primary" disabled={reason.trim().length < 3} onClick={() => open.mutate(undefined)}>Open request</button></>}>
            <TextArea label="What is wrong?" value={reason} onChange={(e) => setReason(e.target.value)} />
          </Modal>
        </div>
      )}
    </Drawer>
  );
}

/** Fetches an image with the bearer token (img tags cannot send headers). */
export function AuthImage({ path, query, alt }: { path: string; query?: Record<string, string>; alt: string }) {
  const [src, setSrc] = useState<string | null>(null);
  const [err, setErr] = useState(false);
  const key = JSON.stringify(query);
  useEffect(() => { let u: string | null = null; setErr(false); api.blobUrl(path, query).then((x) => { u = x; setSrc(x); }).catch(() => setErr(true)); return () => { if (u) URL.revokeObjectURL(u); }; }, [path, key]); // eslint-disable-line react-hooks/exhaustive-deps
  if (err) return <p className="text-sm text-bad">The image could not be loaded.</p>;
  return src ? <img className="w-full rounded border border-line" alt={alt} src={src} /> : <Skeleton rows={4} />;
}
