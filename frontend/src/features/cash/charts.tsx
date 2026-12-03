import { useMemo, useState } from "react";
import { compact } from "@/features/ai/Marks";

/** Cash Flow Studio visuals (SPEC_CASH_PROJECTION 7, docs/mockups/CashFlowStudio.html). Plain SVG, tokens for colour, values from the engine only. */

export interface Series { expected: string[]; p10: string[]; p50: string[]; p90: string[]; breach_bps: number[]; low: string; low_week: number; peak_bps: number; peak_week: number }
export interface Week { n: number; start: string; label: string }

const n = (v: string | number | null | undefined) => (v == null ? 0 : typeof v === "number" ? v : Number(v));
const pct = (bps: number) => (bps < 100 ? "<1%" : `${Math.round(bps / 100)}%`);
const M = (v: number) => compact(v);

function scale(lo: number, hi: number, top: number, h: number) {
  const step = niceStep((hi - lo) / 5);
  const T = Math.ceil(hi / step) * step, B = Math.floor(lo / step) * step;
  return { T, B, step, y: (v: number) => top + ((T - v) / (T - B || 1)) * h };
}
function niceStep(raw: number) {
  const p = Math.pow(10, Math.floor(Math.log10(Math.max(raw, 1))));
  const f = raw / p;
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * p;
}

