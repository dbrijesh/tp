import clsx from "clsx";
import { Bell, Bot, ChevronDown, LogOut, Menu, Search, UserRound, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { BO_NAV, CLIENT_NAV, type NavGroup } from "@/app/nav";
import { AssistantPanel } from "@/components/AssistantPanel";
import { AskBar } from "@/features/ai/AskBar";
import { EngageSlot } from "@/features/comms/EngageSlot";
import { CopilotBar } from "@/features/backoffice/Support";
import { HelpPanel } from "@/components/HelpPanel";
import { StepUpHost } from "@/components/StepUp";
import { Markdown, Toaster } from "@/components/ui/Misc";
import { Modal } from "@/components/ui/Overlay";
import { applySessionPayload, signOut } from "@/lib/session";
import { useStore } from "@/lib/store";
import { onRealtime, startRealtime, stopRealtime } from "@/lib/ws";
import { useQueryClient } from "@tanstack/react-query";

function visible(groups: NavGroup[], perms: string[]): NavGroup[] {
  const has = (any?: string[]) => !any || any.some((p) => perms.includes(p));
  return groups.map((g) => ({ ...g, items: g.items.filter((i) => has(i.any)) })).filter((g) => g.items.length > 0 && has(g.any));
}

function SideNav({ groups, onNavigate }: { groups: NavGroup[]; onNavigate?: () => void }) {
  const loc = useLocation();
  const [open, setOpen] = useState<Record<string, boolean>>({});
  return (
    <nav aria-label="Main" className="space-y-1 p-3">
      {groups.map((g) => {
        const active = g.items.some((i) => (i.path === "/" ? loc.pathname === "/" : loc.pathname.startsWith(i.path)));
        const isOpen = open[g.label] ?? active;
        const Icon = g.icon;
        if (g.items.length === 1) return <NavLink key={g.label} to={g.items[0].path} end onClick={onNavigate} className={({ isActive }) => clsx("flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm font-medium no-underline", isActive ? "bg-brand-50 text-brand-800" : "text-ink-soft hover:bg-surface-alt")}><Icon size={18} aria-hidden />{g.label}</NavLink>;
        return (
          <div key={g.label}>
            <button className={clsx("flex w-full items-center justify-between rounded-lg px-3 py-2 text-sm font-medium hover:bg-surface-alt", active ? "text-brand-800" : "text-ink-soft")} aria-expanded={isOpen} onClick={() => setOpen({ ...open, [g.label]: !isOpen })}>
              <span className="flex items-center gap-2.5"><Icon size={18} aria-hidden />{g.label}</span><ChevronDown size={14} className={clsx("transition-transform", isOpen && "rotate-180")} aria-hidden />
            </button>
            {isOpen && <ul className="ml-4 mt-0.5 space-y-0.5 border-l border-line pl-3">{g.items.map((i) => <li key={i.path}><NavLink to={i.path} end={i.path === "/" || i.path.split("/").length <= 2} onClick={onNavigate} className={({ isActive }) => clsx("block rounded-md px-2.5 py-1.5 text-sm no-underline", isActive ? "bg-brand-50 font-medium text-brand-800" : "text-ink-soft hover:bg-surface-alt")}>{i.label}</NavLink></li>)}</ul>}
          </div>
        );
      })}
    </nav>
  );
}

function GlobalSearch() {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const nav = useNavigate();
  const ref = useRef<HTMLDivElement>(null);
  const { data } = useGet<any>(q.trim().length >= 2 ? "/search" : null, { q: q.trim() });
  useEffect(() => {
    const h = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    const k = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); ref.current?.querySelector("input")?.focus(); } };
    document.addEventListener("mousedown", h); document.addEventListener("keydown", k);
    return () => { document.removeEventListener("mousedown", h); document.removeEventListener("keydown", k); };
  }, []);
  const sections: [string, any[]][] = data ? [["Accounts", data.accounts], ["Payees", data.payees], ["Payments", data.payments], ["Transactions", data.transactions], ["Help", data.help]] : [];
  return (
    <div className="relative hidden w-full max-w-md md:block" ref={ref} role="search">
      <Search size={16} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-ink-muted" aria-hidden />
      <input className="input !pl-9" aria-label="Search accounts, payees, payments and help" placeholder="Search (Ctrl+K)" value={q} onChange={(e) => { setQ(e.target.value); setOpen(true); }} onFocus={() => setOpen(true)} onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }} />
      {open && q.trim().length >= 2 && (
        <div className="absolute z-40 mt-1 max-h-96 w-full overflow-auto rounded-lg border border-line bg-surface p-2 shadow-pop">
          {sections.every(([, l]) => !l.length) && <p className="p-2 text-sm text-ink-muted">No results for "{q}"</p>}
          {sections.filter(([, l]) => l.length).map(([name, list]) => (
            <div key={name}><p className="px-2 pt-2 text-[11px] font-semibold uppercase tracking-wide text-ink-muted">{name}</p>
              <ul>{list.map((r) => <li key={r.id}><button className="flex w-full flex-col rounded px-2 py-1.5 text-left hover:bg-surface-alt" onClick={() => { nav(r.link); setOpen(false); setQ(""); }}><span className="text-sm">{r.label}</span><span className="text-xs text-ink-muted">{r.sub}</span></button></li>)}</ul></div>
          ))}
        </div>
      )}
    </div>
  );
}

