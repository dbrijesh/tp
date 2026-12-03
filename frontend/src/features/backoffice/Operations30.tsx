import { useState } from "react";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, PageHeader } from "@/components/ui/Layout";
import { fmtDateTime } from "@/lib/dates";
import { useCan } from "@/lib/store";

const word = (s: string) => s.replace(/_/g, " ");
const STATE_TONE: Record<string, "ok" | "bad" | "warn" | "neutral"> = { green: "ok", amber: "warn", red: "bad", up: "ok", degraded: "warn", down: "bad", open: "bad", acknowledged: "warn", resolved: "ok", done: "ok", proposed: "warn", rejected: "neutral", reversed: "neutral", failed: "bad" };
const mins = (s?: number | null) => (s == null ? "n/a" : s < 120 ? `${Math.round(s)} s` : s < 7200 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`);

/** SAM-240..249: one calendar for every rail. The cut-off console, calendar changes with an impact report, and holiday loads. */
export function CalendarAdmin() {
  useScreen("sam-calendar", "Calendar and cut-offs");
  const canEdit = useCan("bo.calendar.edit"), canApprove = useCan("bo.calendar.approve"), canExtend = useCan("bo.cutoff.extend");
  const con = useGet<any>("/sam/calendar/console");
  const changes = useGet<any>("/sam/calendar/changes");
  const cals = useGet<any>("/sam/calendar/calendars");
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [f, setF] = useState({ change_type: "closure", calendar_codes: "USD-FED,USD-ACH", dates: "", name: "Bank closure", rail: "wire_domestic", time: "16:00" });
  const [sim, setSim] = useState<any>(null);
  const [ext, setExt] = useState({ rail: "wire_domestic", minutes: "15", reason: "" });
  const [load, setLoad] = useState({ calendar: "USD-FED", year: String(new Date().getFullYear() + 1) });
  const body = () => (f.change_type === "cutoff" ? { change_type: "cutoff", rail: f.rail, time: f.time } : { change_type: f.change_type, calendar_codes: f.calendar_codes.split(",").map((x) => x.trim()).filter(Boolean), dates: f.dates.split(",").map((x) => x.trim()).filter(Boolean), name: f.name });
  const act = (p: Promise<any>, ok: string) => p.then((r) => { setMsg({ tone: "ok", text: ok }); con.refetch(); changes.refetch(); return r; }).catch((e) => setMsg({ tone: "bad", text: e.message }));
  return (
    <div>
      <PageHeader screenId="sam-calendar" title="Calendar and cut-offs" subtitle="See every cut-off live, hold one open, and release a calendar change only after you have seen what it moves." />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      <Card title="Cut-off console">
        <DataTable caption="Cut-offs today" rows={con.data?.rails} rowKey={(r: any) => `${r.rail}-${r.product}`} loading={con.isLoading} emptyTitle="No cut-offs"
          columns={[{ key: "label", label: "Window", render: (r: any) => r.label || r.rail }, { key: "cutoff", label: "Cut-off" },
            { key: "state", label: "Now", render: (r: any) => <Badge tone={STATE_TONE[r.state]}>{!r.business_day ? "closed day" : r.open ? (r.minutes_left == null ? "open" : `${r.minutes_left} min left`) : "closed"}</Badge> },
            { key: "pending_items", label: "Waiting" }, { key: "pending_value", label: "Value waiting" }, { key: "predicted_more", label: "Still to arrive" },
            { key: "ext", label: "Held open", render: (r: any) => r.extensions.map((e: any) => `${e.company} until ${e.until}`).join("; ") || "" }]} />
        {canExtend && (
          <div className="mt-3 grid gap-2 md:grid-cols-4">
            <TextField label="Rail" value={ext.rail} onChange={(e) => setExt({ ...ext, rail: e.target.value })} />
            <TextField label="Minutes" value={ext.minutes} onChange={(e) => setExt({ ...ext, minutes: e.target.value })} />
            <div className="md:col-span-2"><TextField label="Reason" value={ext.reason} onChange={(e) => setExt({ ...ext, reason: e.target.value })} /></div>
            <button className="btn btn-secondary" onClick={() => act(api.post("/sam/calendar/extensions", { rail: ext.rail, minutes: Number(ext.minutes), reason: ext.reason }), "Cut-off extension recorded. If it needs a second person it waits for them.")}>Hold open for everyone</button>
          </div>
        )}
      </Card>
      <Card title="Propose a change">
        <div className="grid gap-2 md:grid-cols-4">
          <SelectField label="Type" value={f.change_type} onChange={(e) => setF({ ...f, change_type: e.target.value })} options={[{ value: "closure", label: "Closure" }, { value: "cutoff", label: "Cut-off time" }]} />
          {f.change_type === "closure" ? (<>
            <TextField label="Calendars" value={f.calendar_codes} onChange={(e) => setF({ ...f, calendar_codes: e.target.value })} />
            <TextField label="Dates (YYYY-MM-DD, comma separated)" value={f.dates} onChange={(e) => setF({ ...f, dates: e.target.value })} />
            <TextField label="Name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
          </>) : (<>
            <TextField label="Rail" value={f.rail} onChange={(e) => setF({ ...f, rail: e.target.value })} />
            <TextField label="New time (HH:MM)" value={f.time} onChange={(e) => setF({ ...f, time: e.target.value })} />
          </>)}
        </div>
        <div className="mt-2 flex gap-2">
          <button className="btn btn-secondary" onClick={() => api.post("/sam/calendar/simulate", body()).then(setSim).catch((e) => setMsg({ tone: "bad", text: e.message }))}>Show what it moves</button>
          {canEdit && <button className="btn btn-primary" onClick={() => act(api.post("/sam/calendar/changes", body()), "Draft saved with its impact report. Send it for review when you are ready.")}>Save as draft</button>}
        </div>
        {sim && (
          <div className="mt-3 text-sm">
            <p className="font-medium">{sim.counts.payments} payments, {sim.counts.recurring} recurring schedules, {sim.counts.jobs} batch jobs and {sim.counts.positive_pay} positive pay windows move. {sim.client_count} clients are affected.</p>
            <DataTable caption="Payments that move" rows={sim.items.payments.slice(0, 20)} rowKey={(r: any) => r.id} emptyTitle="No payments move"
              columns={[{ key: "company", label: "Client" }, { key: "reference", label: "Reference" }, { key: "amount", label: "Amount" }, { key: "before", label: "Before" }, { key: "after", label: "After" }]} />
            <Alert tone="info" title={sim.notice.title}>{sim.notice.text}</Alert>
          </div>
        )}
      </Card>
      <Card title="Changes">
        <DataTable caption="Calendar changes" rows={changes.data?.items} rowKey={(r: any) => `${r.key}-${r.version}`} emptyTitle="No changes yet"
          columns={[{ key: "title", label: "Change" }, { key: "state", label: "State", render: (r: any) => <Badge>{word(r.state)}</Badge> }, { key: "impact", label: "Moves", render: (r: any) => (r.impact ? `${r.impact.payments} payments, ${r.clients} clients` : "") },
            { key: "notice", label: "Notice", render: (r: any) => r.notice?.status || "" },
            { key: "a", label: "", render: (r: any) => (
              <span className="flex gap-2">
                {canEdit && r.state === "draft" && <button className="underline" onClick={() => act(api.post(`/sam/calendar/changes/${r.key}/${r.version}/submit`, {}), "Sent for review.")}>Send for review</button>}
                {canApprove && r.state === "in_review" && <button className="underline" onClick={() => act(api.post(`/sam/calendar/changes/${r.key}/${r.version}/approve`, {}), "Approved.")}>Approve</button>}
                {canApprove && r.state === "approved" && <button className="underline" onClick={() => act(api.post(`/sam/calendar/changes/${r.key}/${r.version}/release`, { send_notice: true }), "Released. Affected clients were told.")}>Release and tell clients</button>}
              </span>) }]} />
        <a className="mt-2 inline-block underline text-sm" href="/api/v1/sam/calendar/export">Export for examiners (CSV)</a>
      </Card>
      {canEdit && (
        <Card title="Holiday loads">
          <p className="text-sm text-ink-muted">A load brings in a year of holidays as a draft. Nothing changes until someone else approves it.</p>
          <div className="mt-2 grid gap-2 md:grid-cols-4">
            <SelectField label="Calendar" value={load.calendar} onChange={(e) => setLoad({ ...load, calendar: e.target.value })} options={(cals.data?.items || []).map((c: any) => ({ value: c.code, label: `${c.code} (${c.interface || "24x7"})` }))} />
            <TextField label="Year" value={load.year} onChange={(e) => setLoad({ ...load, year: e.target.value })} />
            <button className="btn btn-secondary self-end" onClick={() => act(api.post("/sam/calendar/loads", { calendar: load.calendar, year: Number(load.year) }), "Holiday load saved as a draft.")}>Load holidays</button>
          </div>
        </Card>
      )}
    </div>
  );
}

/** SAM-250..262: one screen for the payment flow. Hops with counts and latency, stuck items, alerts, runbook steps, incidents and partners. */
export function FlowMonitor() {
  useScreen("sam-flow", "Flow monitor");
  const canAct = useCan("bo.aiops.act"), canApprove = useCan("bo.aiops.approve"), canDev = useCan("bo.dev.simulator");
  const flow = useGet<any>("/sam/aiops/flow");
  const alerts = useGet<any>("/sam/aiops/alerts", { status: "open" });
  const runs = useGet<any>("/sam/aiops/runs", { status: "proposed" });
  const incs = useGet<any>("/sam/aiops/incidents");
  const parts = useGet<any>("/sam/aiops/partners");
  const sla = useGet<any>("/sam/aiops/sla");
  const stuck = useGet<any>("/sam/aiops/stuck");
  const faults = useGet<any>(canDev ? "/sam/aiops/faults" : null);
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [pick, setPick] = useState<{ rail: string; hop: string } | null>(null);
  const items = useGet<any>(pick ? `/sam/aiops/flow/${pick.rail}/${pick.hop}/items` : null);
  const [ft, setFt] = useState({ kind: "drop_acks", rail: "ach_credit", hop: "network_send", partner: "FED_ACH" });
  const all = () => { flow.refetch(); alerts.refetch(); runs.refetch(); incs.refetch(); parts.refetch(); sla.refetch(); stuck.refetch(); faults.refetch?.(); };
  const act = (p: Promise<any>, ok: string) => p.then(() => { setMsg({ tone: "ok", text: ok }); all(); }).catch((e) => setMsg({ tone: "bad", text: e.message }));
  const hops: any[] = flow.data?.hops || [];
  const rails = Array.from(new Set<string>((flow.data?.items || []).map((i: any) => i.rail)));
  const cell = (rail: string, hop: string) => (flow.data?.items || []).find((i: any) => i.rail === rail && i.hop === hop);
  return (
    <div>
      <PageHeader screenId="sam-flow" title="Flow monitor" subtitle="Where every payment is right now, what is stuck, and what to do about it."
        actions={canAct ? <button className="btn btn-secondary" onClick={() => act(api.post("/sam/aiops/detect", {}), "Checks ran.")}>Run checks now</button> : undefined} />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      {sla.data?.items?.filter((s: any) => s.breach_predicted).map((s: any) => <Alert key={s.rail} tone="warn" title={`${s.label} cut-off at risk`}>{s.message}</Alert>)}
      <Card title="Hops by rail">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <caption className="sr-only">Items in flight, time at the hop and stuck items per rail and hop</caption>
            <thead><tr><th className="text-left p-1">Rail</th>{hops.filter((h) => h.id !== "settlement" || true).map((h) => <th key={h.id} className="text-left p-1">{h.label}</th>)}</tr></thead>
            <tbody>{rails.map((r) => (
              <tr key={r} className="border-t border-line"><th className="text-left p-1">{word(r)}</th>
                {hops.map((h) => { const c = cell(r, h.id); return (
                  <td key={h.id} className="p-1">{c ? <button className="text-left underline-offset-2 hover:underline" onClick={() => setPick({ rail: r, hop: h.id })}>
                    <span className="font-medium">{c.in_flight}</span> waiting{c.stuck > 0 && <> <Badge tone="bad">{c.stuck} stuck</Badge></>}<br /><span className="text-xs text-ink-muted">p50 {mins(c.p50_s)}, p95 {mins(c.p95_s)}{c.reject_rate ? `, rejects ${(c.reject_rate * 100).toFixed(0)}%` : ""}</span></button> : ""}</td>); })}
              </tr>))}</tbody>
          </table>
        </div>
        {pick && (
          <div className="mt-3">
            <p className="font-medium">Waiting at {word(pick.hop)} on {word(pick.rail)}</p>
            <DataTable caption="Items waiting" rows={items.data?.items} rowKey={(r: any) => r.flow_id} emptyTitle="Nothing waiting"
              columns={[{ key: "company", label: "Client" }, { key: "amount", label: "Amount" }, { key: "age_s", label: "Waiting", render: (r: any) => mins(r.age_s) }, { key: "flow_id", label: "Trace", render: (r: any) => (r.simulated ? "Simulated" : <a className="underline" href={`/backoffice/payments/${r.flow_id}`}>Open payment trace</a>) }]} />
          </div>
        )}
      </Card>
      <Card title="Incidents to review">
        <DataTable caption="Incidents" rows={(incs.data?.items || []).filter((i: any) => ["candidate", "open"].includes(i.status))} rowKey={(r: any) => r.id} emptyTitle="No incidents"
          columns={[{ key: "title", label: "Incident" }, { key: "probable_cause", label: "Probable cause" }, { key: "status", label: "State", render: (r: any) => <Badge>{r.status}</Badge> }, { key: "banner_status", label: "Client banner" },
            { key: "a", label: "", render: (r: any) => canAct && (
              <span className="flex gap-2">
                {r.status === "candidate" && <><button className="underline" onClick={() => act(api.post(`/sam/aiops/incidents/${r.id}/decision`, { accept: true }), "Incident opened.")}>Accept</button><button className="underline" onClick={() => act(api.post(`/sam/aiops/incidents/${r.id}/decision`, { accept: false }), "Dismissed.")}>Dismiss</button></>}
                {r.status === "open" && canApprove && r.banner_status !== "confirmed" && <button className="underline" onClick={() => act(api.post(`/sam/aiops/incidents/${r.id}/banner`, {}), "Banner is showing to clients.")}>Confirm client banner</button>}
                {r.status === "open" && <button className="underline" onClick={() => act(api.post(`/sam/aiops/incidents/${r.id}/resolve`, {}), "Resolved. The banner is cleared and the report is saved.")}>Resolve</button>}
              </span>) }]} />
      </Card>
      <Card title="Runbook steps waiting for you">
        <DataTable caption="Proposed runbook steps" rows={runs.data?.items} rowKey={(r: any) => r.id} emptyTitle="Nothing waiting"
          columns={[{ key: "runbook_id", label: "Runbook" }, { key: "step_type", label: "Step", render: (r: any) => word(r.step_type) }, { key: "text", label: "What it does", render: (r: any) => r.params_json?.text }, { key: "risk", label: "Risk", render: (r: any) => <Badge tone={r.risk === "high" ? "bad" : r.risk === "medium" ? "warn" : "ok"}>{r.risk}</Badge> },
            { key: "a", label: "", render: (r: any) => canAct && <span className="flex gap-2"><button className="underline" onClick={() => act(api.post(`/sam/aiops/runs/${r.id}/decision`, { approve: true }), "Step run.")}>Run</button><button className="underline" onClick={() => act(api.post(`/sam/aiops/runs/${r.id}/decision`, { approve: false }), "Step declined.")}>Decline</button></span> }]} />
      </Card>
      <Card title="Open alerts">
        <DataTable caption="Open alerts" rows={alerts.data?.items} rowKey={(r: any) => r.id} emptyTitle="No open alerts"
          columns={[{ key: "kind", label: "Kind", render: (r: any) => <Badge tone={r.severity === "high" ? "bad" : r.severity === "medium" ? "warn" : "neutral"}>{r.kind}</Badge> }, { key: "message", label: "What happened" }, { key: "created_at", label: "Raised", render: (r: any) => fmtDateTime(r.created_at) },
            { key: "a", label: "", render: (r: any) => canAct && <button className="underline" onClick={() => act(api.post(`/sam/aiops/alerts/${r.id}/ack`, {}), "Acknowledged.")}>Acknowledge</button> }]} />
      </Card>
      <Card title="Stuck items">
        <DataTable caption="Stuck items" rows={stuck.data?.items?.slice(0, 30)} rowKey={(r: any) => r.flow_id} emptyTitle="Nothing is stuck"
          columns={[{ key: "rail", label: "Rail", render: (r: any) => word(r.rail) }, { key: "hop", label: "Hop", render: (r: any) => word(r.hop) }, { key: "company", label: "Client" }, { key: "age_s", label: "Waiting", render: (r: any) => mins(r.age_s) }, { key: "expected_s", label: "Expected", render: (r: any) => mins(r.expected_s) }]} />
      </Card>
      <Card title="Partners">
        <DataTable caption="Partner health" rows={parts.data?.items} rowKey={(r: any) => r.partner} emptyTitle="No partners"
          columns={[{ key: "partner", label: "Partner" }, { key: "status", label: "Status", render: (r: any) => <Badge tone={STATE_TONE[r.status]}>{r.status}</Badge> }, { key: "last_message_at", label: "Last message", render: (r: any) => (r.last_message_at ? fmtDateTime(r.last_message_at) : "none") },
            { key: "error_rate", label: "Errors", render: (r: any) => `${(r.error_rate * 100).toFixed(0)}%` }, { key: "p95_s", label: "Slowest 5%", render: (r: any) => mins(r.p95_s) }, { key: "in_flight", label: "In flight" }]} />
      </Card>
      {canDev && faults.data && (
        <Card title="Simulated faults (dev panel)">
          <div className="grid gap-2 md:grid-cols-5">
            <SelectField label="Fault" value={ft.kind} onChange={(e) => setFt({ ...ft, kind: e.target.value })} options={faults.data.kinds.map((k: string) => ({ value: k, label: word(k) }))} />
            <TextField label="Rail" value={ft.rail} onChange={(e) => setFt({ ...ft, rail: e.target.value })} />
            <SelectField label="Hop" value={ft.hop} onChange={(e) => setFt({ ...ft, hop: e.target.value })} options={faults.data.hops.map((h: string) => ({ value: h, label: word(h) }))} />
            <SelectField label="Partner" value={ft.partner} onChange={(e) => setFt({ ...ft, partner: e.target.value })} options={faults.data.partners} />
            <button className="btn btn-secondary self-end" onClick={() => act(api.post("/sam/aiops/faults", ft), "Fault started. Run checks to see the alert.")}>Start fault</button>
          </div>
          <DataTable caption="Faults" rows={faults.data.items} rowKey={(r: any) => r.id} emptyTitle="No faults"
            columns={[{ key: "kind", label: "Fault", render: (r: any) => word(r.kind) }, { key: "rail", label: "Rail" }, { key: "hop", label: "Hop" }, { key: "partner", label: "Partner" }, { key: "active", label: "State", render: (r: any) => (r.active ? "running" : "ended") },
              { key: "a", label: "", render: (r: any) => r.active && <button className="underline" onClick={() => act(api.post(`/sam/aiops/faults/${r.id}/clear`, {}), "Fault ended.")}>End</button> }]} />
        </Card>
      )}
    </div>
  );
}
