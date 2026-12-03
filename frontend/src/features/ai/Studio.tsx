import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ImagePlus, Play, RefreshCw, Save, Send, Share2, Square, Trash2, History } from "lucide-react";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { toast } from "@/lib/store";
import { Alert, EmptyState, PageHeader, Skeleton } from "@/components/ui/Layout";
import { BriefView } from "./BriefView";
import { FactProvider, Segments } from "./Facts";
import { KpiTile, Mark, ResultTable } from "./Marks";
import { ClarifyCard, CostFooter, Feedback, Notices, PlanList, RunInspector } from "./Parts";
import { useRun, type FactPub, type WidgetPayload } from "./useRun";

/** Dashboard Studio (spec 9): describe a dashboard in words or a sketch; the canvas fills in as widgets arrive; refine by clicking a widget and asking. */
const PROMPTS = [
  "Build an APAC liquidity dashboard: cash by entity, anything below target, FX exposure and a 90 day trend",
  "Show cash by entity, top payees and exceptions due today",
  "Payments by rail and ACH return rate for the quarter",
];
const QUICK = [["Make it weekly", "Make this chart weekly"], ["Split by entity", "Split this by entity"], ["Top 10", "Show only the top 10"], ["As a table", "Show this as a table"], ["Compare to last period", "Compare this with the previous period"]];

type Msg = { role: "user" | "bot"; text: string; runId?: string | null };

function ClockTile({ title }: { title: string }) {
  const [now, setNow] = useState(() => new Date()); useEffect(() => { const i = setInterval(() => setNow(new Date()), 30_000); return () => clearInterval(i); }, []);
  const cutoff = new Date(now); cutoff.setHours(14, 0, 0, 0); const left = Math.max(0, cutoff.getTime() - now.getTime()); const mins = Math.floor(left / 60000); const frac = Math.max(0, Math.min(1, 1 - left / (8 * 3600e3)));
  const R = 34; const C = 2 * Math.PI * R;
  return (
    <div className="ai-clock flex h-full items-center gap-4" aria-label={title}>
      <svg width="84" height="84" role="img" aria-label={`${Math.floor(mins / 60)} hours ${mins % 60} minutes until the 2 PM decision cut-off`}><circle cx="42" cy="42" r={R} stroke="rgba(255,255,255,.15)" strokeWidth="7" fill="none" /><circle cx="42" cy="42" r={R} stroke={frac > 0.85 ? "#E8590C" : "#9ED593"} strokeWidth="7" fill="none" strokeDasharray={`${C * frac} ${C}`} strokeLinecap="round" transform="rotate(-90 42 42)" /><text x="42" y="47" textAnchor="middle" fill="#fff" className="ai-num" fontSize="15">{left ? `${Math.floor(mins / 60)}h ${mins % 60}m` : "Closed"}</text></svg>
      <div><p className="text-sm font-medium">{title}</p><p className="text-xs text-white/70">Decisions close at 2:00 PM.</p><Link to="/positive-pay/exceptions" className="mt-1 inline-block text-sm !text-[var(--green-300)] underline">Open the Fraud Center</Link></div>
    </div>
  );
}

