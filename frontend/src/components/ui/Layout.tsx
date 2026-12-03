import clsx from "clsx";
import { AlertTriangle, CheckCircle2, Info, Loader2, OctagonAlert } from "lucide-react";
import { type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useStore } from "@/lib/store";
import { HelpCircle } from "lucide-react";

export function PageHeader({ title, subtitle, actions, screenId, back }: { title: string; subtitle?: ReactNode; actions?: ReactNode; screenId?: string; back?: { to: string; label: string } }) {
  const setHelp = useStore((s) => s.setHelpOpen);
  return (
    <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0">
        {back && <Link to={back.to} className="mb-1 inline-block text-xs">&larr; {back.label}</Link>}
        <h1 data-screen={screenId} className="truncate">{title}</h1>
        {subtitle && <p className="mt-0.5 text-sm text-ink-muted">{subtitle}</p>}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {actions}
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => setHelp(true)} aria-label="Help for this screen"><HelpCircle size={16} aria-hidden /> Help</button>
      </div>
    </div>
  );
}

export function Card({ title, actions, children, className, pad = true, id }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; pad?: boolean; id?: string }) {
  return (
    <section className={clsx("card", className)} id={id} aria-label={typeof title === "string" ? title : undefined}>
      {(title || actions) && <header className="flex items-center justify-between gap-2 border-b border-line px-4 py-3"><h2 className="text-sm font-semibold">{title}</h2><div className="flex items-center gap-2">{actions}</div></header>}
      <div className={pad ? "p-4" : ""}>{children}</div>
    </section>
  );
}

const TONES: Record<string, string> = {
  ok: "bg-[var(--ok-bg)] text-ok", warn: "bg-[var(--warn-bg)] text-warn", bad: "bg-[var(--bad-bg)] text-bad", info: "bg-[var(--info-bg)] text-info", neutral: "bg-surface-sunken text-ink-soft",
};
export function Badge({ tone = "neutral", children }: { tone?: keyof typeof TONES; children: ReactNode }) { return <span className={clsx("chip", TONES[tone])}>{children}</span>; }