/** CV-01 fan chart and CV-02 paths. */
export function FanChart({ weeks, base, scenario, actuals, buffer, view, paths }: {
  weeks: Week[]; base: Series; scenario?: Series | null; actuals: { week_start: string; balance: string | null }[]; buffer: number; view: "band" | "paths"; paths?: string[][];
}) {
  const [hover, setHover] = useState<number | null>(null);
  const cur = scenario ?? base;
  const A = actuals.map((a) => n(a.balance));
  const W = weeks.length, NA = A.length;
  const opening = A.length ? A[A.length - 1] : n(cur.expected[0]);
  const vals = [...cur.p10.map(n), ...cur.p90.map(n), ...base.expected.map(n), ...A, buffer, ...(view === "paths" && paths ? paths.flat().map(n) : [])].filter((v) => Number.isFinite(v));
  const s = scale(Math.min(...vals) * 0.995, Math.max(...vals) * 1.005, 20, 290);
  const x0 = 70, x1 = 880, X = (i: number) => x0 + (i + NA) * ((x1 - x0) / (W + NA - 1 || 1));
  const tx = X(-1);
  const line = (arr: number[], from = tx, fromV = opening) => `M${from},${s.y(fromV).toFixed(1)} ` + arr.map((v, i) => `L${X(i).toFixed(1)},${s.y(v).toFixed(1)}`).join(" ");
  const band = `M${tx},${s.y(opening)} ` + cur.p90.map((v, i) => `L${X(i)},${s.y(n(v)).toFixed(1)}`).join(" ") + " " + [...cur.p10].reverse().map((v, k) => `L${X(W - 1 - k)},${s.y(n(v)).toFixed(1)}`).join(" ") + " Z";
  const li = cur.low_week - 1, lowV = n(cur.low), below = lowV < buffer;
  const mx = X(li), my = s.y(lowV);
  const bx = Math.min(Math.max(mx - 85, x0), x1 - 180), by = my > 200 ? my - 62 : my + 16;
  const ticks: number[] = []; for (let v = s.B; v <= s.T + 1; v += s.step) ticks.push(v);
  const h = hover;
  return (
    <div className="relative">
      <svg viewBox="0 0 900 360" width="100%" role="img" className="cf-ease" aria-label={`Projected cash for ${W} weeks with an 80 percent range, against a buffer of ${M(buffer)}. Lowest expected point ${M(lowV)} in week ${cur.low_week}.`}
        onMouseLeave={() => setHover(null)} onMouseMove={(e) => {
          const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect(); const px = ((e.clientX - r.left) / r.width) * 900;
          let best = 0; for (let i = 0; i < W; i++) if (Math.abs(X(i) - px) < Math.abs(X(best) - px)) best = i; setHover(px > tx ? best : null);
        }}>
        {ticks.map((v) => <g key={v}><line x1={x0} x2={x1} y1={s.y(v)} y2={s.y(v)} stroke="var(--cash-grid)" /><text x={x0 - 8} y={s.y(v) + 4} textAnchor="end" fill="var(--ink-muted)" className="ai-num" fontSize={11}>{M(v)}</text></g>)}
        {buffer > 0 && <>
          <rect x={x0} y={s.y(buffer)} width={x1 - x0} height={Math.max(0, s.y(s.B) - s.y(buffer))} fill="var(--cash-buffer-zone)" opacity={0.55} />
          <line x1={x0} x2={x1} y1={s.y(buffer)} y2={s.y(buffer)} stroke="var(--cash-buffer)" strokeWidth={2} strokeDasharray="6 5" />
          <text x={x1 - 4} y={s.y(buffer) - 6} textAnchor="end" fill="var(--neg-700)" fontSize={12} fontWeight={600}>Buffer {M(buffer)}</text>
        </>}
        <line x1={tx} x2={tx} y1={14} y2={316} stroke="var(--ink)" strokeDasharray="2 4" /><text x={tx + 6} y={24} fill="var(--ink)" fontSize={11} fontWeight={600}>Today</text>
        {view === "band" ? <path d={band} fill="var(--cash-band)" opacity={0.75} /> :
          (paths ?? []).map((p, k) => <path key={k} d={line(p.map(n))} fill="none" stroke="var(--cash-path)" strokeOpacity={0.22} strokeWidth={1.2} />)}
        {scenario && <path d={line(base.expected.map(n))} fill="none" stroke="var(--cash-ghost)" strokeWidth={2} strokeDasharray="5 4" />}
        {NA > 1 && <path d={A.map((v, i) => `${i ? "L" : "M"}${X(i - NA)},${s.y(v).toFixed(1)}`).join(" ")} fill="none" stroke="var(--ink)" strokeWidth={3} strokeLinejoin="round" />}
        <path d={line(cur.expected.map(n))} fill="none" stroke="var(--green-700)" strokeWidth={3.2} strokeLinejoin="round" strokeLinecap="round" />
        <circle cx={mx} cy={my} r={7} fill={below ? "var(--neg-500)" : "var(--green-900)"} stroke="#fff" strokeWidth={3} />
        <rect x={bx} y={by} width={180} height={44} rx={8} fill={below ? "var(--neg-50)" : "var(--green-50)"} stroke={below ? "#f7c9ad" : "var(--cash-band)"} />
        <text x={bx + 10} y={by + 19} fill={below ? "var(--neg-700)" : "var(--green-900)"} fontSize={13} fontWeight={700} className="ai-num">Low point {M(lowV)}</text>
        <text x={bx + 10} y={by + 35} fill="var(--ink-muted)" fontSize={11}>Week {cur.low_week} · w/c {weeks[li]?.label}</text>
        {Array.from({ length: W + NA }, (_, k) => k - NA).filter((i) => (i + NA) % 2 === 0).map((i) => <text key={i} x={X(i)} y={340} textAnchor="middle" fill="var(--ink-muted)" fontSize={11}>{i < 0 ? `−${-i}w` : weeks[i]?.label}</text>)}
        {h != null && <line x1={X(h)} x2={X(h)} y1={20} y2={310} stroke="var(--line-strong)" />}
      </svg>
      {h != null && (
        <div role="tooltip" className="pointer-events-none absolute top-2 z-10 rounded-lg border border-line bg-white p-2 text-xs shadow" style={{ left: `${Math.min(76, Math.max(4, (X(h) / 900) * 100 - 10))}%` }}>
          <div className="font-semibold">Week {h + 1} · w/c {weeks[h].label}</div>
          <div className="ai-num">Expected {M(n(cur.expected[h]))}</div>
          <div className="ai-num text-ink-muted">Range {M(n(cur.p10[h]))} – {M(n(cur.p90[h]))}</div>
          <div className="ai-num">Chance below buffer {pct(cur.breach_bps[h])}</div>
          {scenario && <div className="ai-num text-ink-muted">Base {M(n(base.expected[h]))}</div>}
        </div>)}
    </div>
  );
}

