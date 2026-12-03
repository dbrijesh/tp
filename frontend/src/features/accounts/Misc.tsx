import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { CheckField, MultiSelect, TextField } from "@/components/ui/Form";
import { Badge, Card, EmptyState, PageHeader, Skeleton } from "@/components/ui/Layout";
import { Modal } from "@/components/ui/Overlay";
import { AuthImage } from "@/features/transactions/TransactionDetail";
import { Money } from "@/components/ui/Money";
import { fmtDate } from "@/lib/dates";
import { useCan } from "@/lib/store";

export function AccountGroups() {
  useScreen("account-groups", "Account groups");
  const can = useCan("accounts.manage");
  const groups = useGet<any>("/account-groups");
  const books = useGet<any>("/books");
  const accts = useGet<any>("/accounts/picker", { limit: 300 });
  const [edit, setEdit] = useState<any>(null);
  const save = useMut(() => (edit.id ? api.patch(`/account-groups/${edit.id}`, { name: edit.name, shared: edit.shared, description: edit.description, account_ids: edit.account_ids }) : api.post("/account-groups", { name: edit.name, shared: edit.shared, description: edit.description, account_ids: edit.account_ids })), { okMessage: "Saved", onOk: () => setEdit(null) });
  const members = useMut((v: { id: string; ids: string[] }) => api.post(`/account-groups/${v.id}/members`, { account_ids: v.ids }), { okMessage: "Members updated" });
  const del = useMut((id: string) => api.del(`/account-groups/${id}`), { okMessage: "Group deleted" });
  const options = (accts.data?.items ?? []).map((a: any) => ({ value: a.id, label: `${a.label} ••••${a.last4}` }));
  return (
    <div>
      <PageHeader screenId="account-groups" title="Account groups" subtitle="Group accounts to report on them together. An account can be in several groups." actions={can && <button className="btn btn-primary" onClick={() => setEdit({ name: "", shared: true, description: "", account_ids: [] })}>New group</button>} />
      <div className="grid gap-3 md:grid-cols-2">{groups.isLoading ? <Skeleton /> : groups.data?.items.map((g: any) => (
        <Card key={g.id} title={g.name} actions={<Badge>{g.count} accounts</Badge>}><p className="text-sm text-ink-soft">{g.description || (g.shared ? "Shared with your company" : "Only you")}</p>
          <div className="mt-3 flex flex-wrap gap-2"><Link className="btn btn-sm no-underline" to={`/accounts?view=grouped`}>Use as a filter</Link>{can && <><button className="btn btn-sm" onClick={() => setEdit({ id: g.id, name: g.name, shared: g.shared, description: g.description ?? "", account_ids: [] })}>Edit</button><button className="btn btn-sm" onClick={() => confirm(`Delete ${g.name}?`) && del.mutate(g.id)}>Delete</button></>}</div></Card>))}
        {groups.data?.items.length === 0 && <EmptyState title="No groups yet" />}</div>
      <h2 className="mb-2 mt-6">Books</h2>
      <DataTable columns={[{ key: "name", label: "Book" }, { key: "base_currency", label: "Base currency" }, { key: "count", label: "Accounts", align: "right" }]} rows={books.data?.items} rowKey={(b: any) => b.id} loading={books.isLoading} columnPicker={false} caption="Books" emptyTitle="No books" />
      <Modal open={!!edit} onClose={() => setEdit(null)} title={edit?.id ? "Edit group" : "New group"} footer={<><button className="btn" onClick={() => setEdit(null)}>Cancel</button>{edit?.id && edit.account_ids.length > 0 && <button className="btn" onClick={() => members.mutate({ id: edit.id, ids: edit.account_ids })}>Add the chosen accounts</button>}<button className="btn btn-primary" disabled={!edit?.name || edit.name.length < 2} onClick={() => save.mutate(undefined)}>Save</button></>}>
        {edit && <div className="space-y-3"><TextField label="Name" value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /><TextField label="Description" value={edit.description} onChange={(e) => setEdit({ ...edit, description: e.target.value })} /><MultiSelect label={edit.id ? "Add accounts" : "Accounts"} value={edit.account_ids} onChange={(v) => setEdit({ ...edit, account_ids: v })} options={options} placeholder="Choose accounts" /><CheckField label="Share with everyone in the company" checked={edit.shared} onChange={(v) => setEdit({ ...edit, shared: v })} /></div>}
      </Modal>
    </div>
  );
}

