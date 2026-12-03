import { useState } from "react";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { Alert, Card, PageHeader } from "@/components/ui/Layout";

/** SAM-231, 238: five prebuilt dashboards from the semantic layer, with the time they were read. No model is called. */
export function BankDashboards() {
  useScreen("sam-dashboards", "Bank dashboards");
  const list = useGet<any>("/sam/analytics/dashboards");
  const [id, setId] = useState("adoption");
  const d = useGet<any>(`/sam/analytics/dashboards/${id}`);
  return (
    <div>
      <PageHeader screenId="sam-dashboards" title="Bank dashboards" subtitle="Adoption, payment volumes, fee revenue, exceptions and returns, for your own portfolio of clients." />
      <div className="mb-3 flex flex-wrap gap-2" role="tablist">
        {list.data?.items?.map((x: any) => <button key={x.id} role="tab" aria-selected={id === x.id} className={`btn btn-sm ${id === x.id ? "btn-primary" : "btn-secondary"}`} onClick={() => setId(x.id)}>{x.name}</button>)}
      </div>
      {d.data && <p className="mb-2 text-xs text-ink-muted">{d.data.description} As of {d.data.as_of}. Sources: {d.data.sources.join(", ")}.</p>}
      <div className="grid gap-3 lg:grid-cols-2">
        {d.data?.tiles?.map((t: any) => (
          <Card key={t.id} title={t.title}>
            {t.error ? <Alert tone="warn">{t.error}</Alert> : (
              <DataTable caption={t.title} rows={t.rows.map((r: any, i: number) => ({ ...r, _k: i }))} rowKey={(r: any) => String(r._k)} emptyTitle="Nothing in this period" columns={t.columns.map((c: any) => ({ key: c.name, label: c.label }))} />
            )}
            {t.description && <p className="mt-1 text-xs text-ink-muted">{t.description}</p>}
          </Card>
        ))}
      </div>
    </div>
  );
}

/** SAM-233..236: SQL on masked, scoped views only. Every query is recorded; sensitive views need a reason. */
export function SqlSandbox() {
  useScreen("sam-sandbox", "SQL sandbox");
  const views = useGet<any>("/sam/sandbox/views");
  const hist = useGet<any>("/sam/sandbox/history");
  const [sql, setSql] = useState("SELECT segment, COUNT(*) AS clients FROM sbx_companies GROUP BY segment");
  const [reason, setReason] = useState("");
  const [res, setRes] = useState<any>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const run = () => { setMsg(null); api.post("/sam/sandbox/query", { sql, reason: reason || null }).then((r) => { setRes(r); hist.refetch(); }).catch((e) => { setRes(null); setMsg(e.message); hist.refetch(); }); };
  return (
    <div>
      <PageHeader screenId="sam-sandbox" title="SQL sandbox" subtitle="Read-only SQL on masked views. You only see clients in your portfolio. For full values use Account Research." />
      {msg && <Alert tone="bad">{msg}</Alert>}
      <Card title="Views">
        <ul className="text-sm space-y-1">{views.data?.items?.map((v: any) => <li key={v.view}><b>{v.view}</b>{v.sensitive ? " (needs a reason)" : ""}: {v.about} <span className="text-ink-muted">{v.columns.join(", ")}</span></li>)}</ul>
        <p className="mt-1 text-xs text-ink-muted">Screen limit {views.data?.limits?.screen_rows} rows, {views.data?.limits?.timeout_seconds} seconds.</p>
      </Card>
      <Card title="Query">
        <textarea className="input w-full font-mono text-xs" rows={6} aria-label="SQL" value={sql} onChange={(e) => setSql(e.target.value)} />
        <input className="input mt-2 w-full" aria-label="Reason" placeholder="Why you need this (required for accounts, payments and users)" value={reason} onChange={(e) => setReason(e.target.value)} />
        <div className="mt-2 flex gap-2"><button className="btn btn-primary" onClick={run}>Run</button></div>
        {res && (
          <div className="mt-3">
            <p className="text-xs text-ink-muted">{res.rows.length} rows in {res.ms} ms{res.truncated ? ". More rows exist; narrow the query or export it." : "."} {res.note}</p>
            <DataTable caption="Query result" rows={res.rows.map((r: any[], n: number) => ({ ...Object.fromEntries(r.map((v, i) => [res.columns[i], v])), _k: n }))} rowKey={(r: any) => String(r._k)} emptyTitle="No rows" columns={res.columns.map((c: string) => ({ key: c, label: c }))} />
          </div>
        )}
      </Card>
      <Card title="Your recent queries">
        <ul className="text-xs space-y-1">{hist.data?.items?.slice(0, 8).map((h: any) => <li key={h.id}><code>{h.sql.slice(0, 90)}</code> · {h.status} · {h.rows} rows</li>)}</ul>
      </Card>
    </div>
  );
}
