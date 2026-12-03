import clsx from "clsx";
import { ArrowDown, ArrowUp, ChevronLeft, ChevronRight, Columns3 } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { EmptyState, ErrorState, Skeleton } from "@/components/ui/Layout";

export interface Col<T> {
  key: string; label: string; align?: "left" | "right"; render?: (row: T, i: number) => ReactNode; sortable?: boolean; className?: string;
  defaultHidden?: boolean; total?: ReactNode; sticky?: boolean; title?: (row: T) => string | undefined;
}

export interface Sort { col: string; dir: "asc" | "desc" }

interface Props<T> {
  columns: Col<T>[]; rows: T[] | undefined; rowKey: (r: T) => string; loading?: boolean; error?: unknown; onRetry?: () => void;
  selectable?: boolean; selected?: Set<string>; onSelect?: (s: Set<string>) => void;
  sort?: Sort | null; onSort?: (s: Sort) => void;
  page?: number; pageSize?: number; total?: number; onPage?: (p: number) => void; onPageSize?: (n: number) => void;
  onRowClick?: (r: T) => void; emptyTitle?: string; emptyHint?: ReactNode; caption?: string; storageKey?: string; columnPicker?: boolean;
  totalsLabel?: string; rowClass?: (r: T) => string | undefined; cursorMode?: boolean; hasMore?: boolean; onMore?: () => void; maxHeight?: string;
}

