import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, ApiError } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { CheckField, SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, ErrorState, KV, PageHeader, Skeleton, StatusBadge, Tabs } from "@/components/ui/Layout";
import { Money } from "@/components/ui/Money";
import { Stepper } from "@/components/ui/Misc";
import { fmtDate, fmtDateTime } from "@/lib/dates";
import { useCan } from "@/lib/store";

const RAILS = [["ach_credit", "ACH"], ["wire_domestic", "Domestic wire"], ["wire_intl", "International wire"], ["instant", "Instant"], ["check", "Check"], ["book", "Book transfer"]];
const COUNTRIES = ["US", "GB", "DE", "FR", "IN", "CA", "MX", "AE", "BR", "CN", "JP", "SG", "AU", "NL", "IE", "IT", "ES", "CH"];

export function Payees() {
  useScreen("payees", "Payees");
  const nav = useNavigate();
  const canCreate = useCan("payees.create");
  const [q, setQ] = useState("");
  const [type, setType] = useState("");
  const [status, setStatus] = useState("");
  const [rail, setRail] = useState("");
  const [country, setCountry] = useState("");
  const [page, setPage] = useState(0);
  const list = useGet<any>("/payees", { q, type, status, rail, country, limit: 50, offset: page * 50 });
  return (
    <div>
      <PageHeader screenId="payees" title="Payees" subtitle="Everyone you pay. Changes to bank details need a second person to approve." actions={<>{canCreate && <Link className="btn btn-primary no-underline" to="/payees/new">Add payee</Link>}<Link className="btn no-underline" to="/payees/bank-directory">Bank directory</Link></>} />
      <div className="card mb-3 grid gap-3 p-3 sm:grid-cols-2 lg:grid-cols-5">
        <TextField label="Search" value={q} onChange={(e) => { setQ(e.target.value); setPage(0); }} placeholder="Name" />
        <SelectField label="Type" value={type} placeholder="Any" onChange={(e) => { setType(e.target.value); setPage(0); }} options={[{ value: "business", label: "Business" }, { value: "consumer", label: "Consumer" }]} />
        <SelectField label="Status" value={status} placeholder="Any" onChange={(e) => { setStatus(e.target.value); setPage(0); }} options={["active", "pending_approval", "suspended"]} />
        <SelectField label="Can receive by" value={rail} placeholder="Any" onChange={(e) => { setRail(e.target.value); setPage(0); }} options={RAILS.map(([value, label]) => ({ value, label }))} />
        <SelectField label="Country" value={country} placeholder="Any" onChange={(e) => { setCountry(e.target.value); setPage(0); }} options={COUNTRIES} />
      </div>
      <DataTable columns={[{ key: "name", label: "Name", render: (p: any) => <span className="font-medium">{p.name}</span> }, { key: "type", label: "Type" }, { key: "country", label: "Country" }, { key: "bank", label: "Bank", render: (p: any) => p.accounts?.[0]?.bank_name ?? "—" }, { key: "acct", label: "Account", render: (p: any) => p.accounts?.[0]?.number_masked ?? "—" },
        { key: "status", label: "Status", render: (p: any) => <span className="flex gap-1"><StatusBadge status={p.status === "pending_approval" ? "PENDING_APPROVAL" : p.status} />{p.in_cool_off && <Badge tone="warn">Cool-off</Badge>}{p.pending_change && <Badge tone="info">Change pending</Badge>}</span> },
        { key: "ver", label: "Verified", defaultHidden: true, render: (p: any) => p.verification?.result ?? "—" }, { key: "last", label: "Last paid", render: (p: any) => fmtDate(p.usage?.last_paid) }, { key: "ytd", label: "Paid this year", align: "right", render: (p: any) => <Money value={p.usage?.total_ytd} ccy="USD" hideCcy /> }]}
        rows={list.data?.items} rowKey={(p: any) => p.id} loading={list.isLoading} error={list.error} onRetry={() => list.refetch()} total={list.data?.total} page={page} pageSize={50} onPage={setPage} onRowClick={(p: any) => nav(`/payees/${p.id}`)} storageKey="payees" caption="Payees" emptyTitle="No payees match" />
    </div>
  );
}

