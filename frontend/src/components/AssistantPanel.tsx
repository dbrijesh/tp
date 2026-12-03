import { Bot, Send, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { BASE } from "@/api/client";
import { token, useStore } from "@/lib/store";

interface Msg { role: "user" | "assistant"; text: string; steps?: { tool: string; summary: string; denied?: boolean }[]; cites?: { type: string; label: string; link: string }[]; draft?: any; pending?: boolean }

const SUGGEST = ["What's my total available balance in EUR across all entities?", "Show wires over $500k pending approval", "Which checks are waiting for a positive pay decision today?", "What does 1-day float mean?"];

/** AI assistant (AI-01..06): streams server-sent events; answers cite their sources; drafts are only ever drafts. */
export function AssistantPanel() {
  const open = useStore((s) => s.assistantOpen);
  const setOpen = useStore((s) => s.setAssistantOpen);
  const nav = useNavigate();
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [text, setText] = useState("");
  const [conv, setConv] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs]);
  if (!open) return null;

  async function send(q: string) {
    if (!q.trim() || busy) return;
    setMsgs((m) => [...m, { role: "user", text: q }, { role: "assistant", text: "", pending: true, steps: [] }]);
    setText(""); setBusy(true);
    try {
      const r = await fetch(`${BASE}/assistant/messages`, { method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${token()}` }, body: JSON.stringify({ text: q, conversation_id: conv }) });
      if (!r.ok || !r.body) throw new Error((await r.json().catch(() => null))?.error?.message ?? "The assistant is unavailable.");
      const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        const parts = buf.split("\n\n"); buf = parts.pop() ?? "";
        for (const p of parts) {
          const ev = p.match(/^event: (\w+)/)?.[1]; const data = JSON.parse(p.split("data: ")[1] ?? "{}");
          setMsgs((m) => { const c = [...m]; const last = { ...c[c.length - 1] };
            if (ev === "tool") last.steps = [...(last.steps ?? []), { tool: data.tool, summary: data.summary, denied: data.denied }];
            if (ev === "token") last.text += data.text;
            if (ev === "done") { last.pending = false; last.cites = data.citations; last.draft = data.draft; setConv(data.conversation_id); }
            if (ev === "error") { last.pending = false; last.text = data.message; }
            c[c.length - 1] = last; return c; });
        }
      }
    } catch (e: any) {
      setMsgs((m) => { const c = [...m]; c[c.length - 1] = { role: "assistant", text: e.message }; return c; });
    } finally { setBusy(false); }
  }

  return (
    <aside className="fixed bottom-0 right-0 top-14 z-40 flex w-full max-w-md flex-col border-l border-line bg-surface shadow-pop" role="complementary" aria-label="AI assistant">
      <header className="flex items-center justify-between border-b border-line px-4 py-3"><h2 className="flex items-center gap-2"><Bot size={18} className="text-brand-600" aria-hidden /> Treasury assistant</h2>
        <div className="flex gap-1"><button className="btn btn-ghost btn-sm" onClick={() => { setMsgs([]); setConv(null); }}>New chat</button><button className="btn btn-ghost btn-sm" aria-label="Close assistant" onClick={() => setOpen(false)}><X size={18} /></button></div></header>
      <div className="flex-1 space-y-3 overflow-auto p-4" aria-live="polite">
        {msgs.length === 0 && (
          <div className="space-y-2"><p className="text-sm text-ink-soft">Ask about your balances, payments, positive pay or any term. I can prepare a draft transfer, but I can never submit, approve or release anything.</p>
            {SUGGEST.map((s) => <button key={s} className="block w-full rounded-lg border border-line p-2 text-left text-sm hover:bg-surface-alt" onClick={() => send(s)}>{s}</button>)}</div>
        )}
        {msgs.map((m, i) => (
          <div key={i} className={m.role === "user" ? "ml-8 rounded-lg bg-brand-600 p-3 text-sm text-white" : "mr-4 rounded-lg border border-line bg-surface-alt p-3 text-sm"}>
            {m.role === "assistant" && m.steps?.map((s, j) => <p key={j} className="mb-1 text-xs text-ink-muted">Looked up: {s.tool.replace(/_/g, " ")}{s.denied ? " (no access)" : ""}</p>)}
            <p className="whitespace-pre-wrap">{m.text}{m.pending && !m.text && "Thinking…"}</p>
            {m.cites && m.cites.length > 0 && <ul className="mt-2 flex flex-wrap gap-1.5" aria-label="Sources">{m.cites.map((c, j) => <li key={j}><Link to={c.link} className="chip bg-brand-50 text-brand-800 no-underline ring-1 ring-brand-200" onClick={() => setOpen(false)}>{c.label}</Link></li>)}</ul>}
            {m.draft && <button className="btn btn-primary btn-sm mt-3" onClick={() => { nav(m.draft.route); setOpen(false); }}>Review the draft</button>}
          </div>
        ))}
        <div ref={end} />
      </div>
      <form className="flex gap-2 border-t border-line p-3" onSubmit={(e) => { e.preventDefault(); send(text); }}>
        <input className="input" aria-label="Message the assistant" placeholder="Ask a question" value={text} maxLength={1000} onChange={(e) => setText(e.target.value)} />
        <button className="btn btn-primary" disabled={busy || !text.trim()} aria-label="Send"><Send size={16} /></button>
      </form>
    </aside>
  );
}