function WidgetCard({ w, ph, index, selected, onSelect, onPoint, facts, loading }: { w?: WidgetPayload; ph?: { id: string; title: string; type: string; layout: any }; index: number; selected: boolean; onSelect: () => void; onPoint: (p: any, w: WidgetPayload) => void; facts: Record<string, FactPub>; loading: boolean }) {
  const layout = (w ?? ph)!.layout; const title = (w ?? ph)!.title; const type = (w ?? ph)!.type;
  const style = { ["--gc" as any]: `${layout.x + 1} / span ${layout.w}`, ["--gr" as any]: `${layout.y + 1} / span ${layout.h}`, animationDelay: `${Math.min(index, 10) * 120}ms`, minHeight: layout.h * 84 - 16 } as React.CSSProperties;
  const cls = "md:[grid-column:var(--gc)] md:[grid-row:var(--gr)] min-w-0";
  if (!w) return <div className={`${cls} ai-shimmer`} style={style} aria-busy="true" aria-label={`Loading ${title}`} />;
  const first = (w.fact_ids ?? [])[0]; const f = first ? facts[first] : undefined;
  const sel = selected ? "ring-2 ring-[var(--green-500)]" : "";
  const click = { onClick: onSelect, role: "button" as const, tabIndex: 0, onKeyDown: (e: React.KeyboardEvent) => { if (e.key === "Enter" && e.target === e.currentTarget) onSelect(); }, "aria-pressed": selected };
  if (w.type === "existing") return <div className={`${cls} ai-arrive ${sel} rounded-[14px]`} style={style} {...click}><ClockTile title={w.title} /></div>;
  if (w.error) return <div className={`${cls} ai-card ai-arrive ${sel}`} style={style} {...click}><h3>{title}</h3><p className="mt-2 text-sm text-[var(--neg-700)]">This widget could not load: {w.error}</p></div>;
  if (type === "kpi") return <div className={`${cls} ai-card ai-arrive ${sel}`} style={style} {...click}><KpiTile title={title} factId={first} deltaFactId={f?.delta_text ? first : undefined} caption={w.caption?.segments?.length ? undefined : undefined} /></div>;
  return (
    <figure className={`${cls} ai-card ai-arrive flex flex-col ${sel}`} style={style} {...click}>
      <figcaption className="mb-2"><h3>{title}</h3></figcaption>
      <div className="min-h-0 flex-1">{w.chart && w.result ? <Mark spec={w.chart} result={w.result} anomalies={w.anomalies} onPoint={(p) => onPoint(p, w)} /> : <p className="text-sm text-ink-muted">No data.</p>}</div>
      {w.insight_rows?.length ? <ul className="mt-2 space-y-0.5 text-xs">{w.insight_rows.slice(0, 3).map((r: any, i: number) => <li key={i} className="text-[var(--neg-700)]">{Object.values(r)[0] as string}: {r.shortfall ? `short by ${Number(r.shortfall).toLocaleString()}` : ""}</li>)}</ul> : null}
      <p className="mt-2 min-h-[1.25rem] text-[13px] text-ink-muted">{w.caption?.segments?.length ? <Segments segs={w.caption.segments} /> : loading ? "Writing caption…" : null}</p>
      {w.notes?.length > 0 && selected && <p className="mt-1 text-xs text-ink-muted">{w.notes.join(". ")}.</p>}
    </figure>
  );
}