/** NOTE-30: what the waiting change would alter, side by side. Account numbers are masked by the server. */
function PendingChange({ id }: { id: string }) {
  const rv = useGet<any>(`/payees/${id}/review`);
  const rows: any[] = rv.data?.changes ?? [];
  return (
    <div className="mb-3">
      <Alert tone="info" title="A change is waiting for approval">Payments use the current details until it is approved.{rv.data?.bank_details_change ? ` Bank details are changing, so payments to the new details are held for ${rv.data.cool_off_hours} hours after approval.` : ""}</Alert>
      {rows.length > 0 && (
        <table className="mt-2 w-full text-sm" aria-label="Changes waiting for approval">
          <thead><tr className="text-left text-xs text-ink-muted"><th className="py-1">What</th><th>Now</th><th>After the change</th></tr></thead>
          <tbody>{rows.map((r) => (
            <tr key={r.field} className={r.bank_detail ? "bg-warn/10" : ""}><td className="py-1 pr-3 font-medium">{r.label}{r.bank_detail && <Badge tone="warn">Bank detail</Badge>}</td><td className="pr-3">{r.current ?? "None"}</td><td className="font-semibold">{r.proposed ?? "Removed"}</td></tr>
          ))}</tbody>
        </table>
      )}
    </div>
  );
}