const STATUS_TONE: Record<string, string> = {
  COMPLETED: "ok", ACKNOWLEDGED: "ok", TRANSMITTED: "info", APPROVED: "ok", SCHEDULED: "info", PENDING_APPROVAL: "warn", PENDING_RELEASE: "warn", ON_HOLD: "warn", DRAFT: "neutral", SCREENING: "info", VALIDATING: "info",
  AWAITING_TRANSMISSION: "info", REJECTED_BY_APPROVER: "bad", REJECTED_BY_BANK: "bad", FORMAT_REJECTED: "bad", CANCELLED: "neutral", DELETED: "neutral", RETURNED: "bad", REVERSED: "warn", RECALLED: "warn", EXPIRED: "neutral",
  posted: "ok", pending: "warn", float: "info", memo: "neutral", returned: "bad", reversed: "warn", held: "warn", rejected: "bad",
  open: "ok", closed: "neutral", active: "ok", suspended: "warn", pending_activation: "warn", locked: "bad", paid: "ok", defaulted: "warn", done: "ok", failed: "bad", running: "info", queued: "neutral",
  low: "ok", medium: "warn", high: "bad", critical: "bad", info: "info", warning: "warn",
};
export function StatusBadge({ status }: { status: string }) {
  return <Badge tone={(STATUS_TONE[status] ?? "neutral") as keyof typeof TONES}>{status.replace(/_/g, " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase())}</Badge>;
}

export function Alert({ tone = "info", title, children, action }: { tone?: "ok" | "warn" | "bad" | "info"; title?: string; children?: ReactNode; action?: ReactNode }) {
  const Icon = tone === "ok" ? CheckCircle2 : tone === "warn" ? AlertTriangle : tone === "bad" ? OctagonAlert : Info;
  return (
    <div role={tone === "bad" ? "alert" : "status"} className={clsx("flex items-start gap-3 rounded-lg border p-3 text-sm", tone === "ok" && "border-brand-200 bg-brand-50", tone === "warn" && "border-amber-300 bg-[var(--warn-bg)]", tone === "bad" && "border-red-300 bg-[var(--bad-bg)]", tone === "info" && "border-blue-200 bg-[var(--info-bg)]")}>
      <Icon size={18} className={clsx("mt-0.5 shrink-0", tone === "ok" && "text-ok", tone === "warn" && "text-warn", tone === "bad" && "text-bad", tone === "info" && "text-info")} aria-hidden />
      <div className="min-w-0 flex-1">{title && <p className="font-semibold">{title}</p>}{children && <div className={title ? "mt-0.5 text-ink-soft" : ""}>{children}</div>}</div>
      {action}
    </div>
  );
}

export function Spinner({ label = "Loading" }: { label?: string }) { return <span role="status" className="inline-flex items-center gap-2 text-ink-muted"><Loader2 className="animate-spin" size={16} aria-hidden />{label}</span>; }

export function Skeleton({ rows = 5 }: { rows?: number }) {
  return <div aria-busy="true" aria-label="Loading" className="space-y-2 p-4">{Array.from({ length: rows }).map((_, i) => <div key={i} className="h-5 animate-pulse rounded bg-surface-sunken" style={{ width: `${60 + ((i * 17) % 40)}%` }} />)}</div>;
}

export function EmptyState({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return <div className="flex flex-col items-center gap-2 px-6 py-12 text-center"><div className="mb-1 h-10 w-10 rounded-full bg-brand-50 ring-1 ring-brand-200" aria-hidden /><p className="font-semibold">{title}</p>{children && <p className="max-w-md text-sm text-ink-muted">{children}</p>}{action}</div>;
}

export function ErrorState({ error, retry }: { error: unknown; retry?: () => void }) {
  const msg = (error as any)?.message ?? "Something went wrong.";
  const trace = (error as any)?.traceId;
  return <div className="p-4"><Alert tone="bad" title="We could not load this" action={retry && <button className="btn btn-sm" onClick={retry}>Try again</button>}>{msg}{trace && <span className="mt-1 block text-xs text-ink-muted">Trace ID {trace}</span>}</Alert></div>;
}

export function Tabs({ tabs, value, onChange, counts }: { tabs: { key: string; label: string }[]; value: string; onChange: (k: string) => void; counts?: Record<string, number | undefined> }) {
  return (
    <div role="tablist" className="mb-3 flex gap-1 overflow-x-auto overflow-y-hidden border-b border-line">
      {tabs.map((t) => (
        <button key={t.key} role="tab" aria-selected={value === t.key} tabIndex={value === t.key ? 0 : -1} onClick={() => onChange(t.key)}
          onKeyDown={(e) => { const i = tabs.findIndex((x) => x.key === value); if (e.key === "ArrowRight") onChange(tabs[(i + 1) % tabs.length].key); if (e.key === "ArrowLeft") onChange(tabs[(i - 1 + tabs.length) % tabs.length].key); }}
          className={clsx("-mb-px whitespace-nowrap border-b-2 px-3 py-2 text-sm font-medium", value === t.key ? "border-brand-600 text-brand-700" : "border-transparent text-ink-muted hover:text-ink")}>
          {t.label}{counts && counts[t.key] !== undefined && <span className="ml-1.5 rounded-full bg-surface-sunken px-1.5 py-0.5 text-xs text-ink-soft">{counts[t.key]}</span>}
        </button>
      ))}
    </div>
  );
}

export function Kpi({ label, value, sub, tone }: { label: string; value: ReactNode; sub?: ReactNode; tone?: "ok" | "bad" | "warn" }) {
  return <div className="card p-4"><p className="text-xs font-semibold uppercase tracking-wide text-ink-muted">{label}</p><p className={clsx("mt-1 text-2xl font-semibold tabular-nums", tone === "bad" && "text-bad", tone === "ok" && "text-ok", tone === "warn" && "text-warn")}>{value}</p>{sub && <p className="mt-0.5 text-xs text-ink-muted">{sub}</p>}</div>;
}

export function KV({ items, cols = 2 }: { items: [string, ReactNode][]; cols?: 1 | 2 | 3 }) {
  return <dl className={clsx("grid gap-x-6 gap-y-3", cols === 1 && "grid-cols-1", cols === 2 && "grid-cols-1 sm:grid-cols-2", cols === 3 && "grid-cols-1 sm:grid-cols-3")}>{items.map(([k, v]) => <div key={k}><dt className="text-xs font-semibold text-ink-muted">{k}</dt><dd className="mt-0.5 text-sm">{v ?? "—"}</dd></div>)}</dl>;
}
