import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Chip } from "./Facts";
import type { ResultData } from "./useRun";

/** ChartSpec renderer (DS-04, VIS-06..14). The spec is data; nothing in it runs. Money arrives as decimal strings and is converted to a number only to place marks. */
const GREEN = ["#1F5C1A", "#2E7D25", "#54B848", "#9ED593", "#DDF1D9"];
const SERIES = ["#2E7D25", "#334155", "#54B848", "#E8590C", "#9ED593", "#64748B"];
const num = (v: any) => (v === null || v === undefined || v === "" ? 0 : Number(v));
export function compact(v: number, ccy?: string | null, signed = false): string {
  const a = Math.abs(v); const sym = ccy === "EUR" ? "€" : ccy === "GBP" ? "£" : ccy === "INR" ? "₹" : ccy === "JPY" ? "¥" : ccy && ccy !== "USD" ? `${ccy} ` : "$";
  const sign = v < 0 ? "−" : signed && v > 0 ? "+" : "";
  const body = a >= 1e9 ? `${(a / 1e9).toFixed(1)}B` : a >= 1e6 ? `${(a / 1e6).toFixed(1)}M` : a >= 1e4 ? `${(a / 1e3).toFixed(1)}K` : a >= 100 ? Math.round(a).toLocaleString() : a.toFixed(a % 1 ? 2 : 0);
  return `${sign}${sym}${body}`;
}
const fmt = (spec: any, v: number, ccy?: string | null) => (spec.format === "percent" ? `${v.toFixed(1)}%` : spec.format === "number" ? v.toLocaleString() : compact(v, ccy));

export function useWidth(): [React.RefObject<HTMLDivElement>, number] {
  const ref = useRef<HTMLDivElement>(null); const [w, setW] = useState(320);
  useEffect(() => { const el = ref.current; if (!el) return; const ro = new ResizeObserver(([e]) => setW(Math.max(160, Math.floor(e.contentRect.width)))); ro.observe(el); setW(Math.max(160, el.clientWidth)); return () => ro.disconnect(); }, []);
  return [ref, w];
}

const col = (r: ResultData, name?: string) => r.columns.find((c) => c.name === name);
const isMoney = (r: ResultData, name?: string) => !!col(r, name)?.money;
const ccyOf = (r: ResultData): string | null => (r.rows.find((x) => x.currency)?.currency as string) ?? null;
function ticks(min: number, max: number, n = 4): number[] { if (max === min) return [min]; const step = (max - min) / n; return Array.from({ length: n + 1 }, (_, i) => min + step * i); }

interface P { spec: any; result: ResultData; height?: number; onPoint?: (p: { x: string; value: number; factId?: string }) => void; anomalies?: any[] }

/** Others group for charts with more categories than the rule allows (VIS: max 12 bars). */
function topN(rows: any[], by: string, key: string, n?: number) {
  if (!n || rows.length <= n) return rows;
  const s = [...rows].sort((a, b) => num(b[by]) - num(a[by]));
  const rest = s.slice(n); const head = s.slice(0, n);
  return [...head, { ...Object.fromEntries(Object.keys(rows[0]).map((k) => [k, ""])), [key]: `${rest.length} others`, [by]: String(rest.reduce((t, r) => t + num(r[by]), 0)) }];
}

