import { useState } from "react";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, PageHeader } from "@/components/ui/Layout";
import { fmtDateTime } from "@/lib/dates";

const CH: Record<string, string> = { in_app: "In the portal", email: "Email", sms: "Text message", push: "Phone notification", webhook: "Webhook" };

/** SAM-286..290: choose how you hear about each alert, set quiet hours and digests. Bank-required alerts can change channel but not be switched off. */
export function AlertChoices() {
  useScreen("alert-choices", "Alert choices");
  const cat = useGet<any>("/alerts2/catalog");
  const def = useGet<any>("/alerts2/preferences");
  const hist = useGet<any>("/alerts2/history");
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [q, setQ] = useState<any>(null);
  const d = def.data?.defaults;
  const form = q || (d ? { quiet_start: d.quiet_start || "", quiet_end: d.quiet_end || "", tz: d.tz || "America/New_York", digest: d.digest || "none" } : null);
  const save = (key: string, body: any, ok: string) => api.put(`/alerts2/preferences/${encodeURIComponent(key)}`, body).then(() => { setMsg({ tone: "ok", text: ok }); cat.refetch(); def.refetch(); }).catch((e) => setMsg({ tone: "bad", text: e.message }));
  return (
    <div>
      <PageHeader screenId="alert-choices" title="Alert choices" subtitle="Pick what you hear about and how. Alerts the bank requires stay on, but you can choose where they go." />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      <Card title="Quiet hours and digests">
        {form && (
          <div className="grid gap-2 md:grid-cols-5">
            <TextField label="Quiet from (HH:MM)" value={form.quiet_start} onChange={(e) => setQ({ ...form, quiet_start: e.target.value })} />
            <TextField label="Quiet until (HH:MM)" value={form.quiet_end} onChange={(e) => setQ({ ...form, quiet_end: e.target.value })} />
            <TextField label="Time zone" value={form.tz} onChange={(e) => setQ({ ...form, tz: e.target.value })} />
            <SelectField label="Digest" value={form.digest} onChange={(e) => setQ({ ...form, digest: e.target.value })} options={[{ value: "none", label: "One by one" }, { value: "hourly", label: "Hourly" }, { value: "daily", label: "Daily at 8:00" }]} />
            <button className="btn btn-primary self-end" onClick={() => save("*", { quiet_start: form.quiet_start || null, quiet_end: form.quiet_end || null, tz: form.tz, digest: form.digest, channels: d.channels }, "Saved.")}>Save</button>
          </div>
        )}
        <p className="mt-2 text-xs text-ink-muted">Urgent security alerts ignore quiet hours and are never held for a digest.</p>
      </Card>
      <Card title="Your alerts">
        <ul className="divide-y divide-line">
          {cat.data?.items?.map((a: any) => {
            const chans: string[] = a.channels || a.default_channels || ["in_app"];
            return (
              <li key={a.key} className="py-2 flex flex-wrap items-center gap-3">
                <div className="grow">
                  <p className="font-medium">{a.name} {a.mandatory && <Badge tone="warn">Required by the bank</Badge>}</p>
                  <p className="text-xs text-ink-muted">Sent to: {chans.map((c) => CH[c] || c).join(", then ")}</p>
                </div>
                {!a.mandatory && <label className="flex items-center gap-1 text-sm"><input type="checkbox" checked={a.enabled} onChange={(e) => save(a.key, { enabled: e.target.checked, channels: a.channels, params: a.my_params }, e.target.checked ? "Alert on." : "Alert off.")} /> On</label>}
                {["in_app", "email", "sms", "push"].map((c) => (
                  <label key={c} className="flex items-center gap-1 text-xs"><input type="checkbox" disabled={c === "in_app" && a.mandatory} checked={chans.includes(c)}
                    onChange={(e) => save(a.key, { enabled: a.enabled, params: a.my_params, channels: e.target.checked ? [...chans, c] : chans.filter((x) => x !== c) }, "Channels saved.")} /> {CH[c]}</label>
                ))}
              </li>
            );
          })}
        </ul>
      </Card>
      <Card title="Recent alerts and how they were delivered">
        <ul className="text-sm space-y-1">
          {hist.data?.items?.slice(0, 15).map((h: any) => (
            <li key={h.id}><b>{h.title}</b> <Badge>{h.status}</Badge> <span className="text-ink-muted">{fmtDateTime(h.at)}: {h.attempts.map((a: any) => `${CH[a.channel] || a.channel} ${a.status}${a.fallback_of ? ` (instead of ${a.fallback_of})` : ""}`).join(", ") || "waiting"}</span></li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
