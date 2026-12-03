import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { SelectField, TextField } from "@/components/ui/Form";
import { Alert, Card, PageHeader, Skeleton } from "@/components/ui/Layout";
import { WidgetBody } from "@/features/dashboard/widgets";
import { toast } from "@/lib/store";

/** Every widget you can use, shown with your own live numbers. Pick a dashboard and add the ones you want. */
function Preview({ type }: { type: string }) {
  const q = useQuery({ queryKey: ["widget-preview", type], queryFn: () => api.get<any>(`/widgets/${type}/data`, { settings: "{}" }), staleTime: 60_000, retry: false });
  if (q.isLoading) return <Skeleton rows={3} />;
  if (q.error) return <p className="text-sm text-ink-muted">No preview is available for this widget right now.</p>;
  return <div className="max-h-56 overflow-auto"><WidgetBody type={type} data={q.data} settings={{}} /></div>;
}

export function WidgetGallery() {
  useScreen("widget-gallery", "Widget gallery");
  const types = useGet<{ items: { key: string; label: string; available: boolean }[] }>("/widget-types");
  const dashes = useGet<{ items: any[] }>("/dashboards");
  const [target, setTarget] = useState("");
  const [find, setFind] = useState("");
  const editable = (dashes.data?.items ?? []).filter((d) => !d.read_only);
  const dash = editable.find((d) => d.id === target) ?? editable.find((d) => d.is_default) ?? editable[0];
  const add = useMut((type: string) => {
    const cur = (dash!.widgets ?? []).map((w: any) => ({ id: w.id, widget_type: w.widget_type, settings: w.settings, position: w.position }));
    const y = Math.max(0, ...cur.map((w: any) => w.position.y + w.position.h));
    return api.put(`/dashboards/${dash!.id}/widgets`, { widgets: [...cur, { widget_type: type, settings: {}, position: { x: 0, y, w: 6, h: 3 } }] });
  }, { invalidate: [["/dashboards"]], onOk: () => toast("ok", `Added to ${dash?.name}. Open the dashboard to move it.`), quiet: false });

  const items = (types.data?.items ?? []).filter((t) => !find || t.label.toLowerCase().includes(find.toLowerCase()));
  return (
    <div>
      <PageHeader screenId="widget-gallery" title="Widget gallery" subtitle="Browse every widget with your own numbers, then add it to a dashboard."
        actions={<Link to="/" className="btn no-underline">Back to dashboard</Link>} />
      <Card>
        <div className="grid gap-3 sm:grid-cols-3">
          <TextField label="Find a widget" value={find} onChange={(e) => setFind(e.target.value)} />
          <SelectField label="Add to dashboard" value={dash?.id ?? ""} onChange={(e) => setTarget(e.target.value)} options={editable.map((d) => ({ value: d.id, label: d.name }))} />
        </div>
        {dashes.data && editable.length === 0 && <div className="mt-3"><Alert tone="info" title="No dashboard you can change">Create a dashboard first, then come back to add widgets.</Alert></div>}
      </Card>
      {types.isLoading ? <Skeleton rows={6} /> : (
        <div className="mt-3 grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {items.map((t) => (
            <section key={t.key} className="card flex flex-col" aria-label={t.label}>
              <header className="flex items-center justify-between gap-2 border-b border-line px-3 py-2">
                <h2 className="truncate text-sm font-semibold">{t.label}</h2>
                <button className="btn btn-primary btn-sm" disabled={!t.available || !dash || add.isPending} title={t.available ? undefined : "You do not have access to this widget."} onClick={() => add.mutate(t.key)}>Add</button>
              </header>
              <div className="min-h-[120px] p-3">{t.available ? <Preview type={t.key} /> : <p className="text-sm text-ink-muted">Needs access you do not have.</p>}</div>
            </section>
          ))}
          {items.length === 0 && <p className="text-sm text-ink-muted">No widget matches that search.</p>}
        </div>
      )}
    </div>
  );
}
