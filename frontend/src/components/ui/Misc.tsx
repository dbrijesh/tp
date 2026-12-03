import clsx from "clsx";
import { Check, CheckCircle2, CircleAlert, Info, Upload, X } from "lucide-react";
import { useRef, useState, type ReactNode } from "react";
import { useStore } from "@/lib/store";

export function Toaster() {
  const toasts = useStore((s) => s.toasts);
  const dismiss = useStore((s) => s.dismiss);
  return (
    <div className="pointer-events-none fixed bottom-4 right-4 z-[60] flex w-[min(92vw,380px)] flex-col gap-2" role="region" aria-label="Notifications" aria-live="polite">
      {toasts.map((t) => (
        <div key={t.id} role={t.kind === "err" ? "alert" : "status"} className={clsx("pointer-events-auto flex items-start gap-2 rounded-lg border bg-surface p-3 text-sm shadow-pop", t.kind === "err" ? "border-red-300" : t.kind === "ok" ? "border-brand-300" : "border-blue-200")}>
          {t.kind === "ok" ? <CheckCircle2 size={18} className="mt-0.5 text-ok" aria-hidden /> : t.kind === "err" ? <CircleAlert size={18} className="mt-0.5 text-bad" aria-hidden /> : <Info size={18} className="mt-0.5 text-info" aria-hidden />}
          <p className="flex-1">{t.text}</p>
          <button className="rounded p-0.5 hover:bg-surface-sunken" aria-label="Dismiss" onClick={() => dismiss(t.id)}><X size={14} /></button>
        </div>
      ))}
    </div>
  );
}

export function FileDrop({ accept, onFile, label = "Drop a file here or choose one", hint, busy }: { accept?: string; onFile: (f: File) => void; label?: string; hint?: ReactNode; busy?: boolean }) {
  const ref = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  return (
    <div className={clsx("flex flex-col items-center gap-2 rounded-xl border-2 border-dashed p-6 text-center", over ? "border-brand-500 bg-brand-50" : "border-line-strong")}
      onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={(e) => { e.preventDefault(); setOver(false); const f = e.dataTransfer.files?.[0]; if (f) onFile(f); }}>
      <Upload size={22} className="text-brand-600" aria-hidden />
      <p className="text-sm font-medium">{label}</p>
      {hint && <p className="help-text">{hint}</p>}
      <button type="button" className="btn" disabled={busy} onClick={() => ref.current?.click()}>Choose file</button>
      <input ref={ref} type="file" accept={accept} className="sr-only" aria-label={label} onChange={(e) => { const f = e.target.files?.[0]; if (f) onFile(f); e.target.value = ""; }} />
    </div>
  );
}

export function Stepper({ steps, current }: { steps: string[]; current: number }) {
  return (
    <ol className="mb-5 flex flex-wrap gap-2" aria-label="Progress">
      {steps.map((s, i) => (
        <li key={s} aria-current={i === current ? "step" : undefined} className={clsx("flex items-center gap-2 rounded-full px-3 py-1 text-xs font-medium", i < current ? "bg-brand-100 text-brand-800" : i === current ? "bg-brand-600 text-white" : "bg-surface-sunken text-ink-muted")}>
          <span className="flex h-4 w-4 items-center justify-center rounded-full bg-white/30 text-[10px]">{i < current ? <Check size={10} /> : i + 1}</span>{s}
        </li>
      ))}
    </ol>
  );
}

export function CopyBox({ value, label }: { value: string; label: string }) {
  const [done, setDone] = useState(false);
  return (
    <div className="flex items-center gap-2"><code className="flex-1 truncate rounded bg-surface-sunken px-2 py-1.5 font-mono text-xs" aria-label={label}>{value}</code>
      <button className="btn btn-sm" onClick={() => { navigator.clipboard?.writeText(value); setDone(true); setTimeout(() => setDone(false), 1500); }}>{done ? "Copied" : "Copy"}</button></div>
  );
}

export function Markdown({ text }: { text: string }) {
  // Tiny renderer: headings, bold, italics, lists and paragraphs from our own help content (no HTML is ever injected).
  const blocks = text.split(/\n{2,}/);
  const inline = (s: string): ReactNode[] => s.split(/(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)/g).map((p, i) => p.startsWith("**") ? <strong key={i}>{p.slice(2, -2)}</strong> : p.startsWith("*") && p.length > 2 ? <em key={i}>{p.slice(1, -1)}</em> : p.startsWith("`") ? <code key={i} className="rounded bg-surface-sunken px-1 font-mono text-xs">{p.slice(1, -1)}</code> : p);
  return (
    <div className="space-y-3 text-sm leading-relaxed">
      {blocks.map((b, i) => {
        if (/^#{1,3} /.test(b)) { const l = b.match(/^#+/)![0].length; const t = b.replace(/^#+ /, ""); return l === 1 ? <h2 key={i}>{t}</h2> : <h3 key={i} className="pt-1">{t}</h3>; }
        const lines = b.split("\n");
        if (lines.every((l) => /^\s*[-*] /.test(l))) return <ul key={i} className="list-disc space-y-1 pl-5">{lines.map((l, j) => <li key={j}>{inline(l.replace(/^\s*[-*] /, ""))}</li>)}</ul>;
        if (lines.every((l) => /^\d+\. /.test(l))) return <ol key={i} className="list-decimal space-y-1 pl-5">{lines.map((l, j) => <li key={j}>{inline(l.replace(/^\d+\. /, ""))}</li>)}</ol>;
        return <p key={i}>{inline(b)}</p>;
      })}
    </div>
  );
}
