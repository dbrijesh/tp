import { useEffect, useState } from "react";
import { api } from "@/api/client";
import { Alert, Badge, Card } from "@/components/ui/Layout";
import { TextField } from "@/components/ui/Form";

const KEY = "dev-authenticator";
const b64u = (b: ArrayBuffer) => btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const toPem = (spki: ArrayBuffer) => `-----BEGIN PUBLIC KEY-----\n${btoa(String.fromCharCode(...new Uint8Array(spki))).match(/.{1,64}/g)!.join("\n")}\n-----END PUBLIC KEY-----\n`;

interface Saved { id: string; priv: JsonWebKey }

/** FI-155 (simulated): a phone that pairs by code and answers push approvals. It holds its own key in this browser, signs what it approves and never sends the key anywhere. */
export function Authenticator() {
  const [saved, setSaved] = useState<Saved | null>(() => { try { return JSON.parse(localStorage.getItem(KEY) || "null"); } catch { return null; } });
  const [code, setCode] = useState("");
  const [items, setItems] = useState<any[]>([]);
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const fail = (e: any) => setMsg({ tone: "bad", text: e.message || "Something went wrong." });

  const pair = async () => {
    try {
      const kp = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
      const pem = toPem(await crypto.subtle.exportKey("spki", kp.publicKey));
      const r: any = await api.post("/auth/push/pair", { code, public_key_pem: pem, label: "Simulated phone" });
      const s = { id: r.authenticator_id, priv: await crypto.subtle.exportKey("jwk", kp.privateKey) };
      localStorage.setItem(KEY, JSON.stringify(s));
      setSaved(s);
      setMsg({ tone: "ok", text: "Paired. Approvals for this user will show up here." });
    } catch (e) { fail(e); }
  };
  const answer = async (p: any, number: number, approve: boolean) => {
    if (!saved) return;
    try {
      const key = await crypto.subtle.importKey("jwk", saved.priv, { name: "ECDSA", namedCurve: "P-256" }, false, ["sign"]);
      const sig = await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, key, new TextEncoder().encode(`${p.id}:${number}:${approve ? "approve" : "deny"}`));
      const r: any = await api.post("/auth/push/respond", { authenticator_id: saved.id, challenge_id: p.id, number, approve, signature: b64u(sig) });
      setMsg({ tone: r.status === "approved" ? "ok" : "bad", text: r.status === "approved" ? "Approved." : r.status === "mismatch" ? "That was not the number on the screen. The request was refused." : "Denied." });
      load();
    } catch (e) { fail(e); }
  };
  const load = () => { if (saved) api.get<any>("/auth/push/pending", { authenticator_id: saved.id }).then((r) => setItems(r.items)).catch(fail); };
  useEffect(() => { load(); const t = setInterval(load, 3000); return () => clearInterval(t); }, [saved?.id]);

  return (
    <div className="mx-auto max-w-md p-4">
      <h1 className="text-xl font-semibold">Simulated authenticator</h1>
      <p className="text-sm text-ink-muted">A stand-in for the phone app. Development only.</p>
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      {!saved ? (
        <Card title="Pair this phone">
          <p className="text-sm">In the portal open Security settings and choose Pair a phone. Type the code it shows.</p>
          <TextField label="Pairing code" value={code} onChange={(e) => setCode(e.target.value.toUpperCase())} />
          <button className="btn btn-primary mt-2" onClick={pair}>Pair</button>
        </Card>
      ) : (
        <Card title="Approvals waiting">
          {items.length === 0 && <p className="text-sm text-ink-muted">Nothing waiting.</p>}
          {items.map((p) => (
            <div key={p.id} className="mb-3 border-b pb-3">
              <div className="font-medium">{p.purpose.replace(/_/g, " ")}</div>
              <div className="text-sm">{Object.entries(p.details || {}).map(([k, v]) => `${k}: ${v}`).join(" | ")}</div>
              <p className="mt-1 text-sm">Pick the number shown in the portal.</p>
              <div className="flex gap-2">{p.options.map((n: number) => <button key={n} className="btn btn-secondary text-lg" onClick={() => answer(p, n, true)}>{n}</button>)}<button className="btn btn-ghost" onClick={() => answer(p, p.options[0], false)}>Deny</button></div>
            </div>
          ))}
          <Badge tone="ok">Paired</Badge> <button className="btn btn-ghost" onClick={() => { localStorage.removeItem(KEY); setSaved(null); setItems([]); }}>Forget this phone</button>
        </Card>
      )}
    </div>
  );
}
