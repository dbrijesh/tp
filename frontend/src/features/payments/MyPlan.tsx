import { useState } from "react";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { Alert, Badge, Card, PageHeader } from "@/components/ui/Layout";

/** SAM-267..269: compare plans, see this month's bill and how it was worked out, and change plan. Upgrades start now with proration; downgrades start next month. */
export function MyPlan() {
  useScreen("my-plan", "Service plan");
  const cmp = useGet<any>("/pricing/plans");
  const mine = useGet<any>("/pricing/my-plan");
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const done = (r: any) => { setMsg({ tone: "ok", text: r.status === "applied" ? `You are now on ${r.to}. The extra charge this month is ${r.proration.net} USD.` : r.status === "scheduled" ? `The move to ${r.to} starts on ${r.effective_date}. You keep your current products until then.` : "Cancelled." }); cmp.refetch(); mine.refetch(); };
  const change = (plan: string) => api.post("/pricing/my-plan/change", { plan }).then(done).catch((e) => setMsg({ tone: "bad", text: e.message }));
  const m = mine.data;
  return (
    <div>
      <PageHeader screenId="my-plan" title="Service plan" subtitle="What your plan includes, what this month costs and how it was worked out." />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      {m?.scheduled && <Alert tone="info" title="Change scheduled">You move to {m.scheduled.to} on {m.scheduled.effective_date}.{m.scheduled.products_lost.length ? ` You will lose: ${m.scheduled.products_lost.join(", ")}.` : ""} <button className="underline" onClick={() => api.post("/pricing/my-plan/cancel", {}).then(done)}>Cancel the change</button></Alert>}
      <div className="grid gap-3 md:grid-cols-3">
        {cmp.data?.plans?.map((p: any) => (
          <Card key={p.key} title={p.name}>
            <p className="text-2xl font-semibold">{p.monthly_fee} <span className="text-sm text-ink-muted">{p.currency} a month</span></p>
            <p className="text-xs text-ink-muted mt-1">{p.products.length} products: {p.products.map((x: any) => x.code).join(", ")}</p>
            <div className="mt-3">{p.key === cmp.data.current ? <Badge tone="ok">Your plan</Badge> : <button className="btn btn-secondary" onClick={() => change(p.key)}>Move to {p.name}</button>}</div>
          </Card>
        ))}
      </div>
      {m && (
        <Card title={`This month on ${m.plan_name}: ${m.total} ${m.currency}`}>
          <DataTable caption="How the month was worked out" rows={m.lines} rowKey={(r: any) => r.item} emptyTitle="No charges"
            columns={[{ key: "item", label: "Item" }, { key: "qty", label: "Used" }, { key: "included", label: "Included" }, { key: "how", label: "How" }, { key: "amount", label: "Amount" }]} />
        </Card>
      )}
    </div>
  );
}
