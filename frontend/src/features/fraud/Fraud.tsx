import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { AmountField, DateField, SelectField, TextArea, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, EmptyState, KV, Kpi, PageHeader, Skeleton, StatusBadge, Tabs } from "@/components/ui/Layout";
import { Money } from "@/components/ui/Money";
import { Modal, Drawer } from "@/components/ui/Overlay";
import { FileDrop } from "@/components/ui/Misc";
import { AccountPicker } from "@/components/ui/Pickers";
import { AuthImage } from "@/features/transactions/TransactionDetail";
import { fmtDate, fmtDateTime, timeAgo } from "@/lib/dates";
import { useCan } from "@/lib/store";

export function FraudHome() {
  useScreen("positive-pay", "Fraud and positive pay");
  const nav = useNavigate();
  const canCb = useCan("fraud.callback");
  const q = useGet<any>("/fraud/overview");
  const pp = useGet<any>("/pospay/overview", undefined, { retry: false });
  const rules = useGet<any>("/fraud/company-rules");
  const canRules = useCan("admin.settings.edit");
  const [tab, setTab] = useState("overview");
  const [ruleType, setRuleType] = useState("");
  const [minAmt, setMinAmt] = useState("");
  const respond = useMut((v: { id: string; decision: string }) => api.post(`/fraud/held/${v.id}/respond`, { decision: v.decision }), { okMessage: "Thank you. Your answer was recorded." });
  const addRule = useMut(() => api.post("/fraud/company-rules", { type: ruleType, min_amount: minAmt || undefined }), { okMessage: "Rule added", onOk: () => { setRuleType(""); setMinAmt(""); } });
  const delRule = useMut((id: string) => api.del(`/fraud/company-rules/${id}`), { okMessage: "Rule removed" });
  if (q.isLoading) return <Skeleton rows={8} />;
  const o = q.data;
  const s = o?.security;
  return (
    <div>
      <PageHeader screenId="positive-pay" title="Fraud and positive pay" subtitle="What needs your decision, what is on hold and how well protected you are." actions={<Link className="btn no-underline" to="/positive-pay/exceptions">Check exceptions</Link>} />
      <div className="mb-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Kpi label="Exceptions to decide" value={o.open_exceptions} sub={<Money value={o.open_exceptions_amount} ccy="USD" hideCcy />} tone={o.open_exceptions ? "warn" : undefined} />
        <Kpi label="Payments on hold" value={o.held_payments.length} tone={o.held_payments.length ? "warn" : undefined} />
        <Kpi label="Open cases" value={o.cases.length} />
        <Kpi label="Security score" value={`${s.score} (${s.grade})`} tone={s.score >= 75 ? "ok" : "warn"} />
      </div>
      {pp.data?.cutoff && <div className="mb-3"><Alert tone={pp.data.cutoff.open ? "info" : "warn"} title={pp.data.cutoff.open ? `Decision cut-off in ${pp.data.cutoff.minutes_left ?? "?"} minutes` : "Today's decision cut-off has passed"}>If you do not decide, the default is to {pp.data.default_decision}. {pp.data.enrolled_accounts} of {pp.data.eligible_accounts} checking accounts use positive pay.</Alert></div>}
      <Tabs tabs={[{ key: "overview", label: "Held payments and cases" }, { key: "security", label: "Security score" }, { key: "rules", label: "Company rules" }, { key: "events", label: "Recent risk events" }]} value={tab} onChange={setTab} />
      {tab === "overview" && (
        <div className="grid gap-3 lg:grid-cols-2">
          <Card title="Payments held for review">
            {o.held_payments.length === 0 ? <EmptyState title="Nothing is on hold" /> : <ul className="divide-y divide-line">{o.held_payments.map((h: any) => (
              <li key={h.id} className="py-3 text-sm"><div className="flex items-start justify-between gap-2"><div><Link to={`/payments/${h.id}`} className="font-medium">{h.reference}</Link> · {h.payee_name}<p className="mt-0.5 text-ink-soft">{h.summary}</p></div><div className="text-right"><Money value={h.amount} ccy={h.currency} /><div><Badge tone={h.band === "high" || h.band === "critical" ? "bad" : "warn"}>{h.band}</Badge></div></div></div>
                {h.awaiting_you && canCb && <div className="mt-2 flex gap-2"><button className="btn btn-sm btn-primary" onClick={() => respond.mutate({ id: h.id, decision: "confirm" })}>It is genuine: release</button><button className="btn btn-sm btn-danger" onClick={() => respond.mutate({ id: h.id, decision: "deny" })}>Not mine: stop it</button></div>}
                {h.case_id && <p className="mt-1 text-xs"><Link to={`/fraud/cases/${h.case_id}`}>Open case</Link></p>}</li>))}</ul>}
          </Card>
          <Card title="Open cases">{o.cases.length === 0 ? <EmptyState title="No open cases" /> : <ul className="divide-y divide-line text-sm">{o.cases.map((c: any) => <li key={c.id}><button className="flex w-full items-center justify-between py-2 text-left" onClick={() => nav(`/fraud/cases/${c.id}`)}><span><strong>{c.number}</strong> · {c.type?.replace(/_/g, " ")}<span className="block text-xs text-ink-muted">{c.summary}</span></span><StatusBadge status={c.severity ?? "info"} /></button></li>)}</ul>}</Card>
        </div>
      )}
      {tab === "security" && (
        <div className="grid gap-3 lg:grid-cols-2">{s.checks.map((c: any) => <Card key={c.key} title={c.name} actions={<span className="text-sm font-semibold">{c.percent}%</span>}><div className="mb-2 h-2 overflow-hidden rounded bg-surface-sunken"><div className={`h-full ${c.percent >= 90 ? "bg-brand-500" : "bg-amber-500"}`} style={{ width: `${c.percent}%` }} /></div><p className="text-sm">{c.detail}</p>{c.recommendation && <p className="mt-1 text-sm font-medium text-warn">{c.recommendation}</p>}</Card>)}</div>
      )}
      {tab === "rules" && (
        <div className="space-y-3">
          <Card title="Rules for your company" actions={undefined}>
            <ul className="divide-y divide-line text-sm">{(rules.data?.items ?? []).map((r: any) => <li key={r.id} className="flex items-center justify-between py-2"><span>{r.name}<span className="block text-xs text-ink-muted">{JSON.stringify(r.conditions_json)} · action {r.action}</span></span>{canRules && <button className="btn btn-sm" onClick={() => delRule.mutate(r.id)}>Remove</button>}</li>)}{rules.data?.items.length === 0 && <li className="py-2 text-ink-muted">No company rules yet. The bank's standard rules always apply.</li>}</ul>
          </Card>
          {canRules && <Card title="Add a rule"><div className="grid gap-3 sm:grid-cols-3"><SelectField label="Rule" value={ruleType} placeholder="Choose" onChange={(e) => setRuleType(e.target.value)} options={Object.entries(rules.data?.types ?? {}).map(([k, v]: any) => ({ value: k, label: v.label }))} /><AmountField label="Threshold amount" value={minAmt} onChange={setMinAmt} /><button className="btn btn-primary mt-6" disabled={!ruleType || addRule.isPending} onClick={() => addRule.mutate(undefined)}>Add rule</button></div></Card>}
        </div>
      )}
      {tab === "events" && <Card pad={false}><ul className="divide-y divide-line text-sm">{o.risk_events.map((e: any, i: number) => <li key={i} className="flex justify-between px-4 py-2"><span>{e.label}</span><span className="text-ink-muted">{timeAgo(e.at)}</span></li>)}{o.risk_events.length === 0 && <li className="p-4 text-ink-muted">Nothing unusual.</li>}</ul></Card>}
    </div>
  );
}

export function FraudCase({ id }: { id: string }) {
  const q = useGet<any>(`/fraud/cases/${id}`);
  const [msg, setMsg] = useState("");
  const post = useMut(() => api.post(`/fraud/cases/${id}/messages`, { body: msg }), { okMessage: "Sent", onOk: () => setMsg("") });
  if (q.isLoading) return <Skeleton />;
  const c = q.data;
  return (
    <div className="space-y-3">
      <PageHeader screenId="positive-pay" title={`Case ${c.number}`} subtitle={c.summary} back={{ to: "/fraud", label: "Fraud" }} />
      <Card><KV items={[["Status", <StatusBadge key="s" status={c.status} />], ["Type", c.type], ["Severity", c.severity], ["Opened", fmtDateTime(c.created_at)], ["Linked", (c.links ?? []).map((l: any) => <Link key={l.id} to={l.type === "payment" ? `/payments/${l.id}` : `/transactions/${l.id}`} className="mr-2">{l.type}</Link>)]] as any} /></Card>
      <Card title="Messages with the bank"><ul className="space-y-2">{c.messages.map((m: any) => <li key={m.id} className={`rounded-lg p-3 text-sm ${m.author === "client" ? "bg-brand-50" : "bg-surface-alt"}`}><p>{m.body}</p><p className="mt-1 text-xs text-ink-muted">{m.author === "client" ? "You" : "Bank"} · {fmtDateTime(m.at)}</p></li>)}{c.messages.length === 0 && <li className="text-sm text-ink-muted">No messages yet.</li>}</ul>
        {!c.status.startsWith("closed") && <div className="mt-3 flex gap-2"><div className="flex-1"><TextArea label="Write to the bank" value={msg} onChange={(e) => setMsg(e.target.value)} /></div><button className="btn btn-primary mt-6" disabled={!msg.trim()} onClick={() => post.mutate(undefined)}>Send</button></div>}</Card>
    </div>
  );
}

/* ---------------- positive pay screens ---------------- */
export function CheckExceptions() {
  useScreen("pp-exceptions", "Check exceptions");
  return <Exceptions kind="check" screen="pp-exceptions" title="Check exceptions" />;
}
export function AchExceptions() {
  useScreen("ach-exceptions", "ACH exceptions");
  return <Exceptions kind="ach" screen="ach-exceptions" title="ACH exceptions" />;
}

function Exceptions({ kind, screen, title }: { kind: string; screen: string; title: string }) {
  const canDecide = useCan(kind === "check" ? "pospay.decision" : "achfilter.decision");
  const [status, setStatus] = useState("open");
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [dec, setDec] = useState<null | { decision: "pay" | "return"; ids: string[] }>(null);
  const [reason, setReason] = useState("");
  const [open, setOpen] = useState<any>(null);
  const [view, setView] = useState("auth");   // ACH only: debits a filter stopped, or entries the bank already posted for you to review
  const review = kind === "ach" ? view === "review" : undefined;
  const q = useGet<any>("/pp-exceptions", { status, kind, review, limit: 300 });
  const reasons = useGet<any>("/pp-return-reasons");
  const run = useMut((v: { ids: string[]; decision: string }) => api.post("/pp-exceptions/decide", { items: v.ids.map((id) => ({ id, decision: v.decision, reason: v.decision === "return" ? reason : undefined })) }), {
    onOk: (r) => { setDec(null); setSel(new Set()); setReason(""); if (r.failed.length) alert(r.failed.map((f: any) => f.message).join("\n")); } });
  const items: any[] = q.data?.items ?? [];
  const cutoff = q.data?.cutoff_state;
  const options = useMemo(() => (kind === "check" ? (reasons.data?.check ?? []).map((x: string) => ({ value: x, label: x })) : (reasons.data?.ach ?? []).map((x: any) => ({ value: `${x.code} ${x.text}`, label: `${x.code}: ${x.text}` }))), [reasons.data, kind]);
  return (
    <div>
      <PageHeader screenId={screen} title={title} subtitle={kind === "check" ? "Pay or return each check that did not match your issue file." : "Debits that your ACH filters stopped. Pay them or return them with a reason."} />
      {cutoff && <div className="mb-3"><Alert tone={cutoff.open ? "info" : "warn"} title={cutoff.open ? `Decision cut-off in ${cutoff.minutes_left ?? "?"} minutes` : "The decision cut-off has passed"}>{cutoff.open ? "Undecided items follow your default decision after the cut-off." : "Open items were decided by your default."}</Alert></div>}
      {kind === "ach" && <Tabs tabs={[{ key: "auth", label: "Stopped by a rule" }, { key: "review", label: "ACH review" }]} value={view} onChange={setView} />}
      {review && <p className="my-2 text-sm text-ink-muted">These debits are already on your account. Accept them, or return them with a Nacha return code before the cut-off.</p>}
      <Tabs tabs={[{ key: "open", label: "To decide" }, { key: "all", label: "All" }, { key: "paid", label: "Paid" }, { key: "returned", label: "Returned" }]} value={status} onChange={setStatus} />
      {sel.size > 0 && canDecide && <div className="mb-2 flex items-center gap-2 rounded-lg bg-brand-50 px-3 py-2 text-sm" role="status"><strong>{sel.size} selected</strong><button className="btn btn-sm btn-primary" onClick={() => setDec({ decision: "pay", ids: [...sel] })}>Pay selected</button><button className="btn btn-sm" onClick={() => setDec({ decision: "return", ids: [...sel] })}>Return selected</button></div>}
      <DataTable columns={[{ key: "item", label: kind === "check" ? "Check" : "Originator", render: (e: any) => <span className="font-medium">{kind === "check" ? `#${e.check_number}` : e.originator_name}</span> }, { key: "account", label: "Account" }, { key: "payee_name", label: "Payee", defaultHidden: kind !== "check" }, { key: "amount", label: "Amount", align: "right", render: (e: any) => <Money value={e.amount} ccy="USD" /> },
        { key: "reasons", label: "Why it is here", render: (e: any) => <span className="flex flex-wrap gap-1">{e.reasons.map((r: any) => <Badge key={r.code} tone="warn">{r.text}</Badge>)}</span> }, { key: "mins", label: "Time left", render: (e: any) => (e.minutes_to_cutoff != null ? `${e.minutes_to_cutoff} min` : "") },
        { key: "status", label: "Status", render: (e: any) => <span className="flex gap-1"><StatusBadge status={e.status} />{e.final_status && <Badge tone="ok">Final</Badge>}</span> }, { key: "a", label: "", render: (e: any) => e.status === "open" && canDecide && <span className="flex gap-1"><button className="btn btn-sm btn-primary" onClick={(ev) => { ev.stopPropagation(); setDec({ decision: "pay", ids: [e.id] }); }}>{review ? "Accept" : "Pay"}</button><button className="btn btn-sm" onClick={(ev) => { ev.stopPropagation(); setDec({ decision: "return", ids: [e.id] }); }}>Return</button></span> }]}
        rows={items} rowKey={(e: any) => e.id} loading={q.isLoading} error={q.error} selectable={canDecide && status === "open"} selected={sel} onSelect={setSel} onRowClick={(e: any) => setOpen(e)} total={q.data?.total} columnPicker={false} caption={title} emptyTitle="No exceptions to decide" />
      <Modal open={!!dec} onClose={() => setDec(null)} title={`${dec?.decision === "pay" ? "Pay" : "Return"} ${dec?.ids.length} item${(dec?.ids.length ?? 0) > 1 ? "s" : ""}`} size="sm" footer={<><button className="btn" onClick={() => setDec(null)}>Back</button><button className={`btn ${dec?.decision === "return" ? "btn-danger" : "btn-primary"}`} disabled={run.isPending || (dec?.decision === "return" && !reason)} onClick={() => dec && run.mutate({ ids: dec.ids, decision: dec.decision })}>Confirm</button></>}>
        {dec?.decision === "return" ? <SelectField label="Return reason" value={reason} placeholder="Choose a reason" onChange={(e) => setReason(e.target.value)} options={options} /> : <p className="text-sm">The bank will pay {dec?.ids.length === 1 ? "this item" : "these items"}. This cannot be undone after the cut-off.</p>}
      </Modal>
      <Drawer open={!!open} onClose={() => setOpen(null)} title={open ? (kind === "check" ? `Check #${open.check_number}` : open.originator_name) : ""} width="max-w-xl">
        {open && <div className="space-y-3"><KV items={[["Account", open.account], ["Amount", <Money key="a" value={open.amount} ccy="USD" />], ["Payee on check", open.payee_name], ["Date", fmtDate(open.exception_date)], ["Status", <StatusBadge key="s" status={open.status} />], ["Decided by", open.decision_by_name], ["Return reason", open.return_reason]] as any} />
          {open.reasons.map((r: any) => <Alert key={r.code} tone="warn">{r.text}</Alert>)}
          {open.final_status && <Alert tone="ok">Final: the bank confirmed this item as {open.final_status}.</Alert>}
          {(open.trail_json ?? []).length > 0 && <div><h3 className="mb-1 text-sm font-semibold">History</h3><ol className="space-y-1 text-sm">{open.trail_json.map((t: any, i: number) => <li key={i}><span className="text-ink-muted">{fmtDateTime(t.at)}</span> <b>{t.step}</b>. {t.detail}{t.ref ? ` (${t.ref})` : ""}</li>)}</ol></div>}
          {open.has_image && <><AuthImage path={`/pp-exceptions/${open.id}/images`} query={{ side: "front" }} alt="Check front" /><AuthImage path={`/pp-exceptions/${open.id}/images`} query={{ side: "back" }} alt="Check back" /></>}</div>}
      </Drawer>
    </div>
  );
}

export function CheckIssues({ manual }: { manual?: boolean }) {
  useScreen(manual ? "check-issue-manual" : "check-issues", manual ? "Manual issue entry" : "Check issues");
  const canIssue = useCan("pospay.issue");
  const nav = useNavigate();
  const [account, setAccount] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [status, setStatus] = useState("");
  const [rows, setRows] = useState([{ check_number: "", amount: "", issue_date: "", payee_name: "" }]);
  const [result, setResult] = useState<any>(null);
  const list = useGet<any>(manual ? null : "/check-issues", { account_id: account || undefined, status: status || undefined, limit: 200 });
  const up = useMut(() => { const f = new FormData(); f.append("file", file!); if (account) f.append("account_id", account); return api.upload("/check-issues/upload", f); }, { onOk: (r) => { setResult(r); setFile(null); } });
  const add = useMut(() => api.post("/check-issues", rows.filter((r) => r.check_number && r.amount).map((r) => ({ ...r, account_id: account }))), { onOk: (r) => { setResult(r); if (!r.errors.length) nav("/positive-pay/issues"); } });
  const voidM = useMut((id: string) => api.post(`/check-issues/${id}/void`), { okMessage: "Check voided" });
  return (
    <div>
      <PageHeader screenId={manual ? "check-issue-manual" : "check-issues"} title={manual ? "Manual issue entry" : "Check issue register"} subtitle="Tell the bank which checks you issued so that anything else is stopped for your decision." actions={!manual && canIssue && <Link className="btn no-underline" to="/positive-pay/issues/new">Enter by hand</Link>} />
      {canIssue && (
        <Card title={manual ? "Checks" : "Upload an issue file"} className="mb-3">
          <div className="mb-3 w-80"><AccountPicker label="Account" value={account} onChange={setAccount} perm="pospay.issue" /></div>
          {manual ? <>
            {rows.map((r, i) => <div key={i} className="mb-2 grid grid-cols-2 items-end gap-2 sm:grid-cols-[8rem_9rem_10rem_1fr_auto]"><TextField label={i === 0 ? "Check number" : "Check number "} inputMode="numeric" value={r.check_number} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, check_number: e.target.value.replace(/\D/g, "") } : x)))} /><AmountField label={i === 0 ? "Amount" : "Amount "} value={r.amount} onChange={(v) => setRows(rows.map((x, j) => (j === i ? { ...x, amount: v } : x)))} /><DateField label={i === 0 ? "Issue date" : "Issue date "} value={r.issue_date} onChange={(v) => setRows(rows.map((x, j) => (j === i ? { ...x, issue_date: v } : x)))} /><TextField label={i === 0 ? "Payee" : "Payee "} value={r.payee_name} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, payee_name: e.target.value } : x)))} /><button className="btn btn-sm mb-1" aria-label={`Remove row ${i + 1}`} onClick={() => setRows(rows.filter((_, j) => j !== i))}>×</button></div>)}
            <div className="flex gap-2"><button className="btn btn-sm" onClick={() => setRows([...rows, { check_number: "", amount: "", issue_date: "", payee_name: "" }])}>Add row</button><button className="btn btn-primary ml-auto" disabled={!account || add.isPending} onClick={() => add.mutate(undefined)}>Save checks</button></div></> : <>
            <FileDrop onFile={setFile} accept=".csv,.txt" label={file ? file.name : "Drop a CSV issue file here"} hint="Columns: account, check number, amount, issue date, payee, void" />
            <button className="btn btn-primary mt-3" disabled={!file || up.isPending} onClick={() => up.mutate(undefined)}>Upload</button></>}
          {result && <div className="mt-3"><Alert tone={result.errors?.length ? "warn" : "ok"} title={`${result.created} registered${result.errors?.length ? `, ${result.errors.length} with problems` : ""}`}>{result.errors?.slice(0, 8).map((e: any, i: number) => <p key={i}>Row {e.row}: {e.message}</p>)}</Alert></div>}
        </Card>)}
      {!manual && <>
        <div className="mb-2 w-48"><SelectField label="Status" value={status} placeholder="Any" onChange={(e) => setStatus(e.target.value)} options={["outstanding", "paid", "void", "stale"]} /></div>
        <DataTable columns={[{ key: "check_number", label: "Check", render: (i: any) => `#${i.check_number}` }, { key: "payee_name", label: "Payee" }, { key: "amount", label: "Amount", align: "right", render: (i: any) => <Money value={i.amount} ccy="USD" /> }, { key: "issue_date", label: "Issued", render: (i: any) => fmtDate(i.issue_date) }, { key: "status", label: "Status", render: (i: any) => <StatusBadge status={i.status} /> }, { key: "source", label: "Source", defaultHidden: true },
          { key: "v", label: "", render: (i: any) => canIssue && i.status === "outstanding" && <button className="btn btn-sm" onClick={() => confirm(`Void check ${i.check_number}?`) && voidM.mutate(i.id)}>Void</button> }]}
          rows={list.data?.items} rowKey={(i: any) => i.id} loading={list.isLoading} error={list.error} total={list.data?.total} columnPicker={false} caption="Issued checks" emptyTitle="No issued checks yet" /></>}
    </div>
  );
}

