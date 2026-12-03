import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { BASE } from "@/api/client";
import { fmtDateTime } from "@/lib/dates";

/** Demo-only tools (no sign-in): the simulated hardware token, mailbox and SMS outbox. */
function Shell({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="mx-auto max-w-5xl p-6">
      <header className="mb-4 flex items-center justify-between"><h1>{title}</h1><nav aria-label="Demo tools" className="flex gap-3 text-sm"><Link to="/dev/tokens">Tokens</Link><Link to="/dev/mailbox">Mailbox</Link><Link to="/dev/sms">SMS</Link><Link to="/login">Sign in</Link></nav></header>
      <p className="mb-4 rounded-lg bg-[var(--warn-bg)] p-3 text-sm">Demo environment only. These pages show the codes and messages the simulated bank would have sent. They do not exist in production.</p>
      {children}
    </div>
  );
}

function usePoll<T>(path: string, ms: number) {
  return useQuery<T>({ queryKey: ["dev", path], queryFn: async () => (await fetch(`${BASE}${path}`)).json(), refetchInterval: ms });
}

export function TokenViewer() {
  const [q, setQ] = useState("");
  const d = usePoll<any>(`/dev/token-viewer${q ? `?q=${encodeURIComponent(q)}` : ""}`, 2000);
  useEffect(() => { document.title = "Token viewer · eTreasury demo"; }, []);
  return (
    <Shell title="Token viewer">
      <label className="label" htmlFor="tq">Find a user</label><input id="tq" className="input mb-3 max-w-sm" value={q} onChange={(e) => setQ(e.target.value)} placeholder="company, user ID or name" />
      <div className="card overflow-auto"><table className="w-full text-sm"><caption className="sr-only">One-time codes by user</caption><thead><tr className="bg-surface-alt text-left"><th scope="col" className="p-2">Company</th><th scope="col" className="p-2">User ID</th><th scope="col" className="p-2">Name</th><th scope="col" className="p-2">Code</th><th scope="col" className="p-2">Valid for</th></tr></thead>
        <tbody>{(d.data?.items ?? []).map((i: any) => <tr key={`${i.company_id}-${i.login_id}`} className="border-t border-line"><td className="p-2">{i.company}</td><td className="p-2 font-mono">{i.login_id}</td><td className="p-2">{i.display_name}</td><td className="p-2 font-mono text-base font-semibold tracking-widest">{i.code}</td><td className="p-2">{i.seconds_left}s</td></tr>)}</tbody></table></div>
    </Shell>
  );
}

function Outbox({ kind }: { kind: "mailbox" | "sms" }) {
  const path = kind === "mailbox" ? "/dev/mailbox" : "/dev/sms-outbox";
  const [to, setTo] = useState("");
  const d = usePoll<any>(`${path}?limit=100${to ? `&to=${encodeURIComponent(to)}` : ""}`, 3000);
  return (
    <Shell title={kind === "mailbox" ? "Demo mailbox" : "SMS outbox"}>
      <label className="label" htmlFor="to">Filter by recipient</label><input id="to" className="input mb-3 max-w-sm" value={to} onChange={(e) => setTo(e.target.value)} />
      <ul className="space-y-2">{(d.data?.items ?? []).map((m: any) => <li key={m.id} className="card p-3 text-sm"><p className="flex justify-between"><strong>{m.subject ?? "Message"}</strong><span className="text-xs text-ink-muted">{fmtDateTime(m.at)}</span></p><p className="text-xs text-ink-muted">To {m.to} · {m.channel}</p><p className="mt-1 whitespace-pre-wrap">{m.body}</p></li>)}{(d.data?.items ?? []).length === 0 && <li className="text-sm text-ink-muted">Nothing sent yet.</li>}</ul>
    </Shell>
  );
}
export const Mailbox = () => <Outbox kind="mailbox" />;
export const SmsOutbox = () => <Outbox kind="sms" />;
