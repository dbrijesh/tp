import clsx from "clsx";
import { Check, ChevronDown, X } from "lucide-react";
import { createContext, forwardRef, useContext, useEffect, useId, useRef, useState, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from "react";
import { parseAmount } from "@/lib/money";

interface FieldProps { label: string; error?: string; help?: ReactNode; required?: boolean; children: (p: { id: string; describedBy?: string; invalid: boolean }) => ReactNode; className?: string; hideLabel?: boolean }

export function Field({ label, error, help, required, children, className, hideLabel }: FieldProps) {
  const id = useId();
  const describedBy = error ? `${id}-err` : help ? `${id}-help` : undefined;
  return (
    <div className={className}>
      <label htmlFor={id} className={clsx("label", hideLabel && "sr-only")}>{label}{required && <span aria-hidden className="text-bad"> *</span>}</label>
      {children({ id, describedBy, invalid: !!error })}
      {error ? <p id={`${id}-err`} role="alert" className="error-text">{error}</p> : help ? <p id={`${id}-help`} className="help-text">{help}</p> : null}
    </div>
  );
}

type TP = InputHTMLAttributes<HTMLInputElement> & { label: string; error?: string; help?: ReactNode; hideLabel?: boolean };
export const TextField = forwardRef<HTMLInputElement, TP>(function TextField({ label, error, help, required, className, hideLabel, ...rest }, ref) {
  return <Field label={label} error={error} help={help} required={required} className={className} hideLabel={hideLabel}>{({ id, describedBy, invalid }) => <input ref={ref} id={id} className="input" aria-invalid={invalid} aria-describedby={describedBy} required={required} {...rest} />}</Field>;
});

export function TextArea({ label, error, help, required, className, ...rest }: TextareaHTMLAttributes<HTMLTextAreaElement> & { label: string; error?: string; help?: ReactNode }) {
  return <Field label={label} error={error} help={help} required={required} className={className}>{({ id, describedBy, invalid }) => <textarea id={id} className="input min-h-[80px]" aria-invalid={invalid} aria-describedby={describedBy} {...rest} />}</Field>;
}

export function SelectField({ label, error, help, required, options, placeholder, className, ...rest }: SelectHTMLAttributes<HTMLSelectElement> & { label: string; error?: string; help?: ReactNode; options: (string | { value: string; label: string })[]; placeholder?: string }) {
  return (
    <Field label={label} error={error} help={help} required={required} className={className}>
      {({ id, describedBy, invalid }) => (
        <select id={id} className="input" aria-invalid={invalid} aria-describedby={describedBy} {...rest}>
          {placeholder !== undefined && <option value="">{placeholder}</option>}
          {options.map((o) => (typeof o === "string" ? <option key={o} value={o}>{o}</option> : <option key={o.value} value={o.value}>{o.label}</option>))}
        </select>
      )}
    </Field>
  );
}

export function CheckField({ label, checked, onChange, help, disabled }: { label: ReactNode; checked: boolean; onChange: (v: boolean) => void; help?: ReactNode; disabled?: boolean }) {
  const id = useId();
  return (
    <div className="flex items-start gap-2">
      <input id={id} type="checkbox" className="mt-1 h-4 w-4 accent-brand-600" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <label htmlFor={id} className="text-sm">{label}{help && <span className="help-text block">{help}</span>}</label>
    </div>
  );
}

/** Amount input: shows what was typed, reports a clean decimal string (or "" while invalid). Blocks letters and negative numbers unless allowed. */
export function AmountField({ label, value, onChange, currency, error, help, required, allowNegative, className, ...rest }: { label: string; value: string; onChange: (v: string) => void; currency?: string; error?: string; help?: ReactNode; required?: boolean; allowNegative?: boolean; className?: string } & Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange">) {
  const [text, setText] = useState(value);
  const [bad, setBad] = useState(false);
  useEffect(() => { if (value !== parseAmount(text) && value !== text) setText(value); }, [value]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <Field label={label} error={error || (bad ? "Enter an amount such as 1,250.00" : undefined)} help={help} required={required} className={className}>
      {({ id, describedBy, invalid }) => (
        <div className="relative">
          <input id={id} inputMode="decimal" className={clsx("input num pr-14")} aria-invalid={invalid} aria-describedby={describedBy} value={text} placeholder="0.00" autoComplete="off"
            onChange={(e) => {
              const t = e.target.value;
              if (!/^[-\d.,\s]*$/.test(t) || (!allowNegative && t.includes("-"))) return;
              setText(t);
              const p = parseAmount(t);
              setBad(t.trim() !== "" && p === null);
              onChange(p ?? "");
            }}
            onBlur={() => { const p = parseAmount(text); if (p !== null) setText(Number(p).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 4 })); }} {...rest} />
          {currency && <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-xs font-medium text-ink-muted">{currency}</span>}
        </div>
      )}
    </Field>
  );
}

