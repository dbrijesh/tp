import clsx from "clsx";
import { ChevronDown, Search } from "lucide-react";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useGet } from "@/api/hooks";
import { Field } from "@/components/ui/Form";
import { fmtMoney } from "@/lib/money";

interface Opt { id: string; primary: string; secondary?: string; right?: ReactNode; group?: string }

/** Generic searchable single-select with grouped options; used by the account and payee pickers. */
export function SearchSelect({ label, value, onChange, options, onSearch, loading, error, required, placeholder = "Select", help, className, valueLabel }: {
  label: string; value: string; onChange: (id: string, opt?: Opt) => void; options: Opt[]; onSearch?: (q: string) => void; loading?: boolean; error?: string; required?: boolean; placeholder?: string; help?: ReactNode; className?: string; valueLabel?: string;
}) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const ref = useRef<HTMLDivElement>(null);
  const listId = useId();
  const sel = options.find((o) => o.id === value);
  useEffect(() => {
    const h = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, []);
  useEffect(() => { const t = setTimeout(() => onSearch?.(q), 200); return () => clearTimeout(t); }, [q]); // eslint-disable-line react-hooks/exhaustive-deps
  const groups = options.reduce<Record<string, Opt[]>>((a, o) => { (a[o.group ?? ""] ??= []).push(o); return a; }, {});
  return (
    <Field label={label} error={error} help={help} required={required} className={className}>
      {({ id, describedBy, invalid }) => (
        <div className="relative" ref={ref} onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}>
          <button type="button" id={id} className="input flex items-center justify-between text-left" aria-haspopup="listbox" aria-expanded={open} aria-controls={listId} aria-invalid={invalid} aria-describedby={describedBy} onClick={() => setOpen((o) => !o)}>
            <span className={clsx("truncate", !sel && !valueLabel && "text-ink-muted")}>{sel ? `${sel.primary}${sel.secondary ? ` · ${sel.secondary}` : ""}` : valueLabel || placeholder}</span><ChevronDown size={14} aria-hidden />
          </button>
          {open && (
            <div className="absolute z-30 mt-1 w-full min-w-[280px] rounded-lg border border-line bg-surface shadow-pop">
              <div className="relative border-b border-line p-2"><Search size={14} className="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2 text-ink-muted" aria-hidden /><input autoFocus className="input !pl-8" placeholder="Search" aria-label={`Search ${label}`} value={q} onChange={(e) => setQ(e.target.value)} /></div>
              <ul id={listId} role="listbox" aria-label={label} className="max-h-72 overflow-auto p-1">
                {loading && <li className="p-2 text-xs text-ink-muted">Searching…</li>}
                {!loading && options.length === 0 && <li className="p-2 text-xs text-ink-muted">No matches</li>}
                {Object.entries(groups).map(([g, list]) => (
                  <li key={g} role="presentation">
                    {g && <p className="px-2 pb-0.5 pt-2 text-[11px] font-semibold uppercase tracking-wide text-ink-muted">{g}</p>}
                    <ul role="presentation">
                      {list.map((o) => (
                        <li key={o.id} role="option" aria-selected={o.id === value} tabIndex={0} className={clsx("flex cursor-pointer items-center justify-between gap-3 rounded px-2 py-1.5 hover:bg-surface-alt", o.id === value && "bg-brand-50")}
                          onClick={() => { onChange(o.id, o); setOpen(false); }} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onChange(o.id, o); setOpen(false); } }}>
                          <span className="min-w-0"><span className="block truncate text-sm">{o.primary}</span>{o.secondary && <span className="block truncate text-xs text-ink-muted">{o.secondary}</span>}</span>
                          {o.right && <span className="shrink-0 text-xs tabular-nums text-ink-soft">{o.right}</span>}
                        </li>
                      ))}
                    </ul>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </Field>
  );
}

export function AccountPicker({ label, value, onChange, perm = "accounts.view", currency, error, required, help, className, exclude }: { label: string; value: string; onChange: (id: string, a?: any) => void; perm?: string; currency?: string; error?: string; required?: boolean; help?: ReactNode; className?: string; exclude?: string }) {
  const [q, setQ] = useState("");
  const { data, isFetching } = useGet<{ items: any[] }>("/accounts/picker", { q, perm, currency });
  const opts: Opt[] = (data?.items ?? []).filter((a) => a.id !== exclude).map((a) => ({ id: a.id, primary: a.label, secondary: `••••${a.last4} · ${a.currency}`, right: a.available != null ? fmtMoney(a.available, a.currency, { hideCcy: true }) : undefined, group: a.legal_entity }));
  return <SearchSelect label={label} value={value} onChange={(id) => onChange(id, data?.items.find((a) => a.id === id))} options={opts} onSearch={setQ} loading={isFetching} error={error} required={required} help={help} className={className} />;
}

export function PayeePicker({ label, value, onChange, rail, error, required, help, className, status = "active" }: { label: string; value: string; onChange: (id: string, p?: any) => void; rail?: string; error?: string; required?: boolean; help?: ReactNode; className?: string; status?: string }) {
  const [q, setQ] = useState("");
  const { data, isFetching } = useGet<{ items: any[] }>("/payees", { q, rail, status, limit: 50 });
  const opts: Opt[] = (data?.items ?? []).map((p) => ({ id: p.id, primary: p.name, secondary: [p.type, p.country, p.accounts?.[0]?.bank_name].filter(Boolean).join(" · "), right: p.in_cool_off ? "cool-off" : undefined }));
  return <SearchSelect label={label} value={value} onChange={(id) => onChange(id, data?.items.find((p) => p.id === id))} options={opts} onSearch={setQ} loading={isFetching} error={error} required={required} help={help} className={className} />;
}