export function PayeeDetail() {
  const { id = "" } = useParams();
  useScreen("payee-detail", "Payee");
  const canEdit = useCan("payees.edit");
  const q = useGet<any>(`/payees/${id}`);
  const [tab, setTab] = useState("details");
  const [edit, setEdit] = useState(false);
  const [f, setF] = useState<any>({});
  const verify = useMut(() => api.post(`/payees/${id}/verify`), { okMessage: "Verification complete" });
  const status = useMut((action: string) => api.post(`/payees/${id}/status`, { action }), { okMessage: "Updated" });
  const save = useMut(() => api.patch(`/payees/${id}`, f), { okMessage: "Change sent for approval", onOk: () => setEdit(false) });
  if (q.isLoading) return <Skeleton />;
  if (q.error) return <ErrorState error={q.error} />;
  const p = q.data;
  const a = p.accounts?.[0];
  return (
    <div>
      <PageHeader screenId="payee-detail" title={p.name} subtitle={`${p.type} · ${p.country}`} back={{ to: "/payees", label: "Payees" }}
        actions={<>{canEdit && <button className="btn" onClick={() => { setF({ name: p.name, email: p.email ?? "", accounts: a ? [{ id: a.id, bank_name: a.bank_name, routing_number: a.routing_number ?? "", account_number: "" }] : [] }); setEdit(true); }}>Edit</button>}
          <button className="btn" onClick={() => verify.mutate(undefined)} disabled={verify.isPending}>Verify bank details</button>
          {canEdit && p.status === "active" && <button className="btn" onClick={() => status.mutate("suspend")}>Suspend</button>}{canEdit && p.status === "suspended" && <button className="btn" onClick={() => status.mutate("reactivate")}>Reactivate</button>}{canEdit && <button className="btn btn-danger" onClick={() => confirm(`Delete ${p.name}?`) && status.mutate("delete")}>Delete</button>}</>} />
      <div className="mb-3 flex flex-wrap gap-2"><StatusBadge status={p.status === "pending_approval" ? "PENDING_APPROVAL" : p.status} />{p.in_cool_off && <Badge tone="warn">Cool-off until {fmtDateTime(p.cool_off_until)}</Badge>}{p.verification?.result && <Badge tone={p.verification.result === "match" ? "ok" : "warn"}>Name check: {p.verification.result}</Badge>}{p.screening_status && p.screening_status !== "clear" && <Badge tone="bad">Screening: {p.screening_status}</Badge>}</div>
      {p.pending_change && <PendingChange id={p.id} />}
      {p.in_cool_off && <div className="mb-3"><Alert tone="warn" title="Recently changed bank details">Large payments to this payee may be held until the cool-off ends.</Alert></div>}
      <Tabs tabs={[{ key: "details", label: "Details" }, { key: "accounts", label: "Bank accounts" }, { key: "history", label: "Payments" }]} value={tab} onChange={setTab} />
      {tab === "details" && <Card><KV items={[["Name", p.name], ["Type", p.type], ["Country", p.country], ["Email", p.email], ["Default rail", p.default_rail], ["Tags", (p.tags ?? []).join(", ") || "None"], ["Payments made", p.usage?.payments], ["Last paid", fmtDate(p.usage?.last_paid)], ["Paid this year", <Money key="y" value={p.usage?.total_ytd} ccy="USD" />]] as any} /></Card>}
      {tab === "accounts" && <DataTable columns={[{ key: "bank_name", label: "Bank" }, { key: "number_masked", label: "Account" }, { key: "routing_number", label: "Routing" }, { key: "bic", label: "BIC" }, { key: "iban_masked", label: "IBAN" }, { key: "bank_country", label: "Country" }, { key: "rail_set", label: "Can receive", render: (x: any) => (x.rail_set ?? []).map((r: string) => r.replace(/_/g, " ")).join(", ") }]} rows={p.accounts} rowKey={(x: any) => x.id} columnPicker={false} caption="Bank accounts" />}
      {tab === "history" && <DataTable columns={[{ key: "reference", label: "Reference", render: (x: any) => <Link to={`/payments/${x.id}`}>{x.reference}</Link> }, { key: "amount", label: "Amount", align: "right", render: (x: any) => <Money value={x.amount} ccy={x.currency} /> }, { key: "value_date", label: "Date", render: (x: any) => fmtDate(x.value_date) }, { key: "status", label: "Status", render: (x: any) => <StatusBadge status={x.status} /> }]} rows={p.recent_payments} rowKey={(x: any) => x.id} columnPicker={false} caption="Recent payments" emptyTitle="No payments yet" />}
      {edit && (
        <Card title="Edit payee" className="mt-3"><p className="mb-3 text-sm text-ink-soft">Changes to the name, email or bank details are sent to a second person for approval.</p>
          <div className="grid gap-3 sm:grid-cols-2"><TextField label="Name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /><TextField label="Email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} />
            {f.accounts?.[0] && <><TextField label="Routing number" value={f.accounts[0].routing_number} onChange={(e) => setF({ ...f, accounts: [{ ...f.accounts[0], routing_number: e.target.value.replace(/\D/g, "") }] })} /><TextField label="New account number (leave blank to keep)" value={f.accounts[0].account_number} onChange={(e) => setF({ ...f, accounts: [{ ...f.accounts[0], account_number: e.target.value }] })} /></>}</div>
          <div className="mt-3 flex gap-2"><button className="btn btn-primary" onClick={() => save.mutate(undefined)} disabled={save.isPending}>Send for approval</button><button className="btn" onClick={() => setEdit(false)}>Cancel</button></div></Card>)}
    </div>
  );
}

