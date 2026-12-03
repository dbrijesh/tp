import { Eye, FileText } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { LineArea } from "@/components/ui/Charts";
import { DataTable } from "@/components/ui/DataTable";
import { SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, ErrorState, KV, PageHeader, Skeleton, StatusBadge, Tabs } from "@/components/ui/Layout";
import { Money } from "@/components/ui/Money";
import { Modal } from "@/components/ui/Overlay";
import { fmtMoney } from "@/lib/money";
import { fmtDate, fmtDateTime } from "@/lib/dates";
import { toast, useCan } from "@/lib/store";

export default function AccountDetail() {
  const { id = "" } = useParams();
  const [sp, setSp] = useSearchParams();
  const nav = useNavigate();
  const tab = sp.get("tab") ?? "overview";
  const a = useGet<any>(`/accounts/${id}`);
  useScreen("account-detail", a.data ? a.data.nickname : "Account");
  const bal = useGet<any>(`/accounts/${id}/balances`);
  const [preset, setPreset] = useState("last_90_days");
  const hist = useGet<any>(tab === "history" ? `/accounts/${id}/balance-history` : null, { preset });
  const [mode, setMode] = useState<"current" | "prior">("current");
  const day = useGet<any>(tab === "activity" ? `/accounts/${id}/day-report` : null, { mode });
  const users = useGet<any>(tab === "users" ? `/accounts/${id}/users` : null);
  const stmts = useGet<any>(tab === "statements" ? `/accounts/${id}/statements` : null);
  const canReveal = useCan("accounts.reveal_number");
  const [revealed, setRevealed] = useState<any>(null);
  const [rename, setRename] = useState(false);
  const [nick, setNick] = useState("");
  const reveal = useMut(() => api.post(`/accounts/${id}/reveal-number`), { onOk: (d) => setRevealed(d), invalidate: [] });
  const doRename = useMut((scope: string) => api.patch(`/accounts/${id}/nickname`, { nickname: nick, scope }), { okMessage: "Renamed", onOk: () => setRename(false) });
  if (a.isLoading) return <Skeleton rows={6} />;
  if (a.error) return <ErrorState error={a.error} />;
  const d = a.data;
  const perms = d.permissions ?? {};
  const openLetter = async () => { try { const u = await api.blobUrl(`/accounts/${id}/verification-letter`); window.open(u, "_blank"); } catch (e: any) { toast("err", e.message); } };
  return (
    <div>
      <PageHeader screenId="account-detail" title={d.nickname} subtitle={`${d.subtype_label} · ${d.number_masked} · ${d.bank_name ?? ""}`} back={{ to: "/accounts", label: "Accounts" }}
        actions={<>
          {perms.pay_from && <Link className="btn btn-primary no-underline" to={`/payments/new?from=${id}`}>Pay from here</Link>}
          {perms.transfer_from && <Link className="btn no-underline" to={`/transfers/new?from=${id}`}>Transfer</Link>}
          <Link className="btn no-underline" to={`/transactions?f=${encodeURIComponent(JSON.stringify({ account_ids: [id] }))}`}>All transactions</Link>
          {perms.decision && d.pospay_open > 0 && <Link className="btn btn-danger no-underline" to="/positive-pay/exceptions">{d.pospay_open} to decide</Link>}
        </>} />
      <div className="mb-3 flex flex-wrap items-center gap-2"><StatusBadge status={d.status} />{d.cda && <Badge tone="info">Controlled disbursement</Badge>}{d.overdrawn && <Badge tone="bad">Overdrawn</Badge>}{d.below_target && <Badge tone="warn">Below target</Badge>}{(d.services ?? []).map((s: string) => <Badge key={s}>{s.replace(/_/g, " ")}</Badge>)}</div>
      <Tabs tabs={[{ key: "overview", label: "Overview" }, { key: "balances", label: "All balances" }, { key: "activity", label: "Day report" }, { key: "history", label: "Balance history" }, { key: "statements", label: "Statements" }, { key: "users", label: "Who has access" }]} value={tab} onChange={(k) => setSp({ tab: k })} />
      {tab === "overview" && (
        <div className="grid gap-3 lg:grid-cols-3">
          <Card title="Balances" className="lg:col-span-1">
            <p className="text-3xl font-semibold tabular-nums"><Money value={d.balances?.current_available} ccy={d.currency} /></p><p className="mb-3 text-xs text-ink-muted">Available · as of {fmtDateTime(d.as_of)} · {d.source}</p>
            <KV items={[["Current ledger", <Money key="l" value={d.balances?.current_ledger} ccy={d.currency} />], ["Prior-day close", <Money key="c" value={d.balances?.closing_ledger} ccy={d.currency} />], ["Collected", <Money key="co" value={d.balances?.collected} ccy={d.currency} />], ["Float", <Money key="f" value={d.balances?.total_float} ccy={d.currency} />], ["Holds", <Money key="h" value={d.balances?.hold_amount} ccy={d.currency} />]] as any} />
          </Card>
          <Card title="Account" className="lg:col-span-2">
            <KV items={[["Legal entity", d.legal_entity], ["Number", <span key="n" className="inline-flex items-center gap-2"><span className="font-mono">{revealed?.account_number ?? d.number_masked}</span>{canReveal && !revealed && <button className="btn btn-sm" onClick={() => reveal.mutate(undefined)}><Eye size={12} aria-hidden /> Reveal</button>}</span>],
              ["Routing (ABA)", revealed?.routing_number ?? "Hidden until revealed"], ["IBAN", revealed?.iban ?? d.iban_masked ?? "n/a"], ["SWIFT/BIC", d.bic ?? "n/a"], ["Currency", d.currency], ["Country", d.country], ["Opened", fmtDate(d.opened_at)], ["Last activity", fmtDate(d.last_activity_date)],
              ["Interest", d.interest_bearing ? `${d.interest_rate}%` : "Not interest-bearing"], ["Overdraft limit", fmtMoney(d.overdraft_limit, d.currency)], ["Target balance", d.target_balance ? fmtMoney(d.target_balance, d.currency) : "None"]] as any} />
            <div className="mt-3 flex flex-wrap gap-2"><button className="btn" onClick={() => { setNick(d.nickname); setRename(true); }}>Rename</button>{useCan("accounts.letter") && <button className="btn" onClick={openLetter}><FileText size={14} aria-hidden /> Verification letter</button>}</div>
          </Card>
        </div>
      )}
      {tab === "balances" && <DataTable columns={[{ key: "label", label: "Balance" }, { key: "bai_code", label: "BAI2" }, { key: "amount", label: "Amount", align: "right", render: (r: any) => <Money value={r.amount} ccy={r.currency} hideCcy /> }, { key: "description", label: "Meaning", className: "text-ink-soft" }]}
        rows={bal.data?.items} rowKey={(r: any) => r.key} loading={bal.isLoading} columnPicker={false} caption="All balance types" />}
      {tab === "activity" && (
        <Card title={day.data ? `${mode === "current" ? "Current day" : "Prior day"} · ${day.data.business_date}` : "Day report"} actions={<SelectField label="" aria-label="Day" value={mode} onChange={(e) => setMode(e.target.value as any)} options={[{ value: "current", label: "Current day (intraday)" }, { value: "prior", label: "Prior day (final)" }]} />}>
          {day.data && <DataTable columns={[{ key: "posted_at", label: "Time", render: (t: any) => fmtDateTime(t.posted_at) }, { key: "description", label: "Description" }, { key: "status", label: "Status", render: (t: any) => <StatusBadge status={t.status} /> }, { key: "amount", label: "Amount", align: "right", render: (t: any) => <Money value={t.amount} ccy={t.currency} dc={t.dc} /> }]}
            rows={day.data.transactions} rowKey={(t: any) => t.id} onRowClick={(t: any) => nav(`/transactions/${t.id}`)} columnPicker={false} caption="Day report" emptyTitle="No activity yet today" maxHeight="55vh" />}
        </Card>
      )}
      {tab === "history" && (
        <Card title="Closing ledger balance" actions={<SelectField label="" aria-label="Period" value={preset} onChange={(e) => setPreset(e.target.value)} options={[["last_30_days", "30 days"], ["last_90_days", "90 days"], ["last_12_months", "12 months"], ["last_3_years", "3 years"], ["last_7_years", "7 years"]].map(([value, label]) => ({ value, label }))} />}>
          <LineArea area data={(hist.data?.points ?? []).map((p: any) => ({ date: p.date, Balance: Number(p.amount) }))} x="date" series={[{ key: "Balance", label: "Ledger" }]} height={280} />
          <p className="mt-2 text-xs text-ink-muted">{hist.data?.count ?? 0} daily points. Up to seven years are kept.</p>
        </Card>
      )}
      {tab === "statements" && <DataTable columns={[{ key: "period", label: "Period", render: (s: any) => `${fmtDate(s.period_start)} to ${fmtDate(s.period_end)}` }, { key: "kind", label: "Type" }, { key: "dl", label: "", render: (s: any) => <button className="btn btn-sm" onClick={() => api.download(`/statements/${s.id}/pdf`, `statement-${s.period_end}.pdf`).catch((e) => toast("err", e.message))}>Download</button> }]}
        rows={stmts.data?.items} rowKey={(s: any) => s.id} loading={stmts.isLoading} columnPicker={false} caption="Statements" emptyTitle="No statements" />}
      {tab === "users" && (users.error ? <Alert tone="warn" title="Not available">You need user administration access to see who can use this account.</Alert> :
        <DataTable columns={[{ key: "display_name", label: "User", render: (u: any) => `${u.display_name} (${u.login_id})` }, ...[["view", "View"], ["transfer_from", "Transfer from"], ["pay_from", "Pay from"], ["decision", "Decide exceptions"]].map(([k, l]) => ({ key: k, label: l, render: (u: any) => (u[k] ? "Yes" : "—") }))]}
          rows={users.data?.items} rowKey={(u: any) => u.id} loading={users.isLoading} columnPicker={false} caption="Users with authority on this account" />)}
      <Modal open={rename} onClose={() => setRename(false)} title="Rename account" size="sm" footer={<><button className="btn" onClick={() => setRename(false)}>Cancel</button><button className="btn" disabled={!nick.trim()} onClick={() => doRename.mutate("user")}>Only for me</button>{useCan("accounts.manage") && <button className="btn btn-primary" disabled={!nick.trim()} onClick={() => doRename.mutate("company")}>For everyone</button>}</>}>
        <TextField label="Nickname" value={nick} onChange={(e) => setNick(e.target.value)} />
      </Modal>
    </div>
  );
}
