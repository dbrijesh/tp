import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

export const PALETTE = ["#378a2e", "#54b848", "#1d5fa8", "#8a5a00", "#6b4fbb", "#b3261e", "#0f7c8a", "#7a8a2e"];
const axis = { fontSize: 11, fill: "#56655c" };
const fmt = (n: number) => (Math.abs(n) >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : Math.abs(n) >= 1e3 ? `${(n / 1e3).toFixed(0)}K` : String(n));

export function LineArea({ data, x, series, height = 220, area }: { data: any[]; x: string; series: { key: string; label: string; color?: string }[]; height?: number; area?: boolean }) {
  const C = area ? AreaChart : LineChart;
  return (
    <div role="img" aria-label={`Chart of ${series.map((s) => s.label).join(", ")}`} style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        <C data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
          <CartesianGrid stroke="#e3e9e5" strokeDasharray="3 3" vertical={false} />
          <XAxis dataKey={x} tick={axis} tickLine={false} axisLine={{ stroke: "#c9d3cd" }} />
          <YAxis tick={axis} tickLine={false} axisLine={false} tickFormatter={fmt} width={48} />
          <Tooltip formatter={(v: number) => v.toLocaleString("en-US", { maximumFractionDigits: 2 })} />
          {series.length > 1 && <Legend wrapperStyle={{ fontSize: 12 }} />}
          {series.map((s, i) => area
            ? <Area key={s.key} type="monotone" dataKey={s.key} name={s.label} stroke={s.color ?? PALETTE[i]} fill={s.color ?? PALETTE[i]} fillOpacity={0.15} strokeWidth={2} />
            : <Line key={s.key} type="monotone" dataKey={s.key} name={s.label} stroke={s.color ?? PALETTE[i]} strokeWidth={2} dot={false} />)}
        </C>
      </ResponsiveContainer>
    </div>
  );
}

export function Bars({ data, x, series, height = 220, stacked }: { data: any[]; x: string; series: { key: string; label: string; color?: string }[]; height?: number; stacked?: boolean }) {
  return (
    <div role="img" aria-label={`Bar chart of ${series.map((s) => s.label).join(", ")}`} style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
          <CartesianGrid stroke="#e3e9e5" strokeDasharray="3 3" vertical={false} />
          <XAxis dataKey={x} tick={axis} tickLine={false} axisLine={{ stroke: "#c9d3cd" }} />
          <YAxis tick={axis} tickLine={false} axisLine={false} tickFormatter={fmt} width={48} />
          <Tooltip formatter={(v: number) => v.toLocaleString("en-US", { maximumFractionDigits: 2 })} />
          {series.length > 1 && <Legend wrapperStyle={{ fontSize: 12 }} />}
          {series.map((s, i) => <Bar key={s.key} dataKey={s.key} name={s.label} fill={s.color ?? PALETTE[i]} stackId={stacked ? "a" : undefined} radius={stacked ? 0 : [3, 3, 0, 0]} />)}
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

export function Donut({ data, height = 200 }: { data: { name: string; value: number }[]; height?: number }) {
  return (
    <div role="img" aria-label={`Breakdown: ${data.map((d) => `${d.name} ${d.value}`).join(", ")}`} style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        <PieChart>
          <Pie data={data} dataKey="value" nameKey="name" innerRadius="55%" outerRadius="85%" paddingAngle={2}>{data.map((_, i) => <Cell key={i} fill={PALETTE[i % PALETTE.length]} />)}</Pie>
          <Tooltip formatter={(v: number) => v.toLocaleString("en-US", { maximumFractionDigits: 2 })} />
          <Legend wrapperStyle={{ fontSize: 12 }} />
        </PieChart>
      </ResponsiveContainer>
    </div>
  );
}