/** CV-03: breach probability by week; colour steps at 10% and 25%. */
export function BreachStrip({ values, labels, comfort }: { values: number[]; labels: string[]; comfort: number }) {
  const x0 = 60, x1 = 880, bw = (x1 - x0) / Math.max(values.length, 1);
  return (
    <svg viewBox="0 0 900 120" width="100%" role="img" className="cf-ease" aria-label={`Chance of dropping below the buffer by period; highest ${pct(Math.max(...values, 0))}`}>
      {values.map((p, i) => {
        const h = Math.max(2, (p / 10000) * 80), x = x0 + i * bw + 6, c = p >= 2500 ? "var(--neg-500)" : p >= 1000 ? "var(--cash-mid)" : "var(--cash-band)";
        return <g key={i}><rect x={x} y={92 - h} width={bw - 12} height={h} rx={4} fill={c} />
          <text x={x + (bw - 12) / 2} y={86 - h} textAnchor="middle" fill="var(--ink)" fontSize={11} fontWeight={600} className="ai-num">{pct(p)}</text>
          <text x={x + (bw - 12) / 2} y={112} textAnchor="middle" fill="var(--ink-muted)" fontSize={11}>{labels[i]}</text></g>;
      })}
      <line x1={x0} x2={x1} y1={92} y2={92} stroke="var(--cash-axis)" />
      <line x1={x0} x2={x1} y1={92 - (comfort / 10000) * 80} y2={92 - (comfort / 10000) * 80} stroke="var(--neg-700)" strokeDasharray="3 4" opacity={0.5} />
    </svg>
  );
}

const GROUP_COLOR: Record<string, string> = { customers: "var(--green-700)", other_in: "var(--green-300)", suppliers: "var(--neg-500)", payroll: "var(--slate)", tax_debt_capex: "var(--neg-700)" };

/** CV-04: inflows stacked above the axis, outflows below, net as dots. Clicking a segment opens the flows behind it. */
export function MirrorBars({ groups, net, onPick }: { groups: { code: string; label: string; side: string; values: string[] }[]; net: string[]; onPick?: (week: number, group: string) => void }) {
  const W = net.length;
  const inT = Array.from({ length: W }, (_, i) => groups.filter((g) => g.side === "in").reduce((t, g) => t + n(g.values[i]), 0));
  const outT = Array.from({ length: W }, (_, i) => groups.filter((g) => g.side === "out").reduce((t, g) => t + n(g.values[i]), 0));
  const max = Math.max(...inT, ...outT, 1);
  const x0 = 30, bw = (430 - x0) / W, y0 = 130, k = max / 110;
  return (
    <svg viewBox="0 0 440 260" width="100%" role="img" className="cf-ease" aria-label="Weekly inflows above the line and outflows below, by group, with net flow as dots">
      {Array.from({ length: W }, (_, i) => {
        const x = x0 + i * bw + 3, w = bw - 6; let yu = y0, yd = y0;
        return <g key={i}>
          {groups.filter((g) => g.side === "in").map((g) => { const h = n(g.values[i]) / k; yu -= h; return <rect key={g.code} x={x} y={yu} width={w} height={h} fill={GROUP_COLOR[g.code]} onClick={() => onPick?.(i + 1, g.code)} className={onPick ? "cursor-pointer" : ""}><title>{`Week ${i + 1} ${g.label}: ${M(n(g.values[i]))}`}</title></rect>; })}
          {groups.filter((g) => g.side === "out").map((g) => { const h = n(g.values[i]) / k; const r = <rect key={g.code} x={x} y={yd} width={w} height={h} fill={GROUP_COLOR[g.code]} onClick={() => onPick?.(i + 1, g.code)} className={onPick ? "cursor-pointer" : ""}><title>{`Week ${i + 1} ${g.label}: −${M(n(g.values[i]))}`}</title></rect>; yd += h; return r; })}
          <circle cx={x + w / 2} cy={y0 - n(net[i]) / k} r={3.5} fill="#fff" stroke="var(--ink)" strokeWidth={2} />
          {i % 2 === 0 && <text x={x + w / 2} y={252} textAnchor="middle" fill="var(--ink-muted)" fontSize={10}>W{i + 1}</text>}
        </g>;
      })}
      <line x1={x0} x2={430} y1={y0} y2={y0} stroke="var(--ink)" />
    </svg>
  );
}