export function StudioPage() {
  const { id: dashId } = useParams();
  useScreen(dashId ? "studio-dashboard" : "studio", "Dashboard Studio");
  const nav = useNavigate();
  const [sid, setSid] = useState<string | null>(null); const [spec, setSpec] = useState<any | null>(null); const [payloads, setPayloads] = useState<Record<string, WidgetPayload>>({});
  const [msgs, setMsgs] = useState<Msg[]>([]); const [text, setText] = useState(""); const [selected, setSelected] = useState<string | null>(null);
  const [facts, setFacts] = useState<Record<string, FactPub>>({}); const [saved, setSaved] = useState<{ id: string; title: string; version: number } | null>(null); const [dirty, setDirty] = useState(false);
  const [panel, setPanel] = useState<"chat" | "versions" | "share">("chat"); const [inspect, setInspect] = useState<string | null>(null); const [loadErr, setLoadErr] = useState<string | null>(null); const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null); const msgEnd = useRef<HTMLDivElement>(null);
  const lastText = useRef("");
  const run = useRun({ onDone: (s, rid) => {
    if (s.spec) { setSpec(s.spec); setDirty(true); }
    if (s.status === "finished") setMsgs((m) => [...m, { role: "bot", text: s.spec ? `${s.summary ?? "Done."}${s.issues?.length ? ` I noticed ${s.issues.length} thing${s.issues.length > 1 ? "s" : ""} to check.` : ""}` : (s.summary ?? "Done."), runId: rid }]);
    if (s.status === "failed") setMsgs((m) => [...m, { role: "bot", text: s.error ?? "That did not work.", runId: rid }]);
  } });
  const s = run.state; const running = s.status === "running" || s.status === "waiting";
  const status = useGet<any>("/ai/status");
  const explainRun = useRun(); const [explainSid, setExplainSid] = useState<string | null>(null);

  useEffect(() => { api.post<{ id: string }>("/ai/sessions", { agent: "dashboard_studio" }).then((r) => setSid(r.id)).catch(() => setLoadErr("Could not start Studio.")); }, []);
  useEffect(() => { setFacts((f) => ({ ...f, ...s.facts, ...explainRun.state.facts })); }, [s.facts, explainRun.state.facts]);
  useEffect(() => { if (Object.keys(s.widgets).length) setPayloads(s.widgets); }, [s.widgets]);
  useEffect(() => { msgEnd.current?.scrollIntoView({ block: "end" }); }, [msgs.length, s.plan, s.clarify]);

  const refresh = useCallback(async (did: string) => {
    setBusy(true);
    try { const r = await api.get<any>(`/ai/dashboards/${did}/refresh`); setPayloads(Object.fromEntries(r.widgets.map((w: WidgetPayload) => [w.id, w]))); setFacts((f) => ({ ...f, ...r.facts })); setSpec(r.spec); setFactSid(r.session_id); }
    catch (e: any) { toast("err", e.message); } finally { setBusy(false); }
  }, []);
  const [factSid, setFactSid] = useState<string | null>(null);
  useEffect(() => {
    if (!dashId) return;
    api.get<any>(`/ai/dashboards/${dashId}`).then((d) => { setSaved({ id: d.id, title: d.title, version: d.version }); setSpec(d.spec); refresh(d.id); }).catch((e) => setLoadErr(e.message));
  }, [dashId, refresh]);

  const factSession = factSid ?? sid;
  const send = useCallback(async (q: string) => {
    if (!sid || !q.trim() || running) return; lastText.current = q; setMsgs((m) => [...m, { role: "user", text: q }]); setText("");
    setFactSid(null);
    await run.send(sid, q.trim(), { current: spec ?? undefined, selected: selected ? { widget: selected } : undefined });
  }, [sid, running, run, spec, selected]);

  const sketch = async (f: File) => {
    if (!sid) return; const fd = new FormData(); fd.append("file", f); fd.append("text", text); setMsgs((m) => [...m, { role: "user", text: `Sketch: ${f.name}` }]);
    try { const r = await api.upload<{ run_id: string }>(`/ai/sessions/${sid}/sketch`, fd); setFactSid(null); await run.watch(r.run_id); } catch (e: any) { toast("err", e.message); }
  };

  const save = async () => {
    if (!spec) return; const title = spec.title;
    try {
      if (saved) { const d = await api.put<any>(`/ai/dashboards/${saved.id}`, { title, spec, note: "Edited in Studio" }); setSaved({ id: d.id, title: d.title, version: d.version }); toast("ok", `Saved as version ${d.version}`); }
      else { const d = await api.post<any>("/ai/dashboards", { title, spec, run_id: run.runId.current }); toast("ok", "Dashboard saved"); nav(`/studio/${d.id}`, { replace: true }); }
      setDirty(false);
    } catch (e: any) { toast("err", e.message); }
  };
  const removeWidget = (id: string) => { setSpec((p: any) => ({ ...p, widgets: p.widgets.filter((w: any) => w.id !== id), story: (p.story ?? []).filter((x: any) => x.widget !== id) })); setSelected(null); setDirty(true); };

  const explainFrom = async (body: { fact_id?: string; point?: string; result_id?: string; widget?: string }) => {
    const sess = factSession ?? sid; if (!sess) return;
    try { const r = await api.post<{ run_id: string }>(`/ai/sessions/${sess}/explain`, { kind: "why", ...body }); setExplainSid(sess); await explainRun.watch(r.run_id); } catch (e: any) { toast("err", e.message); }
  };

  const widgets = spec?.widgets ?? [];
  const placeholders = s.placeholders; const showPh = running && placeholders.length > 0 && !Object.keys(payloads).length;
  type Item = { id: string; ph: any; w: WidgetPayload | undefined };
  const items: Item[] = useMemo(() => (showPh ? placeholders.map((p) => ({ id: p.id, ph: p, w: undefined as WidgetPayload | undefined })) : (running && placeholders.length ? placeholders : widgets).map((p: any) => ({ id: p.id, ph: p, w: payloads[p.id] }))), [showPh, running, placeholders, widgets, payloads]);
  const selW = selected ? payloads[selected] : undefined;
  const sess = factSession;

  if (loadErr) return <Alert tone="bad">{loadErr}</Alert>;
  return (
    <div className="ai-page -m-4 min-h-full p-4 md:p-6">
      <PageHeader screenId={dashId ? "studio-dashboard" : "studio"} title={spec?.title ?? "Dashboard Studio"} subtitle={spec?.subtitle ?? "Describe the dashboard you want. Studio builds it from your data."}
        actions={<>
          {saved && <button className="btn btn-secondary btn-sm" onClick={() => refresh(saved.id)} disabled={busy}><RefreshCw size={14} aria-hidden /> Refresh</button>}
          {saved && spec?.story?.length > 0 && <Link className="btn btn-secondary btn-sm" to={`/studio/${saved.id}/story`}><Play size={14} aria-hidden /> Story</Link>}
          {saved && <><button className="btn btn-secondary btn-sm" onClick={() => setPanel(panel === "versions" ? "chat" : "versions")}><History size={14} aria-hidden /> Versions</button><button className="btn btn-secondary btn-sm" onClick={() => setPanel(panel === "share" ? "chat" : "share")}><Share2 size={14} aria-hidden /> Share</button></>}
          <button className="btn btn-primary btn-sm" onClick={save} disabled={!spec || (!dirty && !!saved)}><Save size={14} aria-hidden /> {saved ? (dirty ? "Save new version" : "Saved") : "Save dashboard"}</button>
          <Link className="btn btn-ghost btn-sm" to="/studio/library">My dashboards</Link></>} />
      {status.data?.offline_note && <div className="mb-3"><Alert tone="info">{status.data.offline_note}</Alert></div>}
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_380px]">
        <FactProvider facts={facts} sessionId={sess} onExplain={(id) => explainFrom({ fact_id: id })}>
          <section aria-label="Canvas" className="min-w-0">
            {spec?.global_filters?.length > 0 && <div className="mb-3 flex flex-wrap gap-2 text-xs">{spec.global_filters.map((g: any, i: number) => <span key={i} className="rounded-full bg-white px-2.5 py-1 ring-1 ring-[var(--card-line)]">{g.time_preset ? g.time_preset.replace(/_/g, " ") : `${g.dimension}: ${g.values?.join(", ")}`}</span>)}</div>}
            {running && !items.length && <div className="grid gap-4 md:grid-cols-4">{[0, 1, 2, 3].map((i) => <div key={i} className="ai-shimmer h-28" />)}</div>}
            {!items.length && !running && !spec && <EmptyState title="Start with a sentence">Describe what you want to see, or drop in a photo of a sketch. Try: <em>{PROMPTS[0]}</em></EmptyState>}
            <div className="grid grid-cols-1 gap-4 md:grid-cols-12" style={{ gridAutoRows: "minmax(68px, auto)" }}>
              {items.map((it: Item, i: number) => <WidgetCard key={it.id} index={i} w={it.w} ph={it.ph} selected={selected === it.id} onSelect={() => setSelected(selected === it.id ? null : it.id)} facts={facts} loading={running}
                onPoint={(p, w) => explainFrom({ point: p.x, fact_id: p.factId, result_id: w.result_id, widget: w.id })} />)}
            </div>
            {s.issues?.length > 0 && <section className="mt-4 ai-card" aria-label="Design check"><h3 className="mb-1">A few things to check</h3><ul className="list-disc space-y-1 pl-5 text-sm">{s.issues.map((i: any, k: number) => <li key={k}>{i.note}{i.fix ? ` ${i.fix}` : ""}</li>)}</ul></section>}
          </section>
        </FactProvider>
        <aside aria-label="Studio assistant" className="flex max-h-[calc(100vh-9rem)] min-h-[420px] flex-col rounded-[14px] border border-[var(--card-line)] bg-white xl:sticky xl:top-4">
          {panel === "versions" && saved ? <VersionsPanel id={saved.id} onRestored={(d) => { setSpec(d.spec); refresh(d.id); setSaved({ id: d.id, title: d.title, version: d.version }); setPanel("chat"); }} onClose={() => setPanel("chat")} />
            : panel === "share" && saved ? <SharePanel id={saved.id} onClose={() => setPanel("chat")} /> : (
            <>
              <div className="flex-1 space-y-3 overflow-auto p-4">
                {selW && (
                  <div className="ai-card !bg-[var(--green-50)] !p-3" aria-label="Selected widget">
                    <div className="flex items-start justify-between gap-2"><p className="text-sm font-semibold">{selW.title}</p><button className="btn btn-ghost btn-sm !px-1.5" aria-label="Remove this widget" onClick={() => removeWidget(selW.id)}><Trash2 size={14} aria-hidden /></button></div>
                    {selW.purpose && <p className="text-xs text-ink-muted">You asked for: {selW.purpose}</p>}{selW.description && <p className="mt-1 text-xs">{selW.description}</p>}
                    <div className="mt-2 flex flex-wrap gap-1.5">{QUICK.map(([l, q]) => <button key={l} className="btn btn-secondary btn-sm" disabled={running} onClick={() => send(q)}>{l}</button>)}<button className="btn btn-secondary btn-sm" onClick={() => explainFrom({ result_id: selW.result_id, widget: selW.id, fact_id: selW.fact_ids?.[0] })}>Explain this</button></div>
                  </div>)}
                {msgs.length === 0 && !running && <div className="space-y-2"><p className="text-sm text-ink-muted">What would you like to see?</p>{PROMPTS.map((p) => <button key={p} type="button" className="block w-full rounded-lg border border-line px-3 py-2 text-left text-sm hover:bg-surface-alt" onClick={() => send(p)} disabled={!sid}>{p}</button>)}</div>}
                {msgs.map((m, i) => m.role === "user" ? <div key={i} className="flex"><p className="ai-user ml-auto">{m.text}</p></div> : <div key={i} className="ai-bot ai-fade"><p>{m.text}</p>{m.runId && <div className="mt-1 flex items-center justify-between"><button className="text-xs text-ink-muted underline" onClick={() => setInspect(m.runId!)}>How was this made?</button><Feedback runId={m.runId} target="answer" /></div>}</div>)}
                {running && <div className="ai-bot space-y-3" aria-live="polite"><PlanList steps={s.plan} />{!s.plan.length && <p className="text-sm text-ink-muted">Thinking…</p>}{s.sketch && <p className="text-xs text-ink-muted">I read {s.sketch.length} areas from your sketch.</p>}</div>}
                <Notices items={s.notices} />{s.clarify && <ClarifyCard q={s.clarify} onAnswer={(a) => run.answer(a)} />}
                {s.status === "failed" && !msgs.some((m) => m.text === s.error) && <Alert tone="bad">{s.error}</Alert>}
                <CostFooter s={s} /><div ref={msgEnd} />
              </div>
              <form className="flex items-end gap-2 border-t border-line p-3" onSubmit={(e) => { e.preventDefault(); send(text); }}>
                <input ref={fileRef} type="file" accept="image/png,image/jpeg,image/webp" hidden onChange={(e) => { const f = e.target.files?.[0]; if (f) sketch(f); e.target.value = ""; }} />
                <button type="button" className="btn btn-ghost !px-2" aria-label="Add a sketch or screenshot" onClick={() => fileRef.current?.click()} disabled={!sid || running}><ImagePlus size={18} aria-hidden /></button>
                <textarea className="input min-h-[40px] flex-1 resize-none" rows={2} value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(text); } }} placeholder={spec ? "Change something, or ask about a widget" : "Describe your dashboard"} aria-label="Message to Studio" maxLength={2000} disabled={!sid} />
                {running ? <button type="button" className="btn btn-secondary" onClick={() => run.cancel()}><Square size={14} aria-hidden /> Stop</button> : <button type="submit" className="btn btn-primary" disabled={!sid || !text.trim()} aria-label="Send"><Send size={14} aria-hidden /></button>}
              </form>
            </>)}
        </aside>
      </div>
      {explainRun.state.status !== "idle" && explainSid && (
        <aside className="fixed inset-y-0 right-0 z-40 w-full max-w-3xl overflow-auto border-l border-line bg-[var(--page)] p-5 shadow-xl" role="dialog" aria-label="Why did it change">
          <div className="mb-3 flex items-center justify-between"><h2 className="text-base font-semibold">Why did it change?</h2><button className="btn btn-ghost btn-sm" onClick={() => explainRun.reset()}>Close</button></div>
          {(explainRun.state.status === "running" || explainRun.state.status === "waiting") && <div className="ai-card space-y-3"><PlanList steps={explainRun.state.plan} />{!explainRun.state.plan.length && <Skeleton rows={2} />}</div>}
          {explainRun.state.status === "failed" && <Alert tone="bad">{explainRun.state.error}</Alert>}
          {explainRun.state.brief && <FactProvider facts={facts} sessionId={explainSid}><BriefView brief={explainRun.state.brief} briefId={explainRun.state.briefId} results={explainRun.state.briefResults} confidence={explainRun.state.confidence} onAsk={(q) => send(q)} /></FactProvider>}
        </aside>)}
      {inspect && <RunInspector runId={inspect} onClose={() => setInspect(null)} />}
      <span className="hidden">{ResultTable.name}</span>
    </div>
  );
}