// ---- line / area -------------------------------------------------------------------------------------------------------------------------------
function LineChart({ spec, result, height = 220, onPoint, anomalies, area }: P & { area?: boolean }) {
  const [ref, w] = useWidth(); const ccy = ccyOf(result);
  const x = spec.x as string; const ys: string[] = spec.color ? [spec.y] : [spec.y, ...(spec.ys ?? [])].filter(Boolean);
  const rows = [...result.rows].sort((a, b) => String(a[x]).localeCompare(String(b[x])));
  const groups = spec.color ? [...new Set(rows.map((r) => String(r[spec.color])))].slice(0, 6) : [null];
  const xs = [...new Set(rows.map((r) => String(r[x])))];
  const series = spec.color ? groups.map((g) => ({ name: String(g), key: spec.y, pts: xs.map((xv) => rows.find((r) => String(r[x]) === xv && String(r[spec.color]) === g)) })) : ys.map((k) => ({ name: k, key: k, pts: xs.map((xv) => rows.find((r) => String(r[x]) === xv)) }));
  const stacked = spec.mark === "stacked_area";
  const vals = series.flatMap((s) => s.pts.map((p) => num(p?.[s.key])));
  const totals = stacked ? xs.map((_, i) => series.reduce((t, s) => t + num(s.pts[i]?.[s.key]), 0)) : [];
  const max = Math.max(...(stacked ? totals : vals), 0); const min = stacked ? 0 : Math.min(...vals, area ? 0 : Infinity);
  const m = { l: 52, r: 10, t: 10, b: 24 }; const iw = w - m.l - m.r; const ih = height - m.t - m.b;
  const px = (i: number) => m.l + (xs.length === 1 ? iw / 2 : (i / (xs.length - 1)) * iw);
  const lo = isFinite(min) ? min : 0; const py = (v: number) => m.t + ih - ((v - lo) / ((max - lo) || 1)) * ih;
  const acc = xs.map(() => 0);
  const paths = series.map((s) => {
    const pts = s.pts.map((p, i) => { const v = num(p?.[s.key]); const base = acc[i]; if (stacked) acc[i] += v; return [px(i), py(stacked ? base + v : v), py(base)] as const; });
    return { name: s.name, line: pts.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(""), area: pts.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join("") + pts.slice().reverse().map((p) => `L${p[0].toFixed(1)},${p[2].toFixed(1)}`).join("") + "Z" };
  });
  const an = (anomalies ?? spec.annotations ?? []) as any[];
  const band = an[0]?.expected_low !== undefined ? [num(an[0].expected_low), num(an[0].expected_high)] : null;
  const money = isMoney(result, spec.y);
  const lab = (v: number) => (money ? compact(v, ccy) : v.toLocaleString());
  const [hover, setHover] = useState<number | null>(null);
  const hi = xs.length > 1 ? 1 : 0; void hi;
  return (
    <div ref={ref} className="relative w-full" style={{ height }}>
      <svg width={w} height={height} role="img" aria-label={`${spec.mark.replace("_", " ")} chart of ${spec.y} by ${x}`} onMouseLeave={() => setHover(null)}
        onMouseMove={(e) => { const r = (e.currentTarget as SVGElement).getBoundingClientRect(); const i = Math.round(((e.clientX - r.left - m.l) / iw) * (xs.length - 1)); setHover(Math.min(xs.length - 1, Math.max(0, i))); }}>
        {ticks(lo, max).map((t, i) => <g key={i}><line x1={m.l} x2={w - m.r} y1={py(t)} y2={py(t)} stroke="#E3E8E2" /><text x={m.l - 6} y={py(t) + 4} textAnchor="end" className="ai-ax">{lab(t)}</text></g>)}
        {band && <rect x={m.l} width={iw} y={py(band[1])} height={Math.max(0, py(band[0]) - py(band[1]))} fill="#F1F9EF" />}
        {[0, Math.floor((xs.length - 1) / 2), xs.length - 1].filter((v, i, a) => a.indexOf(v) === i).map((i) => <text key={i} x={px(i)} y={height - 6} textAnchor={i === 0 ? "start" : i === xs.length - 1 ? "end" : "middle"} className="ai-ax">{xs[i]}</text>)}
        {paths.map((p, i) => <g key={p.name}>{(area || stacked) && <path d={p.area} fill={SERIES[i % 6]} opacity={stacked ? 0.85 : 0.14} />}{!stacked && <path d={p.line} fill="none" stroke={SERIES[i % 6]} strokeWidth={2} strokeLinejoin="round" />}</g>)}
        {an.map((a, i) => { const xi = xs.indexOf(String(a.x ?? a[x])); if (xi < 0) return null; const v = num(series[0].pts[xi]?.[series[0].key]); return (
          <g key={i} className="cursor-pointer" onClick={() => onPoint?.({ x: xs[xi], value: v, factId: a.fact })} role="button" tabIndex={0} aria-label={`Unusual point on ${xs[xi]}. Ask why.`} onKeyDown={(e) => e.key === "Enter" && onPoint?.({ x: xs[xi], value: v, factId: a.fact })}>
            <circle cx={px(xi)} cy={py(v)} r={9} fill="none" stroke="#E8590C" strokeWidth={1.5} /><circle cx={px(xi)} cy={py(v)} r={4} fill="#E8590C" /></g>); })}
        {hover !== null && <g><line x1={px(hover)} x2={px(hover)} y1={m.t} y2={m.t + ih} stroke="#334155" strokeDasharray="3 3" /><circle cx={px(hover)} cy={py(num(series[0].pts[hover]?.[series[0].key]))} r={4} fill="#2E7D25" /></g>}
        {spec.sparkline && null}
      </svg>
      {hover !== null && <div className="ai-tip" style={{ left: Math.min(w - 150, Math.max(0, px(hover) - 60)), top: 0 }}><b>{xs[hover]}</b>{series.map((s, i) => <div key={s.name}><span style={{ color: SERIES[i % 6] }}>●</span> {spec.color ? s.name : ""} {lab(num(s.pts[hover]?.[s.key]))}</div>)}</div>}
      {series.length > 1 && <Legend items={series.map((s, i) => ({ name: s.name, color: SERIES[i % 6] }))} />}
    </div>
  );
}
function Legend({ items }: { items: { name: string; color: string }[] }) { return <div className="mt-1 flex flex-wrap gap-x-3 text-xs text-ink-muted">{items.map((i) => <span key={i.name}><span style={{ color: i.color }}>●</span> {i.name}</span>)}</div>; }

