import { Filter, RotateCcw } from "lucide-react";
import { useMemo, useState } from "react";
import { useCatalogues, useGet } from "@/api/hooks";
import { CheckField, Chips, MultiSelect, SelectField, TextField, AmountField } from "@/components/ui/Form";
import { DateRangePicker, dateSummary, type DateSpec } from "@/components/ui/DateRange";
import { useStore } from "@/lib/store";

export type Filters = Record<string, any>;
interface FDef { key: string; label: string; type: string; options?: any[]; source?: string }
interface Group { group: string; filters: FDef[] }

/** Options for the "source" lists referenced by the filter catalogue. */
function useSource(source?: string, enabled = true): { value: string; label: string }[] {
  const cat = useCatalogues().data;
  const companies = useStore((s) => s.session?.companies);
  const need = (s: string) => enabled && source === s;
  const accts = useGet<{ items: any[] }>(need("accounts") || need("legal_entities") ? "/accounts/picker" : null, { limit: 200 });
  const groups = useGet<{ items: any[] }>(need("account_groups") ? "/account-groups" : null);
  const books = useGet<{ items: any[] }>(need("books") ? "/books" : null);
  return useMemo(() => {
    switch (source) {
      case "accounts": return (accts.data?.items ?? []).map((a) => ({ value: a.id, label: `${a.label} ••••${a.last4} (${a.currency})` }));
      case "legal_entities": { const m = new Map<string, string>(); (accts.data?.items ?? []).forEach((a) => m.set(a.legal_entity_id, a.legal_entity)); return [...m].map(([value, label]) => ({ value, label })); }
      case "account_groups": return (groups.data?.items ?? []).map((g) => ({ value: g.id, label: g.name }));
      case "books": return (books.data?.items ?? []).map((g) => ({ value: g.id, label: g.name }));
      case "companies": return (companies ?? []).map((c) => ({ value: c.id, label: c.name }));
      case "currencies": return (cat?.misc.currencies ?? []).map((c: string) => ({ value: c, label: c }));
      case "account_categories": return (cat?.accounts.categories ?? []).map((c: any) => ({ value: c.key, label: c.label }));
      case "account_subtypes": return (cat?.accounts.types ?? []).map((t: any) => ({ value: t.subtype, label: t.label }));
      case "bai2": return (cat?.transactions.bai_codes ?? []).map((b: any) => ({ value: b.code, label: `${b.code} ${b.description}` }));
      default: return [];
    }
  }, [source, accts.data, groups.data, books.data, companies, cat]);
}

function Control({ f, value, onChange }: { f: FDef; value: any; onChange: (v: any) => void }) {
  const src = useSource(f.source);
  switch (f.type) {
    case "multi": {
      const opts = f.options ? f.options.map((o) => (typeof o === "string" ? { value: o, label: o.replace(/_/g, " ") } : { value: o.value ?? o.key, label: o.label })) : src;
      return <MultiSelect label={f.label} options={opts} value={value ?? []} onChange={(v) => onChange(v.length ? v : undefined)} />;
    }
    case "select": return <SelectField label={f.label} placeholder="Any" value={value === undefined ? "" : String(value)} options={(f.options ?? []).map((o: any) => (typeof o === "string" ? o : { value: o.value ?? o.key, label: o.label }))} onChange={(e) => onChange(e.target.value === "" ? undefined : e.target.value === "true" ? true : e.target.value === "false" ? false : e.target.value)} />;
    case "bool": return <div className="pt-6"><CheckField label={f.label} checked={!!value} onChange={(v) => onChange(v ? true : undefined)} /></div>;
    case "amount": return <AmountField label={f.label} value={value ?? ""} onChange={(v) => onChange(v || undefined)} />;
    case "number": return <TextField label={f.label} type="number" value={value ?? ""} onChange={(e) => onChange(e.target.value ? Number(e.target.value) : undefined)} />;
    case "time": return <TextField label={f.label} type="time" value={value ?? ""} onChange={(e) => onChange(e.target.value || undefined)} />;
    case "date": return <DateRangePicker label={f.label} value={value ?? {}} onChange={(v) => onChange(Object.values(v).some(Boolean) ? v : undefined)} showField={false} />;
    default: return <TextField label={f.label} value={value ?? ""} onChange={(e) => onChange(e.target.value || undefined)} />;
  }
}

/** Builds the filter UI from a catalogue (TXN-11, PAY-24). `quick` shows the first groups inline and the rest in an expandable panel. */
export function FilterPanel({ groups, value, onChange, date, onDate, dateDomain, quickGroups = 2, extra }: {
  groups: Group[]; value: Filters; onChange: (f: Filters) => void; date?: DateSpec; onDate?: (d: DateSpec) => void; dateDomain?: string; quickGroups?: number; extra?: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const cat = useCatalogues().data;
  const labels = useMemo(() => Object.fromEntries(groups.flatMap((g) => g.filters.map((f) => [f.key, f]))), [groups]);
  const active = Object.entries(value).filter(([k, v]) => v !== undefined && v !== "" && !(Array.isArray(v) && v.length === 0) && labels[k]);
  const chips = [
    ...(date && dateSummary(date, cat?.date) ? [{ key: "__date", label: `Date: ${dateSummary(date, cat?.date)}` }] : []),
    ...active.map(([k, v]) => ({ key: k, label: `${labels[k].label}: ${Array.isArray(v) ? (v.length > 2 ? `${v.length} selected` : v.join(", ")) : typeof v === "object" ? "set" : v === true ? "yes" : String(v)}` })),
  ];
  const set = (k: string, v: any) => { const n = { ...value }; if (v === undefined) delete n[k]; else n[k] = v; onChange(n); };
  return (
    <div className="card mb-3 p-3">
      <div className="flex flex-wrap items-end gap-3">
        {onDate && <div className="min-w-[260px] flex-1"><DateRangePicker value={date ?? {}} onChange={onDate} domain={dateDomain} /></div>}
        {extra}
        <button className="btn" aria-expanded={open} onClick={() => setOpen((o) => !o)}><Filter size={14} aria-hidden /> {open ? "Fewer filters" : "More filters"}{active.length > 0 && <span className="chip bg-brand-100 text-brand-800">{active.length}</span>}</button>
        {chips.length > 0 && <button className="btn btn-ghost" onClick={() => { onChange({}); onDate?.({}); }}><RotateCcw size={14} aria-hidden /> Clear all</button>}
      </div>
      {open && (
        <div className="mt-4 space-y-5 border-t border-line pt-4">
          {groups.map((g) => (
            <fieldset key={g.group}>
              <legend className="mb-2 text-xs font-semibold uppercase tracking-wide text-ink-muted">{g.group}</legend>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
                {g.filters.filter((f) => f.type !== "tree" && f.type !== "date").map((f) => <Control key={f.key + g.group} f={f} value={value[f.key]} onChange={(v) => set(f.key, v)} />)}
              </div>
            </fieldset>
          ))}
        </div>
      )}
      <div className="mt-2"><Chips items={chips} onRemove={(k) => (k === "__date" ? onDate?.({}) : set(k, undefined))} /></div>
    </div>
  );
}
