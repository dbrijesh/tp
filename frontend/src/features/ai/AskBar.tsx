import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Sparkles } from "lucide-react";
import { useCan } from "@/lib/store";

/** Ask bar (Ctrl or Cmd + K): one sentence from anywhere in the app opens the Report Analyst on it. */
export function AskBar() {
  const can = useCan("assistant.use"); const [open, setOpen] = useState(false); const [q, setQ] = useState(""); const nav = useNavigate(); const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!can) return;
    const k = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setOpen((o) => !o); } else if (e.key === "Escape") setOpen(false); };
    window.addEventListener("keydown", k); return () => window.removeEventListener("keydown", k);
  }, [can]);
  useEffect(() => { if (open) setTimeout(() => input.current?.focus(), 0); }, [open]);
  if (!can) return null;
  return (
    <>
      <button type="button" className="btn btn-ghost !px-2.5" onClick={() => setOpen(true)} aria-label="Ask a question about your cash and payments (Ctrl K)"><Sparkles size={18} aria-hidden /><span className="hidden text-sm md:block">Ask</span></button>
      {open && (
        <div className="fixed inset-0 z-[70] flex items-start justify-center bg-black/30 p-4 pt-[15vh]" role="dialog" aria-modal="true" aria-label="Ask a question" onMouseDown={(e) => { if (e.target === e.currentTarget) setOpen(false); }}>
          <form className="w-full max-w-xl rounded-2xl border border-[var(--card-line)] bg-white p-3 shadow-xl" onSubmit={(e) => { e.preventDefault(); if (q.trim()) { setOpen(false); nav(`/analyst?q=${encodeURIComponent(q.trim())}`); setQ(""); } }}>
            <input ref={input} className="input w-full !border-0 !text-base focus:!ring-0" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ask about cash, payments or exceptions…" aria-label="Your question" maxLength={2000} />
            <div className="flex items-center justify-between border-t border-line px-1 pt-2 text-xs text-ink-muted"><span>Enter to ask · Esc to close</span><button type="button" className="underline" onClick={() => { setOpen(false); nav("/studio"); }}>Build a dashboard instead</button></div>
          </form>
        </div>)}
    </>
  );
}