function AlertsBell() {
  const { data } = useGet<{ unread: number; critical: number }>("/alerts/unread-count", undefined, { refetchInterval: 60_000 });
  const qc = useQueryClient();
  useEffect(() => onRealtime((t) => { if (t === "alert.created") qc.invalidateQueries({ queryKey: ["/alerts/unread-count"] }); }), [qc]);
  return (
    <Link to="/alerts" className="btn btn-ghost relative !px-2.5" aria-label={`Alerts${data?.unread ? `, ${data.unread} unread` : ""}`} data-tour-id="alerts-bell">
      <Bell size={18} aria-hidden />{!!data?.unread && <span className={clsx("absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full px-1 text-[10px] font-bold text-white", data.critical ? "bg-bad" : "bg-brand-600")}>{data.unread > 99 ? "99+" : data.unread}</span>}
    </Link>
  );
}

function SessionGuard() {
  const s = useStore((x) => x.session);
  const [warn, setWarn] = useState(false);
  const [left, setLeft] = useState(0);
  const last = useRef(Date.now());
  useEffect(() => {
    if (!s) return;
    const bump = () => { last.current = Date.now(); };
    const ev = ["mousemove", "keydown", "click", "touchstart"];
    ev.forEach((e) => window.addEventListener(e, bump, { passive: true }));
    const t = setInterval(() => {
      const idle = (Date.now() - last.current) / 1000;
      const remain = s.idleSeconds - idle;
      if (remain <= 0) { signOut().then(() => location.assign("/login?expired=1")); }
      else if (remain <= s.warningSeconds) { setWarn(true); setLeft(Math.ceil(remain)); } else setWarn(false);
    }, 1000);
    return () => { ev.forEach((e) => window.removeEventListener(e, bump)); clearInterval(t); };
  }, [s]);
  if (!s) return null;
  return (
    <Modal open={warn} onClose={() => { last.current = Date.now(); api.post("/auth/keepalive").catch(() => undefined); setWarn(false); }} title="Are you still there?" size="sm"
      footer={<><button className="btn" onClick={() => signOut()}>Sign out now</button><button className="btn btn-primary" onClick={() => { last.current = Date.now(); api.post("/auth/keepalive").catch(() => undefined); setWarn(false); }}>Stay signed in</button></>}>
      <p className="text-sm">For your security you will be signed out in <strong>{left}</strong> seconds.</p>
    </Modal>
  );
}