export function DateField({ label, value, onChange, error, help, required, min, max, className }: { label: string; value: string; onChange: (v: string) => void; error?: string; help?: ReactNode; required?: boolean; min?: string; max?: string; className?: string }) {
  return <Field label={label} error={error} help={help} required={required} className={className}>{({ id, describedBy, invalid }) => <input id={id} type="date" className="input" aria-invalid={invalid} aria-describedby={describedBy} value={value} min={min} max={max} onChange={(e) => onChange(e.target.value)} />}</Field>;
}

/** Searchable multi-select with checkboxes, used by every filter panel. */
export function MultiSelect({ label, options, value, onChange, className, placeholder = "Any" }: { label: string; options: { value: string; label: string }[]; value: string[]; onChange: (v: string[]) => void; className?: string; placeholder?: string }) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const ref = useRef<HTMLDivElement>(null);
  const id = useId();
  useEffect(() => {
    const h = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, []);
  const shown = options.filter((o) => o.label.toLowerCase().includes(q.toLowerCase()));
  const summary = value.length === 0 ? placeholder : value.length <= 2 ? options.filter((o) => value.includes(o.value)).map((o) => o.label).join(", ") : `${value.length} selected`;
  return (
    <div className={clsx("relative", className)} ref={ref} onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}>
      <span className="label" id={`${id}-l`}>{label}</span>
      <button type="button" className="input flex items-center justify-between text-left" aria-haspopup="listbox" aria-expanded={open} aria-labelledby={`${id}-l ${id}-b`} id={`${id}-b`} onClick={() => setOpen((o) => !o)}>
        <span className={clsx("truncate", value.length === 0 && "text-ink-muted")}>{summary}</span><ChevronDown size={14} aria-hidden />
      </button>
      {open && (
        <div className="absolute z-30 mt-1 max-h-72 w-full min-w-[220px] overflow-auto rounded-lg border border-line bg-surface p-2 shadow-pop" role="listbox" aria-multiselectable="true" aria-labelledby={`${id}-l`}>
          {options.length > 8 && <input className="input mb-2" placeholder="Search" aria-label={`Search ${label}`} value={q} onChange={(e) => setQ(e.target.value)} autoFocus />}
          <div className="mb-1 flex justify-between text-xs"><button type="button" className="text-brand-600 underline" onClick={() => onChange(options.map((o) => o.value))}>All</button><button type="button" className="text-brand-600 underline" onClick={() => onChange([])}>None</button></div>
          {shown.map((o) => {
            const on = value.includes(o.value);
            return (
              <div key={o.value} role="option" aria-selected={on} tabIndex={0} className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 hover:bg-surface-alt"
                onClick={() => onChange(on ? value.filter((v) => v !== o.value) : [...value, o.value])} onKeyDown={(e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); onChange(on ? value.filter((v) => v !== o.value) : [...value, o.value]); } }}>
                <span className={clsx("flex h-4 w-4 items-center justify-center rounded border", on ? "border-brand-600 bg-brand-600 text-white" : "border-line-strong")}>{on && <Check size={12} />}</span>
                <span className="text-sm">{o.label}</span>
              </div>
            );
          })}
          {shown.length === 0 && <p className="p-2 text-xs text-ink-muted">No matches</p>}
        </div>
      )}
    </div>
  );
}

export function Chips({ items, onRemove }: { items: { key: string; label: string }[]; onRemove: (key: string) => void }) {
  if (!items.length) return null;
  return (
    <ul className="flex flex-wrap gap-1.5" aria-label="Active filters">
      {items.map((c) => (
        <li key={c.key} className="chip bg-brand-50 text-brand-800 ring-1 ring-brand-200">
          {c.label}
          <button type="button" className="ml-1 rounded-full p-0.5 hover:bg-brand-100" aria-label={`Remove filter ${c.label}`} onClick={() => onRemove(c.key)}><X size={12} /></button>
        </li>
      ))}
    </ul>
  );
}

const FormCtx = createContext<{ errors: Record<string, string> }>({ errors: {} });
export const FormErrors = FormCtx.Provider;
export const useFormErrors = () => useContext(FormCtx).errors;