// ---- bars --------------------------------------------------------------------------------------------------------------------------------------
function BarChart({ spec, result, height, onPoint }: P) {
  const [ref, w] = useWidth(); const ccy = ccyOf(result); const money = isMoney(result, spec.y);
  const horizontal = spec.mark === "horizontal_bar" || (spec.mark === "bar" && result.rows.length > 6);
  const stacked = spec.mark === "stacked_bar"; const grouped = spec.mark === "grouped_bar";
  let rows = result.rows.slice();
  if (spec.sort !== undefined || horizontal) rows = [...rows].sort((a, b) => num(b[spec.y]) - num(a[spec.y]));
  if (spec.mark === "bar" && !horizontal && (result.columns.find((c) => c.name === spec.x)?.name ?? "").match(/day|week|month|quarter|year/)) rows = [...rows].sort((a, b) => String(a[spec.x]).localeCompare(String(b[spec.x])));
  rows = topN(rows, spec.y, spec.x, spec.top_n ?? 12);
  const cats = [...new Set(rows.map((r) => String(r[spec.x])))];
  const groups = spec.color ? [...new Set(rows.map((r) => String(r[spec.color])))].slice(0, 6) : [spec.y, ...(spec.ys ?? [])];
  const val = (cat: string, g: string) => num(rows.find((r) => String(r[spec.x]) === cat && (spec.color ? String(r[spec.color]) === g : true))?.[spec.color ? spec.y : g]);
  const totalOf = (c: string) => groups.reduce((t, g) => t + val(c, g), 0);
  const max = Math.max(...cats.map((c) => (stacked ? totalOf(c) : Math.max(...groups.map((g) => val(c, g))))), 1);
  const lab = (v: number) => (money ? compact(v, ccy) : spec.format === "percent" ? `${v.toFixed(1)}%` : v.toLocaleString());
  const rowH = 26; const H = height ?? (horizontal ? Math.max(120, cats.length * rowH + 8) : 200);
  const m = horizontal ? { l: Math.min(150, Math.max(70, w * 0.3)), r: 56, t: 4, b: 4 } : { l: 48, r: 8, t: 8, b: 40 };
  const iw = w - m.l - m.r; const ih = H - m.t - m.b;
  return (
    <div ref={ref} className="w-full" style={{ height: H }}>
      <svg width={w} height={H} role="img" aria-label={`Bar chart of ${spec.y} by ${spec.x}`}>
        {cats.map((c, i) => {
          const bw = horizontal ? ih / cats.length : iw / cats.length; const pos = (horizontal ? m.t : m.l) + i * bw;
          let acc = 0;
          return (
            <g key={c} className="cursor-pointer" onClick={() => onPoint?.({ x: c, value: totalOf(c) })}>
              {horizontal ? <text x={m.l - 8} y={pos + bw / 2 + 4} textAnchor="end" className="ai-ax">{c.length > 22 ? c.slice(0, 21) + "…" : c}</text> : <text x={pos + bw / 2} y={H - 8} textAnchor="middle" className="ai-ax">{c.length > 10 ? c.slice(0, 9) + "…" : c}</text>}
              {groups.map((g, gi) => {
                const v = val(c, g); const len = (v / max) * (horizontal ? iw : ih); const gw = grouped ? (bw * 0.7) / groups.length : bw * 0.6; const off = grouped ? gi * gw : 0; const base = stacked ? acc : 0; if (stacked) acc += len;
                const color = stacked || grouped || spec.color ? SERIES[gi % 6] : v < 0 ? "#E8590C" : "#2E7D25";
                return horizontal
                  ? <rect key={g} x={m.l + base} y={pos + bw * 0.2 + off} width={Math.max(0, len)} height={gw} rx={3} fill={color} />
                  : <rect key={g} x={pos + bw * 0.2 + off} y={m.t + ih - len - base} width={gw} height={Math.max(0, len)} rx={3} fill={color} />;
              })}
              {horizontal && <text x={m.l + (stacked ? (totalOf(c) / max) * iw : (Math.max(...groups.map((g) => val(c, g))) / max) * iw) + 6} y={pos + bw / 2 + 4} className="ai-num" fontSize={12}>{lab(stacked ? totalOf(c) : val(c, groups[0]))}</text>}
            </g>
          );
        })}
      </svg>
      {(stacked || grouped || spec.color) && groups.length > 1 && <Legend items={groups.map((g, i) => ({ name: g, color: SERIES[i % 6] }))} />}
    </div>
  );
}