function CompanySwitcher() {
  const s = useStore((x) => x.session);
  const qc = useQueryClient();
  if (!s?.companies || s.companies.length < 2) return <span className="hidden text-sm font-medium text-ink-soft sm:block">{s?.company?.name}</span>;
  return (
    <label className="hidden items-center gap-2 text-sm sm:flex"><span className="sr-only">Company</span>
      <select className="input !min-h-0 !w-auto !py-1" value={s.company?.id} onChange={async (e) => { const d = await api.post("/me/switch-company", { company_id: e.target.value }); await applySessionPayload(d); qc.clear(); }}>
        {s.companies.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
      </select></label>
  );
}

function BannerBulletins() {
  const s = useStore((x) => x.session);
  const [shown, setShown] = useState<any | null>(null);
  const [seen, setSeen] = useState<Set<string>>(() => new Set(JSON.parse(sessionStorage.getItem("banners") ?? "[]")));
  useEffect(() => { const b = s?.banners.find((x) => !seen.has(x.id)); setShown(b ?? null); }, [s?.banners, seen]);
  if (!shown) return null;
  const dismiss = async () => { api.post(`/bulletins/${shown.id}/read`).catch(() => undefined); const n = new Set(seen).add(shown.id); setSeen(n); sessionStorage.setItem("banners", JSON.stringify([...n])); };
  return <Modal open onClose={dismiss} title={shown.title} footer={<button className="btn btn-primary" onClick={dismiss}>Got it</button>}><Markdown text={shown.body_md} /></Modal>;
}

export function AppShell({ staff = false }: { staff?: boolean }) {
  const s = useStore((x) => x.session);
  const setHelpScreen = useStore((x) => x.setHelpScreen);
  const [menu, setMenu] = useState(false);
  const [user, setUser] = useState(false);
  const loc = useLocation();
  const brand = useGet<any>("/auth/login-page", undefined, { staleTime: 300_000 });
  const perms = s?.ent?.permissions ?? [];
  const groups = visible(staff ? BO_NAV : CLIENT_NAV, perms);
  useEffect(() => { startRealtime(); return () => stopRealtime(); }, []);
  useEffect(() => { setMenu(false); window.scrollTo(0, 0); }, [loc.pathname]);
  useEffect(() => { if (brand.data?.primary_color) document.documentElement.style.setProperty("--brand-500", brand.data.primary_color); }, [brand.data]);
  const impersonating = !!s?.impersonatedBy;
  return (
    <div className="flex min-h-full flex-col">
      <a href="#main" className="skip-link">Skip to main content</a>
      <header className={clsx("sticky top-0 z-30 flex h-14 items-center gap-3 border-b px-3 sm:px-4", staff ? "border-slate-700 bg-slate-header text-white" : "border-line bg-surface")}>
        <button className="btn btn-ghost !px-2 lg:hidden" aria-label="Open menu" onClick={() => setMenu(true)}><Menu size={20} /></button>
        <Link to={staff ? "/backoffice" : "/"} className={clsx("flex items-center gap-2 font-semibold no-underline", staff ? "text-white" : "text-ink")}>
          {brand.data?.logo_url ? <img src={brand.data.logo_url} alt="" className="h-7" /> : <span className="flex h-7 w-7 items-center justify-center rounded-md bg-brand-500 text-white" aria-hidden>e</span>}
          <span className="hidden sm:block">{brand.data?.bank_name ?? "Demo Bank"} {staff ? "Back Office" : "eTreasury"}</span>
        </Link>
        {!staff && <GlobalSearch />}
        <div className="ml-auto flex items-center gap-1 sm:gap-2">
          {!staff && <CompanySwitcher />}
          {!staff && <AskBar />}
          {staff && <CopilotBar />}
          {!staff && <button className="btn btn-ghost !px-2.5" onClick={() => useStore.getState().setAssistantOpen(true)} aria-label="Open the AI assistant"><Bot size={18} aria-hidden /><span className="hidden text-sm md:block">Assistant</span></button>}
          {!staff && <AlertsBell />}
          <div className="relative">
            <button className={clsx("btn btn-ghost !px-2.5", staff && "text-white hover:bg-white/10")} aria-expanded={user} aria-haspopup="menu" onClick={() => setUser((o) => !o)}><UserRound size={18} aria-hidden /><span className="hidden max-w-[140px] truncate text-sm sm:block">{s?.user.display_name}</span></button>
            {user && (
              <div role="menu" className="absolute right-0 z-40 mt-1 w-60 rounded-lg border border-line bg-surface p-1 text-ink shadow-pop" onClick={() => setUser(false)}>
                <div className="border-b border-line px-3 py-2"><p className="text-sm font-semibold">{s?.user.display_name}</p><p className="text-xs text-ink-muted">{s?.user.login_id}{s?.company ? ` · ${s.company.name}` : ""}</p>{s?.user.security_phrase && <p className="mt-1 text-xs text-ink-muted">Security phrase: <strong>{s.user.security_phrase}</strong></p>}</div>
                {!staff && <Link role="menuitem" to="/profile/devices" className="block rounded px-3 py-2 text-sm text-ink no-underline hover:bg-surface-alt">Profile and devices</Link>}
                <button role="menuitem" className="flex w-full items-center gap-2 rounded px-3 py-2 text-sm hover:bg-surface-alt" onClick={() => signOut()}><LogOut size={14} aria-hidden /> Sign out</button>
              </div>
            )}
          </div>
        </div>
      </header>
      {impersonating && <div role="alert" className="bg-amber-100 px-4 py-2 text-center text-sm font-medium text-amber-900">You are viewing as {s?.user.display_name}. This session is read-only and is audited.</div>}
      {s?.company?.environment && s.company.environment !== "prod" && <div className="bg-info-bg px-4 py-1 text-center text-xs font-medium text-info" style={{ background: "var(--info-bg)" }}>{s.company.environment.toUpperCase()} environment: data is for testing only</div>}
      <div className="flex flex-1">
        <aside className="sticky top-14 hidden h-[calc(100vh-3.5rem)] w-64 shrink-0 overflow-y-auto border-r border-line bg-surface lg:block"><SideNav groups={groups} /></aside>
        {menu && (
          <div className="fixed inset-0 z-50 lg:hidden" onMouseDown={(e) => { if (e.target === e.currentTarget) setMenu(false); }} style={{ background: "rgba(0,0,0,.35)" }}>
            <div className="h-full w-72 overflow-y-auto bg-surface shadow-pop"><div className="flex justify-end p-2"><button className="btn btn-ghost btn-sm" aria-label="Close menu" onClick={() => setMenu(false)}><X size={18} /></button></div><SideNav groups={groups} onNavigate={() => setMenu(false)} /></div>
          </div>
        )}
        <div className="flex min-w-0 flex-1 flex-col">
          <main id="main" tabIndex={-1} className="min-w-0 flex-1 p-4 sm:p-6">{!staff && <EngageSlot />}<Outlet context={{ setHelpScreen }} /></main>
          <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-line px-6 py-3 text-xs text-ink-muted">
            <span>{brand.data?.bank_name ?? "Demo Bank"} · prototype with simulated systems</span>
            <span>Release {s?.release ?? brand.data?.release} · <Link to="/help/whats-new" className="underline underline-offset-2">What's new</Link></span>
          </footer>
        </div>
      </div>
      <HelpPanel /><AssistantPanel /><StepUpHost /><SessionGuard /><BannerBulletins /><Toaster />
    </div>
  );
}