export const FLOW_LEGEND = [["customers", "Customers"], ["other_in", "Other in"], ["suppliers", "Suppliers"], ["payroll", "Payroll"], ["tax_debt_capex", "Tax, debt, capex"]].map(([c, l]) => ({ c, l, color: GROUP_COLOR[c] }));

/** CV-05: change in the expected low point if each lever is pushed to its limit. */
export function Tornado({ items }: { items: { label: string; delta: string }[] }) {
  const mx = Math.max(...items.map((i) => Math.abs(n(i.delta))), 1), cx = 290;
  const H = Math.max(80, items.length * 34 + 16);
  return (
    <svg viewBox={`0 0 440 ${H}`} width="100%" role="img" aria-label="Sensitivity of the lowest expected cash to each lever">
      <line x1={cx} x2={cx} y1={6} y2={H - 6} stroke="var(--cash-axis)" />
      {items.map((it, i) => { const y = 12 + i * 34, v = n(it.delta), w = (Math.abs(v) / mx) * 95, neg = v < 0;
        return <g key={i}><text x={6} y={y + 15} fill="var(--ink)" fontSize={12}>{it.label.length > 38 ? it.label.slice(0, 37) + "…" : it.label}</text>
          <rect x={neg ? cx - w : cx} y={y} width={Math.max(w, 2)} height={22} rx={5} fill={neg ? "var(--neg-500)" : "var(--green-700)"} />
          <text x={436} y={y + 15} textAnchor="end" fill={neg ? "var(--neg-700)" : "var(--green-900)"} fontSize={12} fontWeight={600} className="ai-num">{(v >= 0 ? "+" : "") + M(v)}</text></g>; })}
    </svg>
  );
}

/** CV-07: previous low → causes → current. */
export function ChangeWaterfall({ from, to, causes }: { from: number; to: number; causes: { label: string; delta: string }[] }) {
  const steps = [{ label: "Earlier view", v: from, total: true }, ...causes.filter((c) => Math.abs(n(c.delta)) >= 1).map((c) => ({ label: c.label, v: n(c.delta), total: false })), { label: "Now", v: to, total: true }];
  let run = 0;
  const bars = steps.map((s) => { const startV = s.total ? 0 : run; const endV = s.total ? s.v : run + s.v; run = s.total ? s.v : run + s.v; return { ...s, a: startV, b: endV }; });
  const lo = Math.min(...bars.map((b) => Math.min(b.a, b.b)).filter((_, i) => !bars[i].total), ...bars.filter((b) => b.total).map((b) => b.b)) * 0.98;
  const hi = Math.max(...bars.map((b) => Math.max(b.a, b.b))) * 1.01;
  const y = (v: number) => 20 + ((hi - v) / (hi - lo || 1)) * 180, bw = 820 / bars.length;
  return (
    <svg viewBox="0 0 900 260" width="100%" role="img" aria-label={`Change from ${M(from)} to ${M(to)} by cause`}>
      {bars.map((b, i) => { const top = y(Math.max(b.total ? b.b : Math.max(b.a, b.b), b.total ? lo : Math.min(b.a, b.b))); const bot = b.total ? y(lo) : y(Math.min(b.a, b.b));
        const yy = b.total ? y(b.b) : top; const hh = b.total ? y(lo) - y(b.b) : bot - top;
        return <g key={i}><rect x={60 + i * bw + 8} y={yy} width={bw - 16} height={Math.max(hh, 2)} rx={4} fill={b.total ? "var(--slate)" : b.v < 0 ? "var(--neg-500)" : "var(--green-700)"} />
          <text x={60 + i * bw + bw / 2} y={yy - 6} textAnchor="middle" fontSize={12} fontWeight={600} className="ai-num" fill="var(--ink)">{b.total ? M(b.v) : (b.v >= 0 ? "+" : "") + M(b.v)}</text>
          <text x={60 + i * bw + bw / 2} y={226} textAnchor="middle" fontSize={11} fill="var(--ink-muted)">{b.label.length > 26 ? b.label.slice(0, 25) + "…" : b.label}</text></g>; })}
    </svg>
  );
}