// ---- treemap (VIS-08) --------------------------------------------------------------------------------------------------------------------------
type Rect = { x: number; y: number; w: number; h: number };
function squarify(items: { k: string; v: number }[], r: Rect): (Rect & { k: string; v: number })[] {
  const out: (Rect & { k: string; v: number })[] = []; const total = items.reduce((t, i) => t + i.v, 0) || 1;
  let rest = items.map((i) => ({ ...i, a: (i.v / total) * r.w * r.h })); let box = { ...r };
  while (rest.length) {
    const side = Math.min(box.w, box.h); let row = [rest[0]]; let sum = rest[0].a;
    const worst = (rw: typeof row, s: number) => { const mx = Math.max(...rw.map((i) => i.a)); const mn = Math.min(...rw.map((i) => i.a)); return Math.max((side * side * mx) / (s * s), (s * s) / (side * side * mn)); };
    for (let i = 1; i < rest.length; i++) { const next = [...row, rest[i]]; const ns = sum + rest[i].a; if (worst(next, ns) <= worst(row, sum)) { row = next; sum = ns; } else break; }
    const thick = sum / side; let off = 0;
    for (const it of row) { const len = it.a / thick; out.push(box.w >= box.h ? { x: box.x, y: box.y + off, w: thick, h: len, k: it.k, v: it.v } : { x: box.x + off, y: box.y, w: len, h: thick, k: it.k, v: it.v }); off += len; }
    box = box.w >= box.h ? { x: box.x + thick, y: box.y, w: box.w - thick, h: box.h } : { x: box.x, y: box.y + thick, w: box.w, h: box.h - thick };
    rest = rest.slice(row.length);
  }
  return out;
}
function Treemap({ spec, result, height = 260, onPoint }: P) {
  const [ref, w] = useWidth(); const ccy = ccyOf(result);
  const v = spec.value ?? spec.y; const items = topN(result.rows, v, spec.x, spec.top_n ?? 12).map((r) => ({ k: String(r[spec.x]), v: Math.max(0, num(r[v])) })).filter((i) => i.v > 0).sort((a, b) => b.v - a.v);
  const rects = squarify(items, { x: 0, y: 0, w, h: height });
  return (
    <div ref={ref} className="w-full" style={{ height }}>
      <svg width={w} height={height} role="img" aria-label={`Treemap of ${v} by ${spec.x}`}>
        {rects.map((r, i) => { const shade = GREEN[Math.min(4, Math.floor((i / Math.max(1, rects.length)) * 5))]; const dark = i < Math.ceil(rects.length * 0.4); return (
          <g key={r.k} className="cursor-pointer" onClick={() => onPoint?.({ x: r.k, value: r.v })}>
            <rect x={r.x + 1} y={r.y + 1} width={Math.max(0, r.w - 2)} height={Math.max(0, r.h - 2)} rx={6} fill={shade} />
            {r.w > 70 && r.h > 34 && <><text x={r.x + 10} y={r.y + 20} fill={dark ? "#fff" : "#1C2B1A"} fontSize={12} fontWeight={500}>{r.k.length > r.w / 7 ? r.k.slice(0, Math.floor(r.w / 7)) + "…" : r.k}</text><text x={r.x + 10} y={r.y + 40} fill={dark ? "#fff" : "#1C2B1A"} className="ai-num" fontSize={15}>{compact(r.v, ccy)}</text></>}
          </g>); })}
      </svg>
    </div>
  );
}

