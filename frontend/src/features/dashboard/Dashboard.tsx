import clsx from "clsx";
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, Maximize2, Minus, Plus, RefreshCw, Trash2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { Alert, Card, PageHeader, Skeleton, Tabs } from "@/components/ui/Layout";
import { CheckField, SelectField, TextField } from "@/components/ui/Form";
import { Modal } from "@/components/ui/Overlay";
import { ChartSpec } from "@/components/ui/ChartSpec";
import { WidgetBody as BaseBody } from "@/features/dashboard/widgets";

/** Chart widgets hold a declarative spec; everything else is a named widget with its own data endpoint. */
const fetchWidget = (w: { widget_type: string; settings: Record<string, any> }) => w.widget_type === "chart_spec" ? api.post("/charts/render", { spec: w.settings }) : api.get(`/widgets/${w.widget_type}/data`, { settings: JSON.stringify(w.settings ?? {}) });
function WidgetBody(p: { type: string; data: any; settings: any }) { return p.type === "chart_spec" ? <ChartSpec spec={p.data} height={160} /> : <BaseBody {...(p as any)} />; }
import { onRealtime } from "@/lib/ws";
import { toast } from "@/lib/store";

interface W { id?: string; widget_type: string; settings: Record<string, any>; position: { x: number; y: number; w: number; h: number } }

function WidgetCard({ w, label, edit, onChange, onRemove, onFull, tick }: { w: W; label: string; edit: boolean; onChange: (w: W) => void; onRemove: () => void; onFull: () => void; tick: number }) {
  const q = useQuery({ queryKey: ["widget", w.widget_type, w.settings, tick], queryFn: () => fetchWidget(w), staleTime: 30_000 });
  const p = w.position;
  const mv = (dx: number, dy: number) => onChange({ ...w, position: { ...p, x: Math.max(0, Math.min(12 - p.w, p.x + dx)), y: Math.max(0, p.y + dy) } });
  const rs = (dw: number, dh: number) => onChange({ ...w, position: { ...p, w: Math.max(2, Math.min(12 - p.x, p.w + dw)), h: Math.max(2, Math.min(8, p.h + dh)) } });
  return (
    <section className={clsx("card flex min-h-0 flex-col", edit && "ring-2 ring-brand-300")} style={{ gridColumn: `${p.x + 1} / span ${p.w}`, gridRow: `${p.y + 1} / span ${p.h}` }} aria-label={label}>
      <header className="flex items-center justify-between gap-2 border-b border-line px-3 py-2">
        <h2 className="truncate text-sm font-semibold">{label}</h2>
        <div className="flex items-center">
          {edit ? (
            <>
              <button className="btn btn-ghost btn-sm !px-1" aria-label={`Move ${label} left`} onClick={() => mv(-1, 0)}><ArrowLeft size={14} /></button><button className="btn btn-ghost btn-sm !px-1" aria-label={`Move ${label} right`} onClick={() => mv(1, 0)}><ArrowRight size={14} /></button>
              <button className="btn btn-ghost btn-sm !px-1" aria-label={`Move ${label} up`} onClick={() => mv(0, -1)}><ArrowUp size={14} /></button><button className="btn btn-ghost btn-sm !px-1" aria-label={`Move ${label} down`} onClick={() => mv(0, 1)}><ArrowDown size={14} /></button>
              <button className="btn btn-ghost btn-sm !px-1" aria-label={`Make ${label} wider`} onClick={() => rs(1, 0)}><Plus size={14} /></button><button className="btn btn-ghost btn-sm !px-1" aria-label={`Make ${label} narrower`} onClick={() => rs(-1, 0)}><Minus size={14} /></button>
              <button className="btn btn-ghost btn-sm !px-1" aria-label={`Make ${label} taller`} onClick={() => rs(0, 1)}>H+</button><button className="btn btn-ghost btn-sm !px-1" aria-label={`Make ${label} shorter`} onClick={() => rs(0, -1)}>H−</button>
              <button className="btn btn-ghost btn-sm !px-1 text-bad" aria-label={`Remove ${label}`} onClick={onRemove}><Trash2 size={14} /></button>
            </>
          ) : (
            <>
              <button className="btn btn-ghost btn-sm !px-1.5" aria-label={`Refresh ${label}`} onClick={() => q.refetch()}><RefreshCw size={14} className={q.isFetching ? "animate-spin" : ""} /></button>
              <button className="btn btn-ghost btn-sm !px-1.5" aria-label={`Open ${label} full screen`} onClick={onFull}><Maximize2 size={14} /></button>
            </>
          )}
        </div>
      </header>
      <div className="min-h-0 flex-1 overflow-auto p-3">{q.isLoading ? <Skeleton rows={3} /> : q.error ? <p className="text-sm text-bad">{(q.error as any).message}</p> : <WidgetBody type={w.widget_type} data={q.data} settings={w.settings} />}</div>
    </section>
  );
}

