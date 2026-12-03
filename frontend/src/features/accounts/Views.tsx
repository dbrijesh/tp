import { ChevronDown, ChevronRight } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { useGet } from "@/api/hooks";
import { Card, ErrorState, Skeleton } from "@/components/ui/Layout";
import { Money } from "@/components/ui/Money";
import { fmtMoney } from "@/lib/money";

function Node({ a, depth }: { a: any; depth: number }) {
  const [open, setOpen] = useState(depth < 1);
  const kids = a.children ?? [];
  return (
    <li>
      <div className="flex items-center justify-between gap-3 rounded px-2 py-1.5 hover:bg-surface-alt" style={{ paddingLeft: 8 + depth * 18 }}>
        <span className="flex min-w-0 items-center gap-1">
          {kids.length ? <button className="rounded p-0.5 hover:bg-surface-sunken" aria-label={open ? "Collapse" : "Expand"} aria-expanded={open} onClick={() => setOpen(!open)}>{open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}</button> : <span className="w-5" />}
          <Link to={`/accounts/${a.id}`} className="truncate text-sm">{a.nickname}</Link><span className="text-xs text-ink-muted">{a.subtype_label} · {a.currency}</span>
        </span>
        <Money value={a.balances?.current_available} ccy={a.currency} />
      </div>
      {open && kids.length > 0 && <ul>{kids.map((k: any) => <Node key={k.id} a={k} depth={depth + 1} />)}</ul>}
    </li>
  );
}

/** company > legal entity > master account > sub-accounts */
export function AccountTree() {
  const { data, isLoading, error } = useGet<any>("/accounts/views/tree");
  if (isLoading) return <Skeleton />;
  if (error) return <ErrorState error={error} />;
  return (
    <div className="space-y-3">
      {data.companies.map((c: any) => (
        <Card key={c.id} title={c.name} pad={false}>
          {c.entities.map((e: any) => (
            <div key={e.id} className="border-b border-line last:border-0"><p className="bg-surface-alt px-4 py-1.5 text-xs font-semibold uppercase tracking-wide text-ink-muted">{e.name}</p>
              <ul className="p-2">{e.accounts.slice(0, 80).map((a: any) => <Node key={a.id} a={a} depth={0} />)}{e.accounts.length > 80 && <li className="px-3 py-1 text-xs text-ink-muted">and {e.accounts.length - 80} more. Use the list view to see them all.</li>}</ul></div>
          ))}
        </Card>
      ))}
    </div>
  );
}

/** Sweep and ZBA structures drawn as masters with their sub-accounts and the last amount that moved on each link. */
export function StructureMap() {
  const { data, isLoading, error } = useGet<any>("/accounts/views/structure-map");
  if (isLoading) return <Skeleton />;
  if (error) return <ErrorState error={error} />;
  const byId = Object.fromEntries(data.nodes.map((n: any) => [n.id, n]));
  const kids: Record<string, any[]> = {};
  data.links.forEach((l: any) => (kids[l.from] ??= []).push(l));
  const roots = data.nodes.filter((n: any) => kids[n.id] && !data.links.some((l: any) => l.to === n.id));
  return (
    <div className="grid gap-3 lg:grid-cols-2">
      {roots.map((m: any) => (
        <Card key={m.id} title={<Link to={`/accounts/${m.id}`}>{m.nickname}</Link>} actions={<Money value={m.balances?.current_available} ccy={m.currency} />}>
          <ul className="space-y-2" aria-label={`Sub-accounts of ${m.nickname}`}>
            {(kids[m.id] ?? []).map((l: any) => { const s = byId[l.to]; return (
              <li key={l.to} className="flex items-center gap-3 text-sm"><span className="h-px w-6 bg-line-strong" aria-hidden />
                <span className="min-w-0 flex-1"><Link to={`/accounts/${s.id}`}>{s.nickname}</Link><span className="block text-xs text-ink-muted">{s.subtype_label}{l.last_amount ? ` · last sweep ${fmtMoney(l.last_amount, s.currency, { hideCcy: true })} ${l.direction === "to_master" ? "up to master" : "down from master"} on ${l.business_date}` : ""}</span></span>
                {/* A ZBA sub-account is emptied to its master every day, so its own balance is zero by design: show what moved instead. */}
                {Number(s.balances?.current_available ?? 0) === 0 && l.last_amount
                  ? <span className="text-right"><Money value={l.last_amount} ccy={s.currency} hideCcy /><span className="block text-xs text-ink-muted">swept {l.business_date}</span></span>
                  : <Money value={s.balances?.current_available} ccy={s.currency} hideCcy />}</li>); })}
          </ul>
        </Card>))}
      {roots.length === 0 && <p className="p-6 text-sm text-ink-muted">No sweep or ZBA structures in your accounts.</p>}
    </div>
  );
}