// ---- bullet (VIS-09) ---------------------------------------------------------------------------------------------------------------------------
function Bullet({ spec, result, onPoint }: P) {
  const [ref, w] = useWidth(); const ccy = ccyOf(result);
  const rows = topN(result.rows.filter((r) => num(r[spec.target]) > 0), spec.y, spec.x, 99).sort((a, b) => num(a[spec.y]) / num(a[spec.target]) - num(b[spec.y]) / num(b[spec.target])).slice(0, spec.top_n ?? 8);
  const L = Math.min(150, w * 0.3); const R = 110; const bw = w - L - R;
  const max = Math.max(...rows.map((r) => Math.max(num(r[spec.y]), num(r[spec.target]))), 1);
  return (
    <div ref={ref} className="w-full" role="list" aria-label="Balance against target">
      {rows.map((r) => { const a = num(r[spec.y]); const t = num(r[spec.target]); const below = a < t; return (
        <div role="listitem" key={String(r[spec.x])} className="flex cursor-pointer items-center gap-2 py-1" onClick={() => onPoint?.({ x: String(r[spec.x]), value: a })} style={{ height: 30 }}>
          <span className="truncate text-xs" style={{ width: L }} title={String(r[spec.x])}>{String(r[spec.x])}</span>
          <svg width={bw} height={14} aria-hidden><rect width={bw} height={14} rx={7} fill="#E8EFE6" /><rect width={Math.max(2, (a / max) * bw)} height={14} rx={7} fill={below ? "#E8590C" : "#2E7D25"} /><rect x={(t / max) * bw - 1.5} y={-2} width={3} height={18} fill="#1C2B1A" /></svg>
          <span className="ai-num text-xs" style={{ width: R }}>{compact(a, ccy)} / {compact(t, ccy)}</span>
        </div>); })}
      {!rows.length && <p className="text-sm text-ink-muted">No accounts have a target set.</p>}
    </div>
  );
}

// ---- waterfall (VIS-14) ------------------------------------------------------------------------------------------------------------------------
function Waterfall({ spec, result, height = 260, onPoint }: P) {
  const [ref, w] = useWidth();
  const items = result.rows.map((r) => ({ label: String(r.label ?? r[spec.x]), amount: num(r.amount ?? r[spec.y]), total: r.kind === "total" }));
  let run = 0; const bars = items.map((it) => { if (it.total) { run = it.amount; return { ...it, from: 0, to: it.amount }; } const from = run; run += it.amount; return { ...it, from, to: run }; });
  const lo = Math.min(0, ...bars.flatMap((b) => [b.from, b.to])); const hi = Math.max(...bars.flatMap((b) => [b.from, b.to]), 1);
  const m = { l: 8, r: 8, t: 22, b: 44 }; const ih = height - m.t - m.b; const bw = (w - m.l - m.r) / bars.length; const py = (v: number) => m.t + ih - ((v - lo) / ((hi - lo) || 1)) * ih;
  const ccy = ccyOf(result);
  return (
    <div ref={ref} className="w-full" style={{ height }}>
      <svg width={w} height={height} role="img" aria-label="Cash waterfall">
        {bars.map((b, i) => { const x = m.l + i * bw; const top = py(Math.max(b.from, b.to)); const h = Math.max(2, Math.abs(py(b.from) - py(b.to))); const color = b.total ? "#334155" : b.amount >= 0 ? "#2E7D25" : "#E8590C"; return (
          <g key={i} className="cursor-pointer" onClick={() => onPoint?.({ x: b.label, value: b.amount })}>
            {i < bars.length - 1 && <line x1={x + bw * 0.78} x2={x + bw * 1.22} y1={py(b.to)} y2={py(b.to)} stroke="#94A3B8" strokeDasharray="3 3" />}
            <rect x={x + bw * 0.22} y={top} width={bw * 0.56} height={h} rx={3} fill={color} />
            <text x={x + bw / 2} y={top - 6} textAnchor="middle" className="ai-num" fontSize={11}>{compact(b.amount, ccy, !b.total)}</text>
            <text x={x + bw / 2} y={height - 24} textAnchor="middle" className="ai-ax">{b.label.length > 12 ? b.label.slice(0, 11) + "…" : b.label}</text>
          </g>); })}
      </svg>
    </div>
  );
}