export default function Dashboard() {
  useScreen("dashboard", "Dashboard");
  const qc = useQueryClient();
  const list = useGet<{ items: any[] }>("/dashboards");
  const types = useGet<{ items: { key: string; label: string; available: boolean }[] }>("/widget-types");
  const [active, setActive] = useState<string>("");
  const [edit, setEdit] = useState(false);
  const [layout, setLayout] = useState<W[]>([]);
  const [tick, setTick] = useState(0);
  const [gallery, setGallery] = useState(false);
  const [creating, setCreating] = useState(false);
  const [sharing, setSharing] = useState(false);
  const [full, setFull] = useState<W | null>(null);
  const [name, setName] = useState("");
  const dash = list.data?.items.find((d) => d.id === active) ?? list.data?.items.find((d) => d.is_default) ?? list.data?.items[0];
  const labels = useMemo(() => Object.fromEntries((types.data?.items ?? []).map((t) => [t.key, t.label])), [types.data]);
  useEffect(() => { if (dash) { setActive(dash.id); if (!edit) setLayout(dash.widgets.map((w: any) => ({ id: w.id, widget_type: w.widget_type, settings: w.settings, position: w.position }))); } }, [dash?.id, list.data, edit]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => onRealtime((t) => { if (["balance.updated", "transaction.posted", "payment.status_changed", "alert.created"].includes(t)) setTick((x) => x + 1); }), []);

  const save = useMut(() => api.put(`/dashboards/${dash!.id}/widgets`, { widgets: layout }), { invalidate: [["/dashboards"]], okMessage: "Dashboard saved", onOk: () => setEdit(false) });
  const create = useMut((v: { name: string; copy?: string }) => api.post("/dashboards", { name: v.name, copy_from: v.copy }), { invalidate: [["/dashboards"]], okMessage: "Dashboard created", onOk: (d) => { setActive(d.id); setCreating(false); setName(""); } });
  const makeDefault = useMut(() => api.patch(`/dashboards/${dash!.id}`, { is_default: true }), { invalidate: [["/dashboards"]], okMessage: "Landing dashboard set" });
  const remove = useMut(() => api.del(`/dashboards/${dash!.id}`), { invalidate: [["/dashboards"]], okMessage: "Dashboard deleted", onOk: () => setActive("") });
  const refresh = useMut(() => api.post("/widgets/refresh"), { onOk: () => { setTick((x) => x + 1); toast("ok", "Refreshed from the core system"); }, invalidate: [] });
  const users = useGet<{ items: any[] }>(sharing ? "/company-users" : null);
  const [shareIds, setShareIds] = useState<string[]>([]);
  const share = useMut(() => api.post(`/dashboards/${dash!.id}/share`, { user_ids: shareIds }), { okMessage: "Shared as a read-only copy", onOk: () => setSharing(false), invalidate: [] });

  if (list.isLoading) return <Skeleton />;
  const rows = Math.max(6, ...layout.map((w) => w.position.y + w.position.h));
  return (
    <div>
      <PageHeader screenId="dashboard" title="Dashboard" subtitle={dash?.read_only ? "Shared with you: read-only. Create a copy to change it." : undefined}
        actions={<>
          <button className="btn" onClick={() => refresh.mutate(undefined)} disabled={refresh.isPending}><RefreshCw size={14} aria-hidden /> Refresh</button>
          {!edit && !dash?.read_only && <button className="btn" data-tour-id="dashboard-edit" onClick={() => setEdit(true)}>Edit layout</button>}
          {edit && <><button className="btn" onClick={() => setGallery(true)}><Plus size={14} aria-hidden /> Add widget</button><button className="btn" onClick={() => setEdit(false)}>Cancel</button><button className="btn btn-primary" disabled={save.isPending} onClick={() => save.mutate(undefined)}>Save layout</button></>}
        </>} />
      <div data-tour-id="dashboard-tabs" className="mb-3 flex flex-wrap items-center gap-2">
        <div className="max-w-full shrink-0 [&>div]:mb-0 [&>div]:overflow-visible"><Tabs tabs={(list.data?.items ?? []).map((d) => ({ key: d.id, label: `${d.name}${d.is_default ? " (landing)" : ""}` }))} value={dash?.id ?? ""} onChange={(k) => { setActive(k); setEdit(false); }} /></div>
        <button className="btn btn-sm" onClick={() => setCreating(true)}><Plus size={12} aria-hidden /> New dashboard</button>
        {dash && !dash.is_default && <button className="btn btn-sm" onClick={() => makeDefault.mutate(undefined)}>Make landing page</button>}
        {dash && !dash.read_only && <button className="btn btn-sm" onClick={() => setSharing(true)}>Share</button>}
        {dash && (list.data?.items.length ?? 0) > 1 && <button className="btn btn-sm text-bad" onClick={() => { if (confirm(`Delete "${dash.name}"?`)) remove.mutate(undefined); }}>Delete</button>}
      </div>
      {layout.length === 0 && <Alert tone="info" title="This dashboard is empty">{dash?.read_only ? "Nothing was shared." : "Use Edit layout, then Add widget."}</Alert>}
      <div className="grid gap-3" style={{ gridTemplateColumns: "repeat(12, minmax(0, 1fr))", gridAutoRows: "88px", gridTemplateRows: `repeat(${rows}, 88px)` }}>
        {layout.map((w, i) => <WidgetCard key={w.id ?? `${w.widget_type}-${i}`} w={w} label={w.widget_type === "chart_spec" ? (w.settings?.title ?? "Chart") : labels[w.widget_type] ?? w.widget_type} edit={edit} tick={tick} onChange={(nw) => setLayout(layout.map((x, j) => (j === i ? nw : x)))} onRemove={() => setLayout(layout.filter((_, j) => j !== i))} onFull={() => setFull(w)} />)}
      </div>
      <Modal open={gallery} onClose={() => setGallery(false)} title="Widget gallery" size="lg">
        <div className="grid gap-2 sm:grid-cols-2">{(types.data?.items ?? []).map((t) => (
          <button key={t.key} disabled={!t.available} className="rounded-lg border border-line p-3 text-left hover:bg-surface-alt disabled:opacity-50" onClick={() => { setLayout([...layout, { widget_type: t.key, settings: {}, position: { x: 0, y: rows, w: 6, h: 4 } }]); setGallery(false); }}>
            <p className="text-sm font-semibold">{t.label}</p><p className="text-xs text-ink-muted">{t.available ? "Add to this dashboard" : "Needs access you do not have"}</p></button>))}</div>
      </Modal>
      <Modal open={creating} onClose={() => setCreating(false)} title="New dashboard" size="sm" footer={<><button className="btn" onClick={() => setCreating(false)}>Cancel</button><button className="btn btn-primary" disabled={!name.trim()} onClick={() => create.mutate({ name })}>Create</button></>}>
        <TextField label="Name" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
        <div className="mt-3">{dash && <CheckField label={`Start as a copy of "${dash.name}"`} checked={false} onChange={(v) => v && create.mutate({ name: name || `${dash.name} copy`, copy: dash.id })} />}</div>
      </Modal>
      <Modal open={sharing} onClose={() => setSharing(false)} title="Share dashboard" footer={<><button className="btn" onClick={() => setSharing(false)}>Cancel</button><button className="btn btn-primary" disabled={!shareIds.length} onClick={() => share.mutate(undefined)}>Share</button></>}>
        <p className="mb-2 text-sm text-ink-soft">People you share with get a read-only copy that you can refresh later.</p>
        <ul className="max-h-64 space-y-1 overflow-auto">{(users.data?.items ?? []).map((u) => <li key={u.id}><CheckField label={`${u.display_name} (${u.login_id})`} checked={shareIds.includes(u.id)} onChange={(v) => setShareIds(v ? [...shareIds, u.id] : shareIds.filter((x) => x !== u.id))} /></li>)}</ul>
      </Modal>
      <Modal open={!!full} onClose={() => setFull(null)} title={full ? labels[full.widget_type] ?? "" : ""} size="xl">{full && <FullWidget w={full} />}</Modal>
    </div>
  );
}

function FullWidget({ w }: { w: W }) {
  const q = useQuery({ queryKey: ["widget-full", w.widget_type], queryFn: () => fetchWidget(w) });
  return q.isLoading ? <Skeleton /> : <div className="min-h-[300px]"><WidgetBody type={w.widget_type} data={q.data} settings={w.settings} /></div>;
}

export const _x = { Card, SelectField, useQueryClient };