export function SavedSearchesPage() {
  useScreen("saved-searches", "Saved searches");
  const nav = useNavigate();
  const tx = useGet<any>("/saved-searches", { screen: "transactions" });
  const pay = useGet<any>("/saved-searches", { screen: "payments" });
  const del = useMut((id: string) => api.del(`/saved-searches/${id}`), { okMessage: "Deleted" });
  const row = (screen: string) => (s: any) => (
    <li key={s.id} className="flex items-center justify-between py-2 text-sm"><span>{s.name}{s.shared && <Badge tone="info">Shared{s.owner_name ? ` by ${s.owner_name}` : ""}</Badge>}</span>
      <span className="flex gap-1"><button className="btn btn-sm btn-primary" onClick={() => nav(screen === "transactions" ? `/transactions?f=${encodeURIComponent(JSON.stringify(s.filters_json))}` : `/payments`)}>Run</button><button className="btn btn-sm" onClick={() => del.mutate(s.id)}>Delete</button></span></li>
  );
  return (
    <div>
      <PageHeader screenId="saved-searches" title="Saved searches" subtitle="Run a search you saved. Save one from the Transactions or Payment centre filters." />
      <div className="grid gap-3 lg:grid-cols-2"><Card title="Transactions"><ul className="divide-y divide-line">{tx.data?.items.map(row("transactions"))}{tx.data?.items.length === 0 && <li className="py-2 text-sm text-ink-muted">None yet.</li>}</ul></Card><Card title="Payments"><ul className="divide-y divide-line">{pay.data?.items.map(row("payments"))}{pay.data?.items.length === 0 && <li className="py-2 text-sm text-ink-muted">None yet.</li>}</ul></Card></div>
    </div>
  );
}

export function CheckImages() {
  useScreen("check-images", "Check image viewer");
  const [num, setNum] = useState("");
  const [applied, setApplied] = useState("");
  const [side, setSide] = useState<"front" | "back">("front");
  const [pick, setPick] = useState<any>(null);
  const res = useGet<any>(applied ? "/checks/search" : null);
  void res;
  const [items, setItems] = useState<any[] | null>(null);
  const search = useMut(() => api.post("/checks/search", { check_number: num || undefined, limit: 24 }), { onOk: (r) => { setItems(r.items); setApplied(num); }, invalidate: [] });
  return (
    <div>
      <PageHeader screenId="check-images" title="Check image viewer" subtitle="Front and back images of paid checks." />
      <Card className="mb-3"><div className="flex flex-wrap items-end gap-3"><TextField label="Check number" value={num} onChange={(e) => setNum(e.target.value.replace(/\D/g, ""))} /><button className="btn btn-primary" onClick={() => search.mutate(undefined)} disabled={search.isPending}>Find</button><Link to="/checks/search" className="text-sm">Search by amount or date</Link></div></Card>
      {items && (items.length === 0 ? <EmptyState title="No paid checks match" /> : <DataTable columns={[{ key: "check_number", label: "Check", render: (t: any) => `#${t.check_number}` }, { key: "posted_date", label: "Paid", render: (t: any) => fmtDate(t.posted_date) }, { key: "counterparty_name", label: "Payee" }, { key: "amount", label: "Amount", align: "right", render: (t: any) => <Money value={t.amount} ccy={t.currency} /> }]} rows={items} rowKey={(t: any) => t.id} onRowClick={(t: any) => setPick(t)} columnPicker={false} caption="Paid checks" />)}
      <Modal open={!!pick} onClose={() => setPick(null)} title={pick ? `Check #${pick.check_number}` : ""} size="lg" footer={<><button className={`btn ${side === "front" ? "btn-primary" : ""}`} onClick={() => setSide("front")}>Front</button><button className={`btn ${side === "back" ? "btn-primary" : ""}`} onClick={() => setSide("back")}>Back</button></>}>{pick && <AuthImage path={`/transactions/${pick.id}/images`} query={{ side }} alt={`Check ${pick.check_number}, ${side}`} />}</Modal>
    </div>
  );
}
