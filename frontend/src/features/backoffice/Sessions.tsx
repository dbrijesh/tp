import { useState } from "react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, ErrorState, Kpi, PageHeader, Skeleton } from "@/components/ui/Layout";
import { fmtDateTime } from "@/lib/dates";
import { useCan } from "@/lib/store";

const BAND: Record<string, "ok" | "warn" | "bad" | "neutral"> = { low: "ok", medium: "warn", high: "bad", critical: "bad" };
const SIGNALS = ["emulator", "remote_access_tool", "vpn_proxy", "rooted_jailbroken", "automation_framework", "impossible_travel", "hijack"];
const word = (s: string) => s.replace(/_/g, " ");

/** SAM-166..168, 174: every live client session with four scores, the trail behind a score, and ways to end one or many. */
export function Sessions() {
  useScreen("sam-sessions", "Live sessions");
  const [min, setMin] = useState("0");
  const [open, setOpen] = useState("");
  const [reason, setReason] = useState("");
  const [signal, setSignal] = useState("emulator");
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [bulk, setBulk] = useState<any>(null);
  const [rule, setRule] = useState({ part: "bot", min_score: "80", window_minutes: "60" });
  const canEnd = useCan("bo.sessions.terminate"), canApprove = useCan("bo.sessions.approve"), canInject = useCan("bo.sessions.inject");
  const list = useGet<any>("/sam/sessions", { min_risk: Number(min) || 0 }, { refetchInterval: 15_000 });
  const det = useGet<any>(open ? `/sam/sessions/${open}` : null);
  const reqs = useGet<any>("/sam/sessions/bulk");
  const run = useMut(async (fn: () => Promise<any>) => fn(), { invalidate: ["/sam/sessions", open ? `/sam/sessions/${open}` : "", "/sam/sessions/bulk"], onSuccess: () => setMsg({ tone: "ok", text: "Done." }), onError: (e: any) => setMsg({ tone: "bad", text: e.message }) } as any);
  const go = (fn: () => Promise<any>) => { setMsg(null); run.mutate(fn); };
  const params = { scope: "rule", params: { part: rule.part, min_score: Number(rule.min_score), window_minutes: Number(rule.window_minutes) } };
  return (
    <div>
      <PageHeader screenId="sam-sessions" title="Live sessions" subtitle="Who is signed in now, on what device, from where, and how risky each session looks. The list refreshes every 15 seconds." />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      <div className="grid gap-3 lg:grid-cols-5">
        <div className="space-y-2 lg:col-span-3">
          <SelectField label="Show" value={min} onChange={(e) => setMin(e.target.value)} options={[{ value: "0", label: "All sessions" }, { value: "25", label: "Medium risk and above" }, { value: "50", label: "High risk and above" }]} className="max-w-xs" />
          <DataTable caption="Live sessions" rows={list.data?.items} rowKey={(r: any) => r.id} loading={list.isLoading} error={list.error} onRowClick={(r: any) => setOpen(r.id)} emptyTitle="No live sessions"
            columns={[{ key: "user", label: "User", render: (r: any) => <span>{r.user}<span className="block text-xs text-ink-muted">{r.company}</span></span> },
              { key: "device", label: "Device", render: (r: any) => <span>{r.device.label || "Unknown"} {r.device.trusted ? <Badge tone="ok">trusted</Badge> : <Badge tone="warn">new</Badge>}</span> },
              { key: "location", label: "Where", render: (r: any) => [r.location.city, r.location.country].filter(Boolean).join(", ") || r.ip },
              { key: "scores", label: "Device / place / behaviour / bot", render: (r: any) => `${r.scores.device} / ${r.scores.location} / ${r.scores.behaviour} / ${r.scores.bot}` },
              { key: "overall", label: "Risk", render: (r: any) => <span><Badge tone={BAND[r.band]}>{r.overall}</Badge>{r.restricted && <Badge tone="warn">view-only</Badge>}</span> }]} />
        </div>
        <div className="space-y-3 lg:col-span-2">
          {!open ? <Alert tone="info">Pick a session to see why it scores the way it does.</Alert> : det.isLoading ? <Skeleton /> : det.error ? <ErrorState error={det.error} retry={() => det.refetch()} /> : (
            <Card title={`Session risk ${det.data.overall} (${det.data.band})${det.data.ended ? ", ended" : ""}`}>
              <div className="grid grid-cols-2 gap-2">{Object.entries(det.data.scores).map(([k, v]: any) => <Kpi key={k} label={k} value={v.score} sub={v.reasons.join("; ") || "No signals"} />)}</div>
              <h3 className="mt-3 text-sm font-semibold">What happened</h3>
              <ul className="text-sm">{det.data.trail.length === 0 ? <li className="text-ink-muted">Nothing unusual.</li> : det.data.trail.map((t: any, i: number) => <li key={i}>{fmtDateTime(t.at)}: {t.kind === "action" ? <b>{word(t.what)}</b> : word(t.what)} <span className="text-ink-muted">({t.source})</span>{t.value?.notice && <div className="text-xs">User was told: {t.value.notice}</div>}</li>)}</ul>
              {det.data.decisions.length > 0 && <><h3 className="mt-3 text-sm font-semibold">Policy decisions</h3><ul className="text-sm">{det.data.decisions.map((d: any, i: number) => <li key={i}>{word(d.decision)} by {d.matched_rule ? word(d.matched_rule) : "default"} (version {d.policy_version})</li>)}</ul></>}
              {canEnd && !det.data.ended && <div className="mt-3 space-y-2"><TextField label="Reason to end this session" value={reason} onChange={(e) => setReason(e.target.value)} />
                <button className="btn btn-secondary" onClick={() => go(() => api.post(`/sam/sessions/${open}/terminate`, { reason }))}>End session</button> <button className="btn btn-ghost" onClick={() => go(() => api.post(`/sam/sessions/${open}/terminate`, { reason, lock: true }))}>End and lock user</button></div>}
              {canInject && <div className="mt-3 flex items-end gap-2"><SelectField label="Inject a signal (dev)" value={signal} onChange={(e) => setSignal(e.target.value)} options={SIGNALS.map((s) => ({ value: s, label: word(s) }))} /><button className="btn btn-secondary" onClick={() => go(() => api.post(`/sam/sessions/${open}/signals`, { signal }))}>Inject</button></div>}
            </Card>
          )}
          {canEnd && (
            <Card title="End many sessions">
              <div className="grid grid-cols-3 gap-2">
                <SelectField label="Score" value={rule.part} onChange={(e) => setRule({ ...rule, part: e.target.value })} options={["bot", "device", "location", "behaviour", "overall"].map((v) => ({ value: v, label: v }))} />
                <TextField label="At least" value={rule.min_score} onChange={(e) => setRule({ ...rule, min_score: e.target.value })} inputMode="numeric" />
                <TextField label="Active in last (min)" value={rule.window_minutes} onChange={(e) => setRule({ ...rule, window_minutes: e.target.value })} inputMode="numeric" />
              </div>
              <button className="btn btn-secondary mt-2" onClick={() => api.post("/sam/sessions/bulk/preview", params).then(setBulk).catch((e) => setMsg({ tone: "bad", text: e.message }))}>Show what would end</button>
              {bulk && <Alert tone={bulk.count ? "warn" : "info"}>{bulk.count} session(s) match{bulk.needs_second_approval ? ". More than 50, so a second person must approve." : "."} {bulk.sample.map((s: any) => s.user).join(", ")}</Alert>}
              {bulk?.count > 0 && <><TextField label="Reason" value={reason} onChange={(e) => setReason(e.target.value)} /><button className="btn btn-primary mt-2" onClick={() => go(() => api.post("/sam/sessions/bulk", { ...params, reason }))}>Request</button></>}
              <DataTable caption="Bulk requests" rows={reqs.data?.items} rowKey={(r: any) => r.id} emptyTitle="No requests yet"
                columns={[{ key: "scope", label: "Scope" }, { key: "count", label: "Sessions" }, { key: "status", label: "Status", render: (r: any) => <Badge>{r.status}</Badge> },
                  { key: "act", label: "", render: (r: any) => r.status === "pending" && canApprove ? <button className="btn btn-secondary" onClick={() => go(() => api.post(`/sam/sessions/bulk/${r.id}/approve`, {}))}>Approve</button> : r.status === "approved" ? <button className="btn btn-primary" onClick={() => go(() => api.post(`/sam/sessions/bulk/${r.id}/run`, {}))}>End them</button> : null }]} />
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}
