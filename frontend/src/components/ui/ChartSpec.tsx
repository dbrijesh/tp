import { useMemo } from "react";
import { Bars, Donut, LineArea } from "@/components/ui/Charts";
import { DataTable } from "@/components/ui/DataTable";

/** Draws a declarative chart spec (AIR-07/10/11). The spec is data: the browser never runs code from it. Amounts arrive as decimal strings and are converted only to position marks. */
const num = (v: any) => (v === null || v === undefined || v === "" ? 0 : Number(v));
const list = (v: any): string[] => (Array.isArray(v) ? v : v ? [v] : []);

export function ChartSpec({ spec, height = 240 }: { spec: { type: string; title: string; takeaway?: string; encodings?: Record<string, any>; data?: { rows: any[]; totals?: any; truncated?: boolean } }; height?: number }) {
  const rows = spec.data?.rows ?? [];
  const enc = spec.encodings ?? {};
  const t = spec.type;
  const data = useMemo(() => rows.map((r) => ({ ...r })), [rows]);
  const labelFor = (k: string) => k.replace(/_/g, " ");
  let body;
  if (!rows.length) body = <p className="text-sm text-ink-muted">No data for this period.</p>;
  else if (t === "bar" || t === "line" || t === "area") {
    const x = list(enc.x)[0];
    const series = list(enc.y).map((k) => ({ key: k, label: labelFor(k) }));
    const d = data.map((r) => ({ ...r, ...Object.fromEntries(series.map((s) => [s.key, num(r[s.key])])) }));
    body = t === "bar" ? <Bars data={d} x={x} series={series} height={height} /> : <LineArea data={d} x={x} series={series} height={height} area={t === "area"} />;
  } else if (t === "pie") body = <Donut data={rows.map((r) => ({ name: String(r[list(enc.label)[0]]), value: num(r[list(enc.value)[0]]) }))} height={height} />;
  else if (t === "kpi") body = <p className="text-3xl font-semibold tabular-nums">{String(rows[0]?.[list(enc.value)[0]] ?? "–")}</p>;
  else if (t === "gauge" || t === "bullet") {
    const v = num(rows[0]?.[list(enc.value)[0]]);
    const max = typeof enc.max === "number" ? enc.max : typeof enc.target === "number" ? enc.target : num(rows[0]?.[list(enc.max ?? enc.target)[0]]) || v || 1;
    body = <div role="meter" aria-valuenow={v} aria-valuemin={0} aria-valuemax={max} aria-label={spec.title}><div className="h-3 rounded bg-surface-alt"><div className="h-3 rounded bg-brand-600" style={{ width: `${Math.min(100, (v / max) * 100)}%` }} /></div><p className="mt-1 text-sm tabular-nums">{v.toLocaleString()} of {max.toLocaleString()}</p></div>;
  } else {
    const cols = Object.keys(rows[0] ?? {}).map((k) => ({ key: k, label: labelFor(k) }));  // marks without a drawing yet (sankey, treemap, map...) show as a table
    body = <DataTable columns={cols} rows={rows} rowKey={(_r: any, i?: number) => String(i)} caption={spec.title} columnPicker={false} emptyTitle="No data" maxHeight="40vh" />;
  }
  return (
    <figure className="card p-4">
      <figcaption className="mb-2"><p className="text-sm font-semibold">{spec.title}</p>{spec.takeaway && <p className="text-sm text-ink-muted">{spec.takeaway}</p>}</figcaption>
      {body}
      {spec.data?.truncated && <p className="mt-2 text-xs text-warn">Showing the first rows only. Narrow the period to see everything.</p>}
    </figure>
  );
}
