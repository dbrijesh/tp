import { useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { Sparkles } from "lucide-react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, PageHeader } from "@/components/ui/Layout";
import { fmtDateTime } from "@/lib/dates";
import { useCan } from "@/lib/store";

const word = (s: string) => s.replace(/_/g, " ");
const TONE: Record<string, "ok" | "bad" | "warn"> = { passed: "ok", failed: "bad", not_checked: "warn" };

/** SAM-209..216: ask why a user cannot do something, explore rights as of any day, export a signed review, and see one work queue. */
export function Support() {
  useScreen("sam-support", "Support desk");
  const [q, setQ] = useState("Why can't Sam Ellis approve a wire?");
  const [company, setCompany] = useState("northwind");
  const [ans, setAns] = useState<any>(null);
  const [err, setErr] = useState("");
  const [uid, setUid] = useState("");
  const [asOf, setAsOf] = useState("");
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const canExplorer = useCan("bo.support.explorer"), canExplain = useCan("bo.support.explain");
  const rights = useGet<any>(uid ? `/sam/support/explorer/user/${uid}` : null, asOf ? { as_of: asOf } : undefined);
  const queue = useGet<any>("/sam/support/queue");
  const reviews = useGet<any>(canExplorer ? "/sam/support/reviews" : null);
  const gaps = useGet<any>(canExplain ? "/sam/support/gaps" : null);
  const ask = () => { setErr(""); setAns(null); api.post(`/agents/AGT-29/run`, { text: q, context: { company } }).then(setAns).catch((e) => setErr(e.message)); };
  const exportReview = useMut(async () => api.post("/sam/support/reviews", { company_id: ans?.data?.trace?.user?.company_id || rights.data?.user?.company_id }), { invalidate: ["/sam/support/reviews"], onSuccess: () => setMsg({ tone: "ok", text: "Review exported and signed." }), onError: (e: any) => setMsg({ tone: "bad", text: e.message }) } as any);
  const accept = (id: string) => api.post(`/agents/proposals/${id}/accept`, {}).then(() => setMsg({ tone: "ok", text: "Draft change created for the client's administrators. Nothing has changed yet." })).catch((e) => setMsg({ tone: "bad", text: e.message }));
  const trace = ans?.data?.trace;
  return (
    <div>
      <PageHeader screenId="sam-support" title="Support desk" subtitle="Ask why a client user cannot do something, see their rights on any day, and work one queue." />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      {canExplain && (
        <Card title="Ask why">
          <div className="grid gap-2 md:grid-cols-4">
            <div className="md:col-span-3"><TextField label="Question" value={q} onChange={(e) => setQ(e.target.value)} /></div>
            <TextField label="Company code" value={company} onChange={(e) => setCompany(e.target.value)} />
          </div>
          <button className="btn btn-primary mt-2" onClick={ask}>Ask</button>
          {err && <Alert tone="bad">{err}</Alert>}
          {ans && !trace && <Alert tone="info">{ans.answer}</Alert>}
          {trace && (
            <div className="mt-3">
              <p className="font-medium">{trace.summary}</p>
              <ul className="mt-2 space-y-1 text-sm">{trace.checks.map((c: any, i: number) => <li key={i}><Badge tone={TONE[c.result]}>{word(c.result)}</Badge> <b>{c.name}.</b> {c.detail}</li>)}</ul>
              {trace.fix && <Alert tone="info">Smallest change: {trace.fix.smallest_change} Who can make it: {trace.fix.who_can_change}</Alert>}
              {ans.proposals?.map((p: any) => <button key={p.id} className="btn btn-secondary mt-2" onClick={() => accept(p.id)}>Draft this change for the client</button>)}
              <button className="btn btn-ghost mt-2" onClick={() => { setUid(trace.user.id); }}>Open this user in the explorer</button>
            </div>
          )}
        </Card>
      )}
      {canExplorer && (
        <Card title="Entitlement explorer">
          <div className="flex flex-wrap items-end gap-2"><TextField label="Show rights as of (optional, YYYY-MM-DD)" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
            {uid && <button className="btn btn-secondary" onClick={() => exportReview.mutate(undefined as any)}>Export signed review for this company</button>}</div>
          {!uid && <p className="mt-2 text-sm text-ink-muted">Ask a question above and open the user here.</p>}
          {rights.data && (
            <DataTable caption={`Rights of ${rights.data.user.name} as of ${rights.data.as_of}`} rows={rights.data.items} rowKey={(r: any, i?: number) => `${r.permission}-${r.source}-${r.grant_id || i}`} emptyTitle="No rights"
              columns={[{ key: "permission", label: "Permission" }, { key: "effect", label: "Effect", render: (r: any) => <Badge tone={r.effect === "deny" ? "bad" : "ok"}>{r.effect}</Badge> }, { key: "source", label: "From" }, { key: "detail", label: "Detail" }]} />
          )}
          {rights.data?.role_note && <p className="text-xs text-ink-muted">{rights.data.role_note}</p>}
          <DataTable caption="Signed access reviews" rows={reviews.data?.items} rowKey={(r: any) => r.id} emptyTitle="No reviews yet"
            columns={[{ key: "created_at", label: "Made", render: (r: any) => fmtDateTime(r.created_at) }, { key: "scope", label: "Company", render: (r: any) => r.scope.company }, { key: "as_of", label: "As of" }, { key: "rows", label: "Rows" }, { key: "hash", label: "Hash", render: (r: any) => r.hash.slice(0, 12) },
              { key: "dl", label: "", render: (r: any) => <span className="flex gap-2"><a className="underline" href={`/api/v1/sam/support/reviews/${r.id}/download?format=csv`}>CSV</a><a className="underline" href={`/api/v1/sam/support/reviews/${r.id}/download?format=pdf`}>PDF</a></span> }]} />
        </Card>
      )}
      <Card title="Work queue">
        <DataTable caption="Unified work queue" rows={queue.data?.items} rowKey={(r: any) => `${r.kind}-${r.id}`} loading={queue.isLoading} emptyTitle="Nothing waiting"
          columns={[{ key: "kind", label: "Type", render: (r: any) => <Badge>{word(r.kind)}</Badge> }, { key: "title", label: "What" }, { key: "status", label: "Status" }, { key: "at", label: "Since", render: (r: any) => fmtDateTime(r.at) }]} />
      </Card>
      {gaps.data?.items?.length > 0 && (
        <Card title="Questions we could not answer this week">
          <ul className="text-sm">{gaps.data.items.map((g: any) => <li key={g.topic}><b>{g.topic}</b> ({g.count}): suggested article "{g.suggested_article}". Example: {g.samples[0]}</li>)}</ul>
        </Card>
      )}
    </div>
  );
}

/** SAM-307..316: the copilot page. Search, explain and summarise with the evidence shown, and a log of what the person did with each answer. */
export function Copilot() {
  useScreen("sam-copilot", "Admin copilot");
  const loc = useLocation();
  const start = new URLSearchParams(loc.search).get("q") || "";
  const [q, setQ] = useState(start);
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState("");
  const canGov = useCan("bo.copilot.govern");
  const recs = useGet<any>("/sam/copilot/recommendations");
  const gov = useGet<any>(canGov ? "/sam/copilot/model-governance" : null);
  const ask = (text = q) => { if (!text.trim()) return; setErr(""); setRes(null); api.post("/agents/AGT-28/run", { text, context: { screen: { id: loc.pathname } } }).then((r) => { setRes(r); recs.refetch(); }).catch((e) => setErr(e.message)); };
  useEffect(() => { if (start) ask(start); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const decide = (id: string, decision: string) => api.post(`/sam/copilot/recommendations/${id}/decision`, { decision }).then(() => recs.refetch()).catch((e) => setErr(e.message));
  return (
    <div>
      <PageHeader screenId="sam-copilot" title="Admin copilot" subtitle="Ask in plain words. It searches, explains and summarises with your own rights, and shows what it used." />
      <Card title="Ask">
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); ask(); }}><div className="grow"><TextField label="Ask" value={q} onChange={(e) => setQ(e.target.value)} /></div><button className="btn btn-primary self-end" type="submit">Ask</button></form>
        {err && <Alert tone="bad">{err}</Alert>}
        {res && (
          <div className="mt-3">
            <p>{res.answer}</p>
            {res.data?.reasoning && <ol className="mt-2 list-decimal pl-5 text-sm text-ink-muted">{res.data.reasoning.map((r: string, i: number) => <li key={i}>{r}</li>)}</ol>}
            {res.sources?.length > 0 && <p className="mt-2 text-sm">Evidence: {res.sources.map((s: any, i: number) => <a key={i} className="mr-2 underline" href={s.link}>{s.label}</a>)}</p>}
            {res.data?.not_checked?.length > 0 && <p className="text-sm text-ink-muted">Could not check: {res.data.not_checked.join(", ")}.</p>}
            {res.data?.recommendation_id && <p className="mt-2 flex gap-2 text-sm">Was this useful? <button className="btn btn-secondary" onClick={() => decide(res.data.recommendation_id, "accepted")}>Yes</button><button className="btn btn-ghost" onClick={() => decide(res.data.recommendation_id, "rejected")}>No</button></p>}
          </div>
        )}
      </Card>
      <Card title="Your recent answers">
        <DataTable caption="Recommendation log" rows={recs.data?.items} rowKey={(r: any) => r.id} emptyTitle="No answers yet"
          columns={[{ key: "created_at", label: "When", render: (r: any) => fmtDateTime(r.created_at) }, { key: "request", label: "Request" }, { key: "kind", label: "Kind" }, { key: "decision", label: "Your decision", render: (r: any) => <Badge>{r.decision}</Badge> }]} />
      </Card>
      {canGov && gov.data && (
        <Card title="Model inventory">
          <DataTable caption="Agents and scorers" rows={gov.data.items} rowKey={(r: any) => `${r.kind}-${r.key}`} emptyTitle="Nothing registered"
            columns={[{ key: "key", label: "ID" }, { key: "name", label: "Name" }, { key: "owner", label: "Owner" }, { key: "prompt_version", label: "Prompt" }, { key: "golden", label: "Golden set", render: (r: any) => r.validation?.golden_score ?? (r.validation?.golden_set ? "yes" : "none") },
              { key: "mon", label: "Accepted", render: (r: any) => r.monitoring?.acceptance_rate != null ? `${r.monitoring.acceptance_rate}%` : "n/a" }, { key: "next_review", label: "Next review" }]} />
        </Card>
      )}
    </div>
  );
}

