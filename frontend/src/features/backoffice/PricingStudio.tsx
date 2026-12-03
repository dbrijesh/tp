import { useState } from "react";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { Alert, Badge, Card, PageHeader } from "@/components/ui/Layout";
import { useCan } from "@/lib/store";

/** SAM-263..274: price lists and product lifecycle through maker and checker, a fee simulation, and usage. */
export function PricingStudio() {
  useScreen("sam-pricing", "Pricing studio");
  const canEdit = useCan("bo.pricing.edit"), canApprove = useCan("bo.pricing.approve");
  const plans = useGet<any>("/sam/pricing/plans");
  const life = useGet<any>("/sam/pricing/lifecycle");
  const usage = useGet<any>("/sam/pricing/usage");
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [text, setText] = useState("");
  const [sim, setSim] = useState<any>(null);
  const refresh = () => { plans.refetch(); life.refetch(); usage.refetch(); };
  const act = (p: Promise<any>, ok: string) => p.then(() => { setMsg({ tone: "ok", text: ok }); refresh(); }).catch((e) => setMsg({ tone: "bad", text: e.message }));
  const parse = () => { try { return JSON.parse(text); } catch { setMsg({ tone: "bad", text: "That is not valid JSON. Use Copy to editor on a plan first." }); return null; } };
  const flow = (base: string, key: string, v: any) => (
    <>
      {canEdit && v?.state === "draft" && <button className="underline" onClick={() => act(api.post(`${base}/${key}/${v.n}/submit`, {}), "Sent for review.")}>Send for review</button>}
      {canApprove && v?.state === "in_review" && <button className="underline" onClick={() => act(api.post(`${base}/${key}/${v.n}/approve`, {}), "Approved.")}>Approve</button>}
      {canApprove && v?.state === "approved" && <button className="underline" onClick={() => act(api.post(`${base}/${key}/${v.n}/activate`, {}), "Active.")}>Activate</button>}
    </>
  );
  return (
    <div>
      <PageHeader screenId="sam-pricing" title="Pricing studio" subtitle="Plans, fees and product life. A second person approves every change, and you can see what it does to revenue first."
        actions={canEdit ? <button className="btn btn-secondary" onClick={() => act(api.post("/sam/pricing/usage/rebuild", {}), "Usage recounted.")}>Recount usage</button> : undefined} />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      <Card title="Price lists">
        <DataTable caption="Price lists" rows={plans.data?.items} rowKey={(r: any) => r.key} loading={plans.isLoading} emptyTitle="No plans"
          columns={[{ key: "name", label: "Plan" }, { key: "monthly_fee", label: "Monthly fee" }, { key: "products", label: "Products", render: (r: any) => r.products.length }, { key: "fees", label: "Usage fees", render: (r: any) => r.fees.map((f: any) => f.metric.replace("payments_", "")).join(", ") },
            { key: "versions", label: "Versions", render: (r: any) => r.versions.map((v: any) => `v${v.n} ${v.state.replace("_", " ")}`).join("; ") || "seed" },
            { key: "a", label: "", render: (r: any) => <span className="flex gap-2"><button className="underline" onClick={() => setText(JSON.stringify({ ...r, versions: undefined, seed: undefined }, null, 2))}>Copy to editor</button>{flow("/sam/pricing/plans", r.key, r.versions[0])}</span> }]} />
      </Card>
      <Card title="Edit a price list">
        <textarea className="input w-full font-mono text-xs" rows={12} aria-label="Plan as JSON" value={text} onChange={(e) => setText(e.target.value)} />
        <div className="mt-2 flex gap-2">
          <button className="btn btn-secondary" onClick={() => { const p = parse(); if (p) api.post("/sam/pricing/simulate", { plan: p }).then(setSim).catch((e) => setMsg({ tone: "bad", text: e.message })); }}>Simulate revenue</button>
          {canEdit && <button className="btn btn-primary" onClick={() => { const p = parse(); if (p) act(api.post("/sam/pricing/plans", { plan: p, comment: "Edited in SAM" }), "Draft saved."); }}>Save as draft</button>}
        </div>
        {sim && <Alert tone="info" title="Simulation">{sim.companies} companies on {sim.plan} for {sim.period}: monthly revenue goes from {sim.now_total} to {sim.proposed_total} USD ({sim.change_total}, {sim.pct}%).</Alert>}
      </Card>
      <Card title="Product lifecycle">
        <DataTable caption="Product lifecycle" rows={life.data?.items} rowKey={(r: any) => r.code} emptyTitle="No products"
          columns={[{ key: "name", label: "Product" }, { key: "category", label: "Category" }, { key: "state", label: "State", render: (r: any) => <Badge tone={r.state === "active" ? "ok" : r.state === "retired" ? "bad" : "warn"}>{r.state}</Badge> },
            { key: "a", label: "Move to", render: (r: any) => <span className="flex gap-2">{canEdit && r.next.map((n: string) => <button key={n} className="underline" onClick={() => act(api.post("/sam/pricing/lifecycle", { code: r.code, state: n }), `Draft to ${n} saved.`)}>{n}</button>)}{flow("/sam/pricing/lifecycle", r.code, r.versions[0])}</span> }]} />
      </Card>
      <Card title={`Usage ${usage.data?.period || ""}`}>
        <DataTable caption="Usage by metric" rows={usage.data?.items} rowKey={(r: any) => r.metric} emptyTitle="Nothing counted yet" columns={[{ key: "metric", label: "Metric" }, { key: "companies", label: "Companies" }, { key: "qty", label: "Units" }]} />
      </Card>
    </div>
  );
}