function VersionsPanel({ id, onRestored, onClose }: { id: string; onRestored: (d: any) => void; onClose: () => void }) {
  const q = useGet<{ items: any[] }>(`/ai/dashboards/${id}/versions`);
  const restore = async (v: number) => { try { const d = await api.post<any>(`/ai/dashboards/${id}/versions/${v}/restore`, {}); toast("ok", `Restored version ${v} as a new version`); onRestored(d); } catch (e: any) { toast("err", e.message); } };
  return <div className="flex-1 overflow-auto p-4"><div className="mb-2 flex items-center justify-between"><h2 className="text-sm font-semibold">Versions</h2><button className="btn btn-ghost btn-sm" onClick={onClose}>Back</button></div>
    {q.isLoading ? <Skeleton rows={3} /> : <ul className="space-y-2">{q.data?.items.map((v, i) => <li key={v.version} className="ai-card !p-3 text-sm"><p className="font-medium">Version {v.version}{i === 0 ? " (current)" : ""}</p><p className="text-xs text-ink-muted">{v.note} · {v.at.replace("T", " ").slice(0, 16)} · {v.widgets} widgets</p>{i > 0 && <button className="btn btn-secondary btn-sm mt-2" onClick={() => restore(v.version)}>Restore</button>}</li>)}</ul>}</div>;
}