/** SAM-307: the Ask bar in the SAM header, and Ctrl or Cmd + K on every screen. */
export function CopilotBar() {
  const can = useCan("bo.copilot.use");
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const nav = useNavigate();
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!can) return;
    const k = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setOpen((o) => !o); } else if (e.key === "Escape") setOpen(false); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [can]);
  useEffect(() => { if (open) setTimeout(() => input.current?.focus(), 0); }, [open]);
  if (!can) return null;
  return (
    <>
      <button type="button" className="btn btn-ghost !px-2.5" onClick={() => setOpen(true)} aria-label="Ask the admin copilot (Ctrl K)"><Sparkles size={18} aria-hidden /><span className="hidden sm:inline">Ask</span></button>
      {open && (
        <div className="fixed inset-0 z-[70] flex items-start justify-center bg-black/30 p-4 pt-[15vh]" role="dialog" aria-modal="true" aria-label="Ask the admin copilot" onMouseDown={(e) => { if (e.target === e.currentTarget) setOpen(false); }}>
          <form className="w-full max-w-xl rounded-2xl border border-[var(--card-line)] bg-white p-3 shadow-xl" onSubmit={(e) => { e.preventDefault(); if (q.trim()) { setOpen(false); nav(`/backoffice/sam/copilot?q=${encodeURIComponent(q.trim())}`); setQ(""); } }}>
            <input ref={input} className="input w-full !border-0 !text-base focus:!ring-0" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find, explain or summarise. For example: why can't Sam Ellis approve a wire at Northwind?" aria-label="Your question" />
            <div className="border-t border-line px-1 pt-2 text-xs text-ink-muted">Enter to ask. Esc to close.</div>
          </form>
        </div>
      )}
    </>
  );
}

// SelectField is imported for later tabs; keep the import used so the lint stays quiet.
void SelectField;