export function AchFilters() {
  useScreen("ach-filters", "ACH filters");
  const can = useCan("achfilter.edit");
  const list = useGet<any>("/ach-filters");
  const [adding, setAdding] = useState(false);
  const [f, setF] = useState<any>({ account_id: "", mode: "allow_listed", originator_company_id: "", originator_name: "", max_amount: "", expires_at: "" });
  const add = useMut(() => api.post("/ach-filters", { ...f, max_amount: f.max_amount || undefined, expires_at: f.expires_at || undefined, originator_company_id: f.originator_company_id || undefined }), { okMessage: "Filter added", onOk: () => setAdding(false) });
  const del = useMut((id: string) => api.del(`/ach-filters/${id}`), { okMessage: "Filter removed" });
  return (
    <div>
      <PageHeader screenId="ach-filters" title="ACH filters" subtitle="Block or allow ACH debits by originator, amount and type." actions={can && <button className="btn btn-primary" onClick={() => setAdding(true)}>Add filter</button>} />
      <DataTable columns={[{ key: "account", label: "Account" }, { key: "mode", label: "Rule", render: (r: any) => ({ block_all: "Block all debits", allow_all: "Allow all", allow_listed: "Allow listed originator" } as any)[r.mode] }, { key: "originator_name", label: "Originator", render: (r: any) => <span>{r.originator_name ?? r.originator_company_id ?? "—"}{r.source === "PEP+" && <Badge tone="info">Source: PEP+</Badge>}</span> }, { key: "max_amount", label: "Max amount", align: "right", render: (r: any) => (r.max_amount ? <Money value={r.max_amount} ccy="USD" hideCcy /> : "—") }, { key: "expires_at", label: "Expires", render: (r: any) => fmtDate(r.expires_at) }, { key: "d", label: "", render: (r: any) => can && <button className="btn btn-sm" onClick={() => del.mutate(r.id)}>Remove</button> }]}
        rows={list.data?.items} rowKey={(r: any) => r.id} loading={list.isLoading} error={list.error} columnPicker={false} caption="ACH filters" emptyTitle="No filters" />
      <Modal open={adding} onClose={() => setAdding(false)} title="Add ACH filter" footer={<><button className="btn" onClick={() => setAdding(false)}>Cancel</button><button className="btn btn-primary" disabled={!f.account_id || add.isPending} onClick={() => add.mutate(undefined)}>Add</button></>}>
        <div className="grid gap-3"><AccountPicker label="Account" value={f.account_id} onChange={(id) => setF({ ...f, account_id: id })} perm="achfilter.edit" /><SelectField label="Rule" value={f.mode} onChange={(e) => setF({ ...f, mode: e.target.value })} options={[{ value: "allow_listed", label: "Allow a listed originator" }, { value: "block_all", label: "Block all debits" }, { value: "allow_all", label: "Allow all debits" }]} />
          {f.mode === "allow_listed" && <><TextField label="Originator ACH company ID" value={f.originator_company_id} onChange={(e) => setF({ ...f, originator_company_id: e.target.value })} /><TextField label="Originator name" value={f.originator_name} onChange={(e) => setF({ ...f, originator_name: e.target.value })} /><AmountField label="Maximum amount" value={f.max_amount} onChange={(v) => setF({ ...f, max_amount: v })} /><DateField label="Expires" value={f.expires_at} onChange={(v) => setF({ ...f, expires_at: v })} /></>}</div>
      </Modal>
    </div>
  );
}