// ---- sankey (VIS-11) ---------------------------------------------------------------------------------------------------------------------------
function Sankey({ spec, result, height = 260 }: P) {
  const [ref, w] = useWidth(); const ccy = ccyOf(result);
  const links = result.rows.map((r) => ({ s: String(r[spec.source]), t: String(r[spec.to]), v: num(r[spec.value ?? spec.y]) })).filter((l) => l.v > 0);
  const srcs = [...new Set(links.map((l) => l.s))]; const dsts = [...new Set(links.map((l) => l.t))];
  const tot = links.reduce((t, l) => t + l.v, 0) || 1; const pad = 8; const L = 110; const R = 110; const nodeW = 10;
  const layout = (names: string[], side: "s" | "t") => { let y = 4; const avail = height - 8 - pad * names.length; return Object.fromEntries(names.map((n) => { const v = links.filter((l) => l[side] === n).reduce((t, l) => t + l.v, 0); const h = Math.max(6, (v / tot) * avail); const o = { y, h, used: 0 }; y += h + pad; return [n, o]; })); };
  const A = layout(srcs, "s"); const B = layout(dsts, "t");
  return (
    <div ref={ref} className="w-full" style={{ height }}>
      <svg width={w} height={height} role="img" aria-label="Flows between entities">
        {links.map((l, i) => { const a = A[l.s]; const b = B[l.t]; const th = Math.max(1.5, (l.v / tot) * (height - 8 - pad * srcs.length)); const y1 = a.y + a.used + th / 2; const y2 = b.y + b.used + th / 2; a.used += th; b.used += th; const x1 = L + nodeW; const x2 = w - R - nodeW; const mx = (x1 + x2) / 2;
          return <path key={i} d={`M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`} fill="none" stroke={/master|concentration/i.test(l.t) ? "#54B848" : "#334155"} strokeOpacity={0.35} strokeWidth={th}><title>{`${l.s} to ${l.t}: ${compact(l.v, ccy)}`}</title></path>; })}
        {srcs.map((n) => <g key={n}><rect x={L} y={A[n].y} width={nodeW} height={A[n].h} fill="#1C2B1A" rx={2} /><text x={L - 6} y={A[n].y + A[n].h / 2 + 4} textAnchor="end" className="ai-ax">{n.length > 16 ? n.slice(0, 15) + "…" : n}</text></g>)}
        {dsts.map((n) => <g key={n}><rect x={w - R - nodeW} y={B[n].y} width={nodeW} height={B[n].h} fill="#1C2B1A" rx={2} /><text x={w - R + 4} y={B[n].y + B[n].h / 2 + 4} className="ai-ax">{n.length > 16 ? n.slice(0, 15) + "…" : n}</text></g>)}
      </svg>
    </div>
  );
}

