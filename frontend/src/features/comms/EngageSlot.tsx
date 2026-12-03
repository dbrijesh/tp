import { useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import { useStore } from "@/lib/store";

type Item = { id: string; channel: "banner" | "interstitial"; purpose: string; title: string; body: string; requires_ack: boolean };

/** SAM-220/221: banners at the top of a screen and interstitials after sign-in, chosen by the bank for this screen and this person. A notice that needs an acknowledgement cannot be dismissed. */
export function EngageSlot() {
  const screen = useStore((s) => s.helpScreen);
  const [items, setItems] = useState<Item[]>([]);
  const seen = useRef<Set<string>>(new Set());
  useEffect(() => {
    let live = true;
    api.get<{ items: Item[] }>(`/engage/active${screen ? `?screen=${encodeURIComponent(screen)}` : ""}`).then((r) => { if (live) setItems(r.items); }).catch(() => { if (live) setItems([]); });
    return () => { live = false; };
  }, [screen]);
  useEffect(() => {
    items.forEach((i) => { const k = `${i.id}:${screen}`; if (!seen.current.has(k)) { seen.current.add(k); api.post(`/engage/${i.id}/event`, { kind: "impression", channel: i.channel, screen }).catch(() => undefined); } });
  }, [items, screen]);
  const send = (i: Item, kind: string) => api.post(`/engage/${i.id}/event`, { kind, channel: i.channel, screen }).then(() => setItems((l) => l.filter((x) => x.id !== i.id || kind === "click"))).catch(() => undefined);
  const modal = items.find((i) => i.channel === "interstitial");
  return (
    <>
      {items.filter((i) => i.channel === "banner").map((i) => (
        <div key={i.id} role="status" className="mb-3 flex items-start justify-between gap-3 rounded border border-line bg-surface-alt px-4 py-3 text-sm">
          <div><b>{i.title}</b> <span>{i.body}</span></div>
          <div className="flex gap-2"><button className="underline" onClick={() => send(i, "click")}>Learn more</button><button className="underline" onClick={() => send(i, "dismiss")}>Dismiss</button></div>
        </div>
      ))}
      {modal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" role="dialog" aria-modal="true" aria-label={modal.title}>
          <div className="max-w-lg rounded bg-surface p-6 shadow-pop">
            <h2 className="mb-2 text-lg font-semibold">{modal.title}</h2>
            <p className="mb-4 whitespace-pre-wrap text-sm">{modal.body}</p>
            {modal.requires_ack ? <button className="btn btn-primary" onClick={() => send(modal, "ack")}>Acknowledge</button> : <button className="btn btn-primary" onClick={() => send(modal, "dismiss")}>Continue</button>}
          </div>
        </div>
      )}
    </>
  );
}