export function PayeeWizard() {
  useScreen("payee-wizard", "Add payee");
  const nav = useNavigate();
  const [step, setStep] = useState(0);
  const [f, setF] = useState<any>({ name: "", type: "business", email: "", country: "US", bank_country: "US", routing_number: "", account_number: "", bic: "", iban: "", bank_name: "", rails: ["ach_credit", "wire_domestic"] });
  const [err, setErr] = useState<ApiError | null>(null);
  const [bank, setBank] = useState<any>(null);
  const intl = f.bank_country !== "US";
  useEffect(() => { setBank(null); if (f.routing_number.length === 9) api.get("/bank-directory/lookup", { aba: f.routing_number }).then((r) => setBank(r)).catch(() => undefined); }, [f.routing_number]);
  useEffect(() => { if (bank?.items?.[0] && !f.bank_name) setF((x: any) => ({ ...x, bank_name: bank.items[0].name })); }, [bank]); // eslint-disable-line react-hooks/exhaustive-deps
  const create = useMut(() => api.post("/payees", { name: f.name, type: f.type, email: f.email || undefined, country: f.country, accounts: [{ rail_set: f.rails, account_number: f.account_number || undefined, routing_number: f.routing_number || undefined, bic: f.bic || undefined, iban: f.iban || undefined, bank_name: f.bank_name || undefined, bank_country: f.bank_country }] }), { quiet: true, onOk: (p) => nav(`/payees/${p.id}`) });
  const submit = () => { setErr(null); create.mutate(undefined, { onError: (e) => setErr(e as ApiError) }); };
  const canNext = step === 0 ? f.name.trim().length >= 2 : step === 1 ? (!!f.account_number || !!f.iban) : true;
  return (
    <div>
      <PageHeader screenId="payee-wizard" title="Add payee" subtitle="We check the bank details as you type." back={{ to: "/payees", label: "Payees" }} />
      <Stepper steps={["Who", "Bank details", "Review"]} current={step} />
      <Card className="mt-3">
        {err && <div className="mb-3"><Alert tone="bad" title="We could not add this payee">{err.message}</Alert></div>}
        {step === 0 && <div className="grid gap-3 sm:grid-cols-2"><TextField label="Payee name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} required autoFocus /><SelectField label="Type" value={f.type} onChange={(e) => setF({ ...f, type: e.target.value })} options={[{ value: "business", label: "Business" }, { value: "consumer", label: "Consumer (person)" }]} help="ACH to a business uses CCD or CTX; to a person uses PPD, WEB or TEL." /><TextField label="Email (for remittance advice)" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /><SelectField label="Country" value={f.country} onChange={(e) => setF({ ...f, country: e.target.value, bank_country: e.target.value })} options={COUNTRIES} /></div>}
        {step === 1 && <div className="grid gap-3 sm:grid-cols-2">
          <SelectField label="Bank country" value={f.bank_country} onChange={(e) => setF({ ...f, bank_country: e.target.value })} options={COUNTRIES} />
          {!intl ? <TextField label="ABA routing number" inputMode="numeric" maxLength={9} value={f.routing_number} onChange={(e) => setF({ ...f, routing_number: e.target.value.replace(/\D/g, "") })} error={f.routing_number.length === 9 && bank?.aba_valid === false ? "This routing number fails the check-digit test. Check it with the payee." : undefined} help={bank?.items?.[0] ? `${bank.items[0].name}, ${bank.items[0].city ?? ""}` : undefined} /> : <><TextField label="IBAN" value={f.iban} onChange={(e) => setF({ ...f, iban: e.target.value })} /><TextField label="SWIFT / BIC" value={f.bic} onChange={(e) => setF({ ...f, bic: e.target.value.toUpperCase() })} /></>}
          <TextField label="Account number" value={f.account_number} onChange={(e) => setF({ ...f, account_number: e.target.value.replace(/\s/g, "") })} />
          <TextField label="Bank name" value={f.bank_name} onChange={(e) => setF({ ...f, bank_name: e.target.value })} />
          <fieldset className="sm:col-span-2"><legend className="label">This account can receive</legend><div className="flex flex-wrap gap-4">{RAILS.map(([k, l]) => <CheckField key={k} label={l} checked={f.rails.includes(k)} onChange={(v) => setF({ ...f, rails: v ? [...f.rails, k] : f.rails.filter((x: string) => x !== k) })} />)}</div></fieldset></div>}
        {step === 2 && <><KV items={[["Name", f.name], ["Type", f.type], ["Country", f.country], ["Bank", f.bank_name || "—"], ["Account", f.account_number ? `••••${f.account_number.slice(-4)}` : f.iban], ["Routing / BIC", f.routing_number || f.bic || "—"]] as any} /><p className="mt-3 text-sm text-ink-soft">A second person approves new payees before you can pay them. You may be asked for a verification code.</p></>}
        <div className="mt-4 flex justify-between"><button className="btn" disabled={step === 0} onClick={() => setStep(step - 1)}>Back</button>{step < 2 ? <button className="btn btn-primary" disabled={!canNext} onClick={() => setStep(step + 1)}>Next</button> : <button className="btn btn-primary" disabled={create.isPending} onClick={submit}>Submit for approval</button>}</div>
      </Card>
    </div>
  );
}

export function BankDirectory() {
  useScreen("bank-directory", "Bank directory");
  const [q, setQ] = useState("");
  const [aba, setAba] = useState("");
  const res = useGet<any>(q.length > 2 || aba.length === 9 ? "/bank-directory/lookup" : null, aba.length === 9 ? { aba } : { q });
  const banks = useGet<{ items: any[] }>("/approved-banks");
  const canManage = useCan("banks.manage");
  const add = useMut((b: any) => api.post("/approved-banks", { identifier: b.identifier, identifier_type: b.type }), { okMessage: "Bank added. It needs approval before use." });
  return (
    <div>
      <PageHeader screenId="bank-directory" title="Bank directory" subtitle="Look up routing numbers and BICs. Banks you pay need to be approved once." />
      <div className="card mb-3 grid gap-3 p-3 sm:grid-cols-2"><TextField label="Bank name" value={q} onChange={(e) => setQ(e.target.value)} placeholder="At least 3 letters" /><TextField label="Routing number (ABA)" inputMode="numeric" maxLength={9} value={aba} onChange={(e) => setAba(e.target.value.replace(/\D/g, ""))} error={aba.length === 9 && res.data?.aba_valid === false ? "Fails the check-digit test" : undefined} /></div>
      <DataTable columns={[{ key: "name", label: "Bank", render: (b: any) => <span className="font-medium">{b.name}</span> }, { key: "identifier", label: "Code" }, { key: "type", label: "Type" }, { key: "city", label: "City" }, { key: "country", label: "Country" }, { key: "nets", label: "Networks", render: (b: any) => [b.ach && "ACH", b.wire && "Wire", b.rtp && "RTP", b.fednow && "FedNow"].filter(Boolean).join(", ") }, { key: "a", label: "", render: (b: any) => canManage && <button className="btn btn-sm" onClick={() => add.mutate(b)}>Approve for payments</button> }]}
        rows={res.data?.items} rowKey={(b: any) => b.identifier + b.type} loading={res.isFetching} columnPicker={false} caption="Directory results" emptyTitle="Search to see banks" />
      <h2 className="mb-2 mt-6">Banks approved for your company</h2>
      <DataTable columns={[{ key: "bank_name", label: "Bank" }, { key: "bank_identifier", label: "Code" }, { key: "status", label: "Status", render: (b: any) => <StatusBadge status={b.status === "approved" ? "active" : "PENDING_APPROVAL"} /> }]} rows={banks.data?.items} rowKey={(b: any) => b.id} loading={banks.isLoading} columnPicker={false} caption="Approved banks" emptyTitle="None yet" />
    </div>
  );
}

export function PayeeApprovals() {
  useScreen("payee-approvals", "Payee approvals");
  return <ApprovalsInbox only="payee" screen="payee-approvals" title="Payee approvals" subtitle="New payees and changes to bank details wait here for a second person." />;
}

import { ApprovalsInbox } from "@/features/approvals/Approvals";