// ---- calendar heatmap, gauge, scatter, KPI, table ---------------------------------------------------------------------------------------------
function CalendarHeat({ spec, result, height = 170 }: P) {
  const [ref, w] = useWidth(); const byDay = new Map(result.rows.map((r) => [String(r[spec.x]).slice(0, 10), num(r[spec.y])])); const days = [...byDay.keys()].sort();
  if (!days.length) return <p className="text-sm text-ink-muted">No data for this period.</p>;
  const start = new Date(days[0]); start.setDate(start.getDate() - ((start.getDay() + 6) % 7)); const end = new Date(days[days.length - 1]);
  const weeks = Math.ceil((end.getTime() - start.getTime()) / 864e5 / 7) + 1; const cell = Math.min(18, Math.max(8, Math.floor((w - 20) / weeks))); const max = Math.max(...byDay.values(), 1);
  return (
    <div ref={ref} className="w-full overflow-x-auto" style={{ height }}>
      <svg width={weeks * (cell + 2) + 10} height={7 * (cell + 2) + 6} role="img" aria-label="Calendar heat map">
        {Array.from({ length: weeks * 7 }, (_, i) => { const d = new Date(start); d.setDate(d.getDate() + i); const k = d.toISOString().slice(0, 10); const v = byDay.get(k); const level = v === undefined ? -1 : Math.min(4, Math.floor((v / max) * 4.99)); return <rect key={i} x={Math.floor(i / 7) * (cell + 2)} y={(i % 7) * (cell + 2)} width={cell} height={cell} rx={3} fill={level < 0 ? "#F4F7F3" : GREEN[4 - level]}><title>{`${k}: ${v === undefined ? "no data" : compact(v)}`}</title></rect>; })}
      </svg>
    </div>
  );
}
function Gauge({ result, spec }: P) { const v = num(result.rows[0]?.[spec.value ?? spec.y]); const t = num(result.rows[0]?.[spec.target]) || v || 1; const pct = Math.max(0, Math.min(1, v / t)); return <div role="meter" aria-valuenow={v} aria-valuemin={0} aria-valuemax={t}><div className="h-3 rounded-full bg-green-100"><div className="h-3 rounded-full" style={{ width: `${pct * 100}%`, background: pct < 1 ? "#E8590C" : "#2E7D25" }} /></div><p className="ai-num mt-1 text-sm">{compact(v)} of {compact(t)}</p></div>; }
function Scatter({ spec, result, height = 220, onPoint }: P) {
  const [ref, w] = useWidth(); const xs = result.rows.map((r) => num(r[spec.x])); const ys = result.rows.map((r) => num(r[spec.y])); const mx = Math.max(...xs, 1); const my = Math.max(...ys, 1);
  return <div ref={ref} className="w-full" style={{ height }}><svg width={w} height={height} role="img" aria-label="Scatter plot"><rect x={30} y={4} width={w - 36} height={height - 28} fill="none" stroke="#E3E8E2" />{result.rows.map((r, i) => <circle key={i} className="cursor-pointer" cx={30 + (xs[i] / mx) * (w - 36)} cy={height - 24 - (ys[i] / my) * (height - 28)} r={4} fill="#2E7D25" opacity={0.7} onClick={() => onPoint?.({ x: String(r[spec.x]), value: ys[i] })}><title>{`${compact(xs[i])}, ${compact(ys[i])}`}</title></circle>)}</svg></div>;
}

export function Spark({ values, color = "#54B848", w = 120, h = 34 }: { values: number[]; color?: string; w?: number; h?: number }) {
  if (values.length < 2) return null; const mn = Math.min(...values); const mx = Math.max(...values); const px = (i: number) => 3 + (i / (values.length - 1)) * (w - 6); const py = (v: number) => h - 4 - ((v - mn) / ((mx - mn) || 1)) * (h - 8);
  return <svg width={w} height={h} aria-hidden><path d={values.map((v, i) => `${i ? "L" : "M"}${px(i)},${py(v)}`).join("")} fill="none" stroke={color} strokeWidth={2} /><circle cx={px(values.length - 1)} cy={py(values[values.length - 1])} r={3.5} fill={color} /></svg>;
}