export function DataTable<T>(p: Props<T>) {
  const key = p.storageKey ? `cols:${p.storageKey}` : null;
  const [hidden, setHidden] = useState<Set<string>>(() => {
    try { const s = key && localStorage.getItem(key); if (s) return new Set(JSON.parse(s)); } catch { /* ignore */ }
    return new Set(p.columns.filter((c) => c.defaultHidden).map((c) => c.key));
  });
  const [pickOpen, setPickOpen] = useState(false);
  const pickRef = useRef<HTMLDivElement>(null);
  useEffect(() => { if (key) try { localStorage.setItem(key, JSON.stringify([...hidden])); } catch { /* ignore */ } }, [hidden, key]);
  useEffect(() => {
    const h = (e: MouseEvent) => { if (!pickRef.current?.contains(e.target as Node)) setPickOpen(false); };
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, []);
  const cols = useMemo(() => p.columns.filter((c) => !hidden.has(c.key)), [p.columns, hidden]);
  const rows = p.rows ?? [];
  const allSel = rows.length > 0 && rows.every((r) => p.selected?.has(p.rowKey(r)));
  const hasTotals = cols.some((c) => c.total !== undefined);
  const pages = p.total && p.pageSize ? Math.max(1, Math.ceil(p.total / p.pageSize)) : 1;

  return (
    <div className="card overflow-hidden">
      {(p.columnPicker ?? true) && (
        <div className="flex items-center justify-end gap-2 border-b border-line px-3 py-1.5">
          {p.total !== undefined && <span className="mr-auto text-xs text-ink-muted" aria-live="polite">{p.total.toLocaleString()} {p.total === 1 ? "item" : "items"}</span>}
          <div className="relative" ref={pickRef}>
            <button className="btn btn-ghost btn-sm" aria-expanded={pickOpen} onClick={() => setPickOpen((o) => !o)}><Columns3 size={14} aria-hidden /> Columns</button>
            {pickOpen && (
              <div className="absolute right-0 z-30 mt-1 max-h-72 w-56 overflow-auto rounded-lg border border-line bg-surface p-2 shadow-pop">
                {p.columns.map((c) => (
                  <label key={c.key} className="flex cursor-pointer items-center gap-2 rounded px-2 py-1 text-sm hover:bg-surface-alt">
                    <input type="checkbox" className="accent-brand-600" checked={!hidden.has(c.key)} onChange={(e) => setHidden((h) => { const n = new Set(h); e.target.checked ? n.delete(c.key) : n.add(c.key); return n; })} />{c.label}
                  </label>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
      <div className="overflow-auto" style={{ maxHeight: p.maxHeight }}>
        <table className="w-full min-w-max">
          {p.caption && <caption className="sr-only">{p.caption}</caption>}
          <thead className="sticky top-0 z-10">
            <tr>
              {p.selectable && <th className="th w-8"><input type="checkbox" aria-label="Select all rows" className="accent-brand-600" checked={allSel} onChange={(e) => p.onSelect?.(e.target.checked ? new Set(rows.map(p.rowKey)) : new Set())} /></th>}
              {cols.map((c) => {
                const active = p.sort?.col === c.key;
                return (
                  <th key={c.key} scope="col" className={clsx("th", c.align === "right" && "text-right")} aria-sort={active ? (p.sort!.dir === "asc" ? "ascending" : "descending") : undefined}>
                    {c.sortable && p.onSort ? (
                      <button className="inline-flex items-center gap-1 uppercase tracking-wide hover:text-ink" onClick={() => p.onSort!({ col: c.key, dir: active && p.sort!.dir === "asc" ? "desc" : "asc" })}>
                        {c.label}{active && (p.sort!.dir === "asc" ? <ArrowUp size={12} aria-hidden /> : <ArrowDown size={12} aria-hidden />)}
                      </button>
                    ) : c.label}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => {
              const id = p.rowKey(r);
              return (
                <tr key={id} className={clsx("hover:bg-surface-alt", p.onRowClick && "cursor-pointer", p.selected?.has(id) && "bg-brand-50", p.rowClass?.(r))}
                  onClick={() => p.onRowClick?.(r)} tabIndex={p.onRowClick ? 0 : undefined} onKeyDown={(e) => { if (p.onRowClick && (e.key === "Enter")) p.onRowClick(r); }}>
                  {p.selectable && <td className="td w-8" onClick={(e) => e.stopPropagation()}><input type="checkbox" className="accent-brand-600" aria-label="Select row" checked={!!p.selected?.has(id)} onChange={(e) => { const n = new Set(p.selected); e.target.checked ? n.add(id) : n.delete(id); p.onSelect?.(n); }} /></td>}
                  {cols.map((c) => <td key={c.key} title={c.title?.(r)} className={clsx("td", c.align === "right" && "num", c.className)}>{c.render ? c.render(r, i) : String((r as any)[c.key] ?? "—")}</td>)}
                </tr>
              );
            })}
            {hasTotals && rows.length > 0 && (
              <tr className="bg-surface-alt font-semibold">
                {p.selectable && <td className="td" />}
                {cols.map((c, i) => <td key={c.key} className={clsx("td", c.align === "right" && "num")}>{i === 0 && c.total === undefined ? (p.totalsLabel ?? "Total") : c.total}</td>)}
              </tr>
            )}
          </tbody>
        </table>
        {p.loading && !rows.length && <Skeleton />}
        {!p.loading && p.error ? <ErrorState error={p.error} retry={p.onRetry} /> : null}
        {!p.loading && !p.error && rows.length === 0 && <EmptyState title={p.emptyTitle ?? "Nothing to show"}>{p.emptyHint ?? "Try changing or clearing the filters."}</EmptyState>}
      </div>
      {(p.onPage || p.cursorMode) && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line px-3 py-2 text-xs text-ink-muted">
          {p.cursorMode ? <span>{rows.length.toLocaleString()} loaded</span> : <span>Page {(p.page ?? 0) + 1} of {pages}</span>}
          <div className="flex items-center gap-2">
            {p.onPageSize && <label className="flex items-center gap-1">Rows <select className="input !min-h-0 !w-auto !py-0.5" value={p.pageSize} onChange={(e) => p.onPageSize!(Number(e.target.value))}>{[25, 50, 100, 200].map((n) => <option key={n}>{n}</option>)}</select></label>}
            {p.cursorMode ? <button className="btn btn-sm" disabled={!p.hasMore} onClick={p.onMore}>Load more</button> : (
              <>
                <button className="btn btn-sm" disabled={(p.page ?? 0) <= 0} onClick={() => p.onPage!((p.page ?? 0) - 1)} aria-label="Previous page"><ChevronLeft size={14} /></button>
                <button className="btn btn-sm" disabled={(p.page ?? 0) + 1 >= pages} onClick={() => p.onPage!((p.page ?? 0) + 1)} aria-label="Next page"><ChevronRight size={14} /></button>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