function SharePanel({ id, onClose }: { id: string; onClose: () => void }) {
  const people = useGet<{ items: any[] }>("/ai/colleagues"); const cur = useGet<any>(`/ai/dashboards/${id}`);
  const [pick, setPick] = useState<string[] | null>(null); const sel = pick ?? cur.data?.shared_with ?? [];
  const save = async () => { try { await api.post(`/ai/dashboards/${id}/share`, { user_ids: sel }); toast("ok", "Sharing updated. People see the data they are allowed to see."); onClose(); } catch (e: any) { toast("err", e.message); } };
  return <div className="flex-1 overflow-auto p-4"><div className="mb-2 flex items-center justify-between"><h2 className="text-sm font-semibold">Share with colleagues</h2><button className="btn btn-ghost btn-sm" onClick={onClose}>Back</button></div>
    <p className="mb-2 text-xs text-ink-muted">Colleagues can open and refresh this dashboard. They only see data they are entitled to.</p>
    {people.isLoading ? <Skeleton rows={3} /> : <ul className="space-y-1">{people.data?.items.map((p) => <li key={p.id}><label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={sel.includes(p.id)} onChange={(e) => setPick(e.target.checked ? [...sel, p.id] : sel.filter((x: string) => x !== p.id))} /> {p.name} <span className="text-xs text-ink-muted">{p.login_id}</span></label></li>)}</ul>}
    <button className="btn btn-primary btn-sm mt-3" onClick={save}>Save sharing</button></div>;
}

/** Saved and shared dashboards. */
export function StudioLibrary() {
  useScreen("studio-library", "My dashboards");
  const q = useGet<{ items: any[] }>("/ai/dashboards");
  return (
    <div>
      <PageHeader screenId="studio-library" title="My dashboards" subtitle="Dashboards you built in Studio, and ones shared with you." actions={<Link className="btn btn-primary btn-sm" to="/studio">New dashboard</Link>} />
      {q.isLoading ? <Skeleton /> : q.data?.items.length ? <div className="grid gap-3 md:grid-cols-3">{q.data.items.map((d) => <Link key={d.id} to={`/studio/${d.id}`} className="ai-card block"><h3>{d.title}</h3><p className="mt-1 text-sm text-ink-muted">{d.widgets} widgets · version {d.version}{d.mine ? "" : " · shared with you"}</p></Link>)}</div> : <EmptyState title="No dashboards yet">Open Studio and describe what you want to see.</EmptyState>}
    </div>
  );
}