export function PpDecisions({ report }: { report?: boolean }) {
  useScreen(report ? "pp-reports" : "pp-decisions", report ? "Positive pay reports" : "Decision history");
  const [type, setType] = useState(report ? "outstanding" : "decisions");
  const [account, setAccount] = useState("");
  const q = useGet<any>(`/pp-reports/${type}`, { account_id: account || undefined });
  const fmt = (c: string, v: any) => (c === "amount" ? <Money value={v} ccy="USD" hideCcy /> : c.endsWith("_at") ? fmtDateTime(v) : c.endsWith("date") ? fmtDate(v) : v == null ? "—" : String(v));
  return (
    <div>
      <PageHeader screenId={report ? "pp-reports" : "pp-decisions"} title={report ? "Positive pay reports" : "Decision history"} subtitle={report ? "Issued, outstanding, paid and stale checks." : "Who decided what, and when."} />
      <div className="card mb-3 flex flex-wrap items-end gap-3 p-3">{report && <SelectField label="Report" className="w-56" value={type} onChange={(e) => setType(e.target.value)} options={[{ value: "issued", label: "Issued items" }, { value: "outstanding", label: "Outstanding checks" }, { value: "paid", label: "Paid checks" }, { value: "stale", label: "Stale checks" }]} />}<div className="w-72"><AccountPicker label="Account" value={account} onChange={setAccount} /></div>{q.data?.totals && <span className="pb-2 text-sm text-ink-soft">{q.data.totals.count} items{q.data.totals.amount ? `, ${q.data.totals.amount}` : ""}</span>}</div>
      <DataTable columns={(q.data?.columns ?? []).map((c: string) => ({ key: c, label: c.replace(/_/g, " ").replace(/^\w/, (x) => x.toUpperCase()), align: c === "amount" ? "right" : "left", render: (r: any) => fmt(c, r[c]) }))} rows={q.data?.items} rowKey={(r: any) => JSON.stringify(r)} loading={q.isLoading} error={q.error} storageKey={`pp-${type}`} caption="Report" emptyTitle="Nothing to show" maxHeight="65vh" />
    </div>
  );
}

export const _f = { Modal };