/** The 14-day view: daily expected line and range against the buffer. */
export function DailyChart({ days, p10, p50, p90, scenario, buffer }: { days: string[]; p10: string[]; p50: string[]; p90: string[]; scenario?: string[]; buffer: number }) {
  const vals = [...p10.map(n), ...p90.map(n), ...(scenario ?? []).map(n), buffer];
  const s = useMemo(() => scale(Math.min(...vals) * 0.995, Math.max(...vals) * 1.005, 20, 230), [vals.join(",")]); // eslint-disable-line react-hooks/exhaustive-deps
  const x0 = 70, x1 = 880, X = (i: number) => x0 + i * ((x1 - x0) / Math.max(days.length - 1, 1));
  const path = (a: string[]) => a.map((v, i) => `${i ? "L" : "M"}${X(i)},${s.y(n(v)).toFixed(1)}`).join(" ");
  const band = path(p90) + " " + [...p10].reverse().map((v, k) => `L${X(days.length - 1 - k)},${s.y(n(v)).toFixed(1)}`).join(" ") + " Z";
  return (
    <svg viewBox="0 0 900 290" width="100%" role="img" aria-label="Daily projected cash for the next fourteen business days">
      <path d={band} fill="var(--cash-band)" opacity={0.75} />
      {buffer > 0 && <line x1={x0} x2={x1} y1={s.y(buffer)} y2={s.y(buffer)} stroke="var(--cash-buffer)" strokeWidth={2} strokeDasharray="6 5" />}
      {scenario && <path d={path(p50)} fill="none" stroke="var(--cash-ghost)" strokeWidth={2} strokeDasharray="5 4" />}
      <path d={path(scenario ?? p50)} fill="none" stroke="var(--green-700)" strokeWidth={3} />
      {days.map((d, i) => (i % 2 === 0 ? <text key={d} x={X(i)} y={276} textAnchor="middle" fontSize={11} fill="var(--ink-muted)">{new Date(d + "T00:00").toLocaleDateString(undefined, { day: "numeric", month: "short" })}</text> : null))}
      {[s.B, (s.B + s.T) / 2, s.T].map((v) => <text key={v} x={x0 - 8} y={s.y(v) + 4} textAnchor="end" fontSize={11} fill="var(--ink-muted)" className="ai-num">{M(v)}</text>)}
    </svg>
  );
}

/** CV-13: a past forecast's band and expected line against what happened. */
export function ForecastVsActual({ weeks }: { weeks: { week_start: string; p10: string; p90: string; expected: string; actual: string | null }[] }) {
  const vals = weeks.flatMap((w) => [n(w.p10), n(w.p90), ...(w.actual ? [n(w.actual)] : [])]);
  const s = scale(Math.min(...vals) * 0.995, Math.max(...vals) * 1.005, 16, 200);
  const x0 = 70, x1 = 880, X = (i: number) => x0 + i * ((x1 - x0) / Math.max(weeks.length - 1, 1));
  const band = weeks.map((w, i) => `${i ? "L" : "M"}${X(i)},${s.y(n(w.p90))}`).join(" ") + " " + [...weeks].reverse().map((w, k) => `L${X(weeks.length - 1 - k)},${s.y(n(w.p10))}`).join(" ") + " Z";
  const act = weeks.map((w, i) => (w.actual ? { x: X(i), y: s.y(n(w.actual)) } : null)).filter(Boolean) as { x: number; y: number }[];
  return (
    <svg viewBox="0 0 900 240" width="100%" role="img" aria-label="Forecast range and expected line against actual week-end balances">
      <path d={band} fill="var(--cash-band)" opacity={0.7} />
      <path d={weeks.map((w, i) => `${i ? "L" : "M"}${X(i)},${s.y(n(w.expected))}`).join(" ")} fill="none" stroke="var(--green-700)" strokeWidth={2.5} strokeDasharray="5 4" />
      {act.length > 1 && <path d={act.map((p, i) => `${i ? "L" : "M"}${p.x},${p.y}`).join(" ")} fill="none" stroke="var(--ink)" strokeWidth={3} />}
      {act.map((p, i) => <circle key={i} cx={p.x} cy={p.y} r={3.5} fill="var(--ink)" />)}
      {weeks.map((w, i) => (i % 2 === 0 ? <text key={w.week_start} x={X(i)} y={230} textAnchor="middle" fontSize={11} fill="var(--ink-muted)">W{i + 1}</text> : null))}
    </svg>
  );
}