export function KpiTile({ title, factId, deltaFactId, spark, caption }: { title: string; factId?: string; deltaFactId?: string; spark?: number[]; caption?: ReactNode }) {
  return (
    <div className="flex h-full flex-col justify-between">
      <p className="text-xs font-medium text-ink-muted">{title}</p>
      <div className="flex items-end justify-between gap-2">
        <div><p className="ai-kpi ai-num">{factId ? <KpiValue id={factId} /> : "–"}</p>{deltaFactId && <p className="mt-0.5 text-sm"><Chip id={deltaFactId} mod="delta" /> <Chip id={deltaFactId} mod="pct" /></p>}</div>
        {spark && spark.length > 1 && <Spark values={spark} />}
      </div>
      {caption && <p className="mt-1 text-xs text-ink-muted">{caption}</p>}
    </div>
  );
}
function KpiValue({ id }: { id: string }) { return <Chip id={id} />; }

function Tbl({ result, columns, max = 12 }: { result: ResultData; columns?: string[]; max?: number }) {
  const cols = (columns?.length ? columns : result.columns.filter((c) => !c.name.endsWith("__prev") && c.name !== "fact").map((c) => c.name)).slice(0, 7); const meta = Object.fromEntries(result.columns.map((c) => [c.name, c]));
  const cell = (c: string, v: any) => (v === null || v === undefined ? "–" : meta[c]?.money ? compact(num(v), ccyOf(result)) : meta[c]?.pct ? `${Number(v).toFixed(1)}%` : String(v));
  return (
    <div className="max-h-72 overflow-auto"><table className="w-full text-sm"><thead><tr>{cols.map((c) => <th key={c} scope="col" className={`sticky top-0 bg-white py-1.5 pr-3 text-xs font-medium text-ink-muted ${meta[c]?.money || meta[c]?.pct ? "text-right" : "text-left"}`}>{meta[c]?.label ?? c}</th>)}</tr></thead>
      <tbody>{result.rows.slice(0, max * 4).map((r, i) => <tr key={i} className="border-t border-line">{cols.map((c) => <td key={c} className={`py-1.5 pr-3 ${meta[c]?.money || meta[c]?.pct ? "ai-num text-right" : ""}`}>{cell(c, r[c])}</td>)}</tr>)}</tbody></table>
      {result.row_count > result.rows.length && <p className="mt-1 text-xs text-ink-muted">Showing {result.rows.length} of {result.row_count} rows.</p>}</div>
  );
}

/** Draw one chart. Unknown or unsuitable marks fall back to a table so a widget never fails to render. */
/** Backstop for charts saved before the server fitted columns: labels come from a category column, bar lengths from a number column. */
export function fitColumns(spec: any, result: ResultData): any {
  const kind = (n?: string) => result.columns.find((c) => c.name === n)?.kind;
  if (kind(spec.x) === "measure" && kind(spec.y) === "dimension") return { ...spec, x: spec.y, y: spec.x };
  return spec;
}

export function Mark({ spec: raw, result, height, onPoint, anomalies }: P) {
  if (!result.rows.length) return <p className="py-6 text-center text-sm text-ink-muted">No data for this period and filters.</p>;
  const spec = fitColumns(raw, result);
  const p = { spec, result, height, onPoint, anomalies };
  switch (spec.mark) {
    case "line": case "area": case "stacked_area": return <LineChart {...p} area={spec.mark === "area"} />;
    case "small_multiples": {
      const groups = [...new Set(result.rows.map((r) => String(r[spec.facet ?? spec.color])))].slice(0, 6);
      return <div className="grid gap-3 sm:grid-cols-2">{groups.map((g) => <div key={g}><p className="text-xs font-medium">{g}</p><LineChart {...p} spec={{ ...spec, mark: "line", color: undefined }} result={{ ...result, rows: result.rows.filter((r) => String(r[spec.facet ?? spec.color]) === g) }} height={120} /></div>)}</div>;
    }
    case "bar": case "horizontal_bar": case "stacked_bar": case "grouped_bar": return <BarChart {...p} />;
    case "treemap": return <Treemap {...p} />;
    case "bullet": return <Bullet {...p} />;
    case "waterfall": return <Waterfall {...p} />;
    case "sankey": return spec.source && spec.to ? <Sankey {...p} /> : <Tbl result={result} />;
    case "heatmap_calendar": return <CalendarHeat {...p} />;
    case "gauge": return <Gauge {...p} />;
    case "scatter": return <Scatter {...p} />;
    default: return <Tbl result={result} />;
  }
}
export { Tbl as ResultTable };
void useMemo;
