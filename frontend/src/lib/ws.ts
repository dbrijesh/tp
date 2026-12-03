import { token } from "@/lib/store";

type Handler = (type: string, data: any) => void;
const handlers = new Set<Handler>();
let sock: WebSocket | null = null;
let retry = 0;
let closed = false;

function connect() {
  const t = token();
  if (!t || sock) return;
  const proto = location.protocol === "https:" ? "wss" : "ws";
  sock = new WebSocket(`${proto}://${location.host}/ws?token=${encodeURIComponent(t)}`);
  sock.onmessage = (e) => {
    try { const m = JSON.parse(e.data); handlers.forEach((h) => h(m.type, m.data)); } catch { /* ignore */ }
  };
  sock.onclose = () => {
    sock = null;
    if (closed) return;
    setTimeout(connect, Math.min(30000, 1000 * 2 ** retry++));
  };
  sock.onopen = () => { retry = 0; };
}

export function startRealtime() { closed = false; connect(); }
export function stopRealtime() { closed = true; sock?.close(); sock = null; }
export function onRealtime(h: Handler): () => void { handlers.add(h); return () => handlers.delete(h); }
