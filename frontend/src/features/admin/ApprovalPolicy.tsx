import { useState } from "react";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { Alert, Badge, Card, PageHeader } from "@/components/ui/Layout";

const START = JSON.stringify({ combine: "strictest", rules: [{ id: "big_ach", priority: 10, when: { all: [{ fact: "iso_family", op: "eq", value: "ach" }, { fact: "amount_base", op: "gte", value: 500000 }] }, then: { decision: "require_approval", obligations: [{ type: "approvals", count: 2 }], reason: "Large ACH." } }], default: { decision: "allow" } }, null, 2);
const TESTS = JSON.stringify([{ name: "large ACH", given: { iso_family: "ach", amount_base: 600000 }, expect: { decision: "require_approval", matched_rule: "big_ach" } }, { name: "small ACH", given: { iso_family: "ach", amount_base: 10 }, expect: { decision: "allow" } }], null, 2);

/** ENT-38: the bank's approval policies are shown for reference; the company can add stricter rules of its own, check them with tests, and see what they would have done to the last 90 days. */
export function ApprovalPolicy() {
  useScreen("approval-policy", "Approval policy");
  const cur = useGet<any>("/approval-policy");
  const [body, setBody] = useState("");
  const [tests, setTests] = useState("");
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [sim, setSim] = useState<any>(null);
  const parse = (t: string, what: string) => { try { return JSON.parse(t); } catch { setMsg({ tone: "bad", text: `The ${what} are not valid JSON.` }); return null; } };
  const shown = body || (cur.data?.policy ? JSON.stringify(cur.data.policy.body, null, 2) : START);
  const shownTests = tests || (cur.data?.policy ? JSON.stringify(cur.data.policy.tests, null, 2) : TESTS);
  const run = (path: string, then: (r: any) => void) => { const b = parse(shown, "rules"), t = parse(shownTests, "tests"); if (b && t) (path === "simulate" ? api.post("/approval-policy/simulate", { body: b }) : path === "test" ? api.post("/approval-policy/test", { body: b, tests: t }) : api.put("/approval-policy", { body: b, tests: t })).then(then).catch((e) => setMsg({ tone: "bad", text: e.message })); };
  return (
    <div>
      <PageHeader screenId="approval-policy" title="Approval policy" subtitle="Add your own stricter rules on top of the bank's. Yours can ask for more approvers, a role, a step-up or a callback. They cannot ask for less." />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      <Card title="The bank's policies">
        <ul className="text-sm space-y-1">{cur.data?.bank_policies?.map((p: any) => <li key={p.key}><b>{p.name}</b>: {p.description}</li>)}</ul>
        <p className="mt-2 text-xs text-ink-muted">Bank policies apply to your company {cur.data?.overlay_on ? <Badge tone="ok">now</Badge> : <Badge>when your bank switches them on</Badge>}. Up to {cur.data?.bounds?.max_approvers} approvers.</p>
      </Card>
      <Card title="Your policy">
        <label className="text-sm">Rules<textarea className="input w-full font-mono text-xs" rows={12} value={shown} onChange={(e) => setBody(e.target.value)} /></label>
        <label className="text-sm">Tests<textarea className="input w-full font-mono text-xs" rows={8} value={shownTests} onChange={(e) => setTests(e.target.value)} /></label>
        <div className="mt-2 flex gap-2">
          <button className="btn btn-secondary" onClick={() => run("test", (r) => setMsg(r.problems.length ? { tone: "bad", text: r.problems[0] } : { tone: "ok", text: `All ${r.results.length} tests passed.` }))}>Run tests</button>
          <button className="btn btn-secondary" onClick={() => run("simulate", setSim)}>What would have happened</button>
          <button className="btn btn-primary" onClick={() => run("save", (r) => { setMsg({ tone: "ok", text: `Saved as version ${r.version}.` }); cur.refetch(); })}>Save</button>
        </div>
        {sim && <Alert tone="info" title="Last 90 days">{sim.payments} payments: {Object.entries(sim.decisions).map(([k, v]) => `${v} ${k.replace("_", " ")}`).join(", ")}.</Alert>}
      </Card>
    </div>
  );
}
