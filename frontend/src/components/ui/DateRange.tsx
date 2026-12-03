import { useCatalogues } from "@/api/hooks";
import { DateField, Field } from "@/components/ui/Form";

export interface DateSpec { field?: string; preset?: string; from?: string; to?: string; month?: string; quarter?: string; year?: number }

/** Date option picker backed by the 5.5 catalogue: relative, forward-looking and absolute choices, plus the date field to filter on. */
export function DateRangePicker({ value, onChange, domain = "transactions", showField = true, label = "Date", forward = false }: { value: DateSpec; onChange: (v: DateSpec) => void; domain?: string; showField?: boolean; label?: string; forward?: boolean }) {
  const { data } = useCatalogues();
  const d = data?.date;
  const mode = value.preset ? value.preset : value.from || value.to ? "range" : value.month ? "month" : value.year ? "year" : value.quarter ? "quarter" : "";
  const pickers = ["single_date", "range", "month", "quarter", "year"];
  const set = (m: string) => {
    const base = { field: value.field };
    if (!m) return onChange(base);
    if (pickers.includes(m)) return onChange({ ...base, ...(m === "month" ? { month: new Date().toISOString().slice(0, 7) } : m === "year" ? { year: new Date().getFullYear() } : m === "quarter" ? { quarter: `${new Date().getFullYear()}-Q${Math.floor(new Date().getMonth() / 3) + 1}` } : { from: value.from ?? "", to: value.to ?? "" }) });
    onChange({ ...base, preset: m });
  };
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
      <Field label={label}>
        {({ id }) => (
          <select id={id} className="input" value={mode === "range" && !value.from && !value.to ? "range" : mode} onChange={(e) => set(e.target.value)}>
            <option value="">Any date</option>
            <optgroup label="Recent">{d?.relative.map((o: any) => <option key={o.key} value={o.key}>{o.label}</option>)}</optgroup>
            {(forward || domain === "payments") && <optgroup label="Upcoming">{d?.forward.filter((o: any) => o.key !== "custom_future").map((o: any) => <option key={o.key} value={o.key}>{o.label}</option>)}</optgroup>}
            <optgroup label="Specific">{d?.absolute.filter((o: any) => pickers.includes(o.key)).map((o: any) => <option key={o.key} value={o.key}>{o.label}</option>)}</optgroup>
          </select>
        )}
      </Field>
      {showField && (
        <Field label="Date field">
          {({ id }) => <select id={id} className="input" value={value.field ?? ""} onChange={(e) => onChange({ ...value, field: e.target.value || undefined })}>{(d?.fields?.[domain] ?? []).map((o: any, i: number) => <option key={o.key} value={i === 0 ? "" : o.key}>{o.label}</option>)}</select>}
        </Field>
      )}
      {(mode === "range" || mode === "single_date") && (
        <>
          <DateField label="From" value={value.from ?? ""} onChange={(v) => onChange({ ...value, from: v, preset: undefined })} />
          <DateField label="To" value={value.to ?? ""} onChange={(v) => onChange({ ...value, to: v, preset: undefined })} />
        </>
      )}
      {mode === "month" && <Field label="Month">{({ id }) => <input id={id} type="month" className="input" value={value.month ?? ""} onChange={(e) => onChange({ ...value, month: e.target.value })} />}</Field>}
      {mode === "year" && <Field label="Year">{({ id }) => <input id={id} type="number" className="input" min={2000} max={2100} value={value.year ?? ""} onChange={(e) => onChange({ ...value, year: Number(e.target.value) })} />}</Field>}
      {mode === "quarter" && <Field label="Quarter (YYYY-Qn)">{({ id }) => <input id={id} className="input" pattern="\d{4}-Q[1-4]" value={value.quarter ?? ""} onChange={(e) => onChange({ ...value, quarter: e.target.value })} />}</Field>}
    </div>
  );
}

export function dateSummary(v?: DateSpec, cat?: any): string | null {
  if (!v) return null;
  if (v.preset) return [...(cat?.relative ?? []), ...(cat?.forward ?? [])].find((o: any) => o.key === v.preset)?.label ?? v.preset;
  if (v.from || v.to) return `${v.from || "…"} to ${v.to || "…"}`;
  if (v.month) return v.month;
  if (v.year) return String(v.year);
  if (v.quarter) return v.quarter;
  return null;
}
