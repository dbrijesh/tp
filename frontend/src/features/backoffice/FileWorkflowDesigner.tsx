import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, PageHeader, Skeleton, StatusBadge } from "@/components/ui/Layout";
import { fmtDateTime } from "@/lib/dates";
import { useCan } from "@/lib/store";

const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const EMPTY = { trigger: { kind: "schedule", schedule: { kind: "daily", times: ["06:00"], business_days_only: true } }, source: { type: "endpoint", endpoint: "", pattern: "*" }, steps: [] as any[] };

/** Build a workflow from plain choices: when it starts, where the file comes from, and the steps. Checks as you go and can test without loading or sending anything. */
export function FileWorkflowDesigner() {
  useScreen("fileops-workflow", "File workflow");
  const { code } = useParams();
  const isNew = !code || code === "new";
  const nav = useNavigate();
  const canCfg = useCan("bo.fileops.config");
  const canOp = useCan("bo.fileops.operate");
  const meta = useGet<any>("/fileops/workflow-meta");
  const wfOptions = useWorkflowOptions();
  const wf = useGet<any>(isNew ? null : `/fileops/workflows/${code}`);
  const [name, setName] = useState("");
  const [desc, setDesc] = useState("");
  const [def, setDef] = useState<any>(EMPTY);
  const [reason, setReason] = useState("");
  const [check, setCheck] = useState<any>(null);
  const [result, setResult] = useState<any>(null);
  useEffect(() => { if (wf.data) { setName(wf.data.name); setDesc(wf.data.description ?? ""); setDef(wf.data.definition); } }, [wf.data]);
  useEffect(() => {
    const t = setTimeout(() => { api.post<any>("/fileops/workflows/check", { name, definition: def }).then(setCheck).catch(() => undefined); }, 400);
    return () => clearTimeout(t);
  }, [name, def]);

  const status = wf.data?.status ?? "draft";
  const live = status !== "draft";
  const done = (d: any) => { setResult(d); wf.refetch(); };
  const save = useMut(() => isNew ? api.post<any>("/fileops/workflows", { name, description: desc || null, definition: def }) : api.put<any>(`/fileops/workflows/${code}`, { name, description: desc || null, definition: def, reason: reason || null }),
    { okMessage: live ? "Sent for approval" : "Saved", onOk: (d: any) => { if (isNew) nav(`/backoffice/fileops/workflows/${d.code}`, { replace: true }); else wf.refetch(); } });
  const run = useMut((test: boolean) => api.post<any>(`/fileops/workflows/${code}/run`, { test }), { onOk: done });
  const act = useMut((p: string) => api.post<any>(`/fileops/workflows/${code}/${p}`, { reason: reason || "Requested from the designer" }), { okMessage: "Done. Changes that need a second person are on the Changes waiting tab.", onOk: () => wf.refetch() });
  const del = useMut(() => api.del(`/fileops/workflows/${code}`), { onOk: () => nav("/backoffice/fileops/workflows") });

  if (!isNew && wf.isLoading) return <Skeleton rows={6} />;
  const m = meta.data;
  const trig = def.trigger ?? {};
  const sc = trig.schedule ?? { kind: "daily", times: ["06:00"] };
  const setTrig = (t: any) => setDef({ ...def, trigger: t });
  const setSched = (p: any) => setTrig({ ...trig, schedule: { ...sc, ...p } });
  const setStep = (i: number, p: any) => setDef({ ...def, steps: def.steps.map((s: any, j: number) => j === i ? { ...s, ...p } : s) });
  const move = (i: number, d: number) => { const a = [...def.steps]; [a[i], a[i + d]] = [a[i + d], a[i]]; setDef({ ...def, steps: a }); };
  const eps = m?.endpoints ?? [];
  const inEps = eps.filter((e: any) => e.kind !== "http" && e.direction !== "out");
  const outEps = eps.filter((e: any) => e.direction !== "in");
  const stepDefault = (t: string) => t === "process" ? { type: t, interface: "" } : t === "rename" ? { type: t, pattern: "{stem}_{yyyymmdd}.{ext}" } : t === "send" ? { type: t, endpoint: "", destination: "", name: "{name}" } : t === "notify" ? { type: t, team: "FileOps", on: "failure" } : { type: t };
  const apply = (tpl: any) => { setDef(JSON.parse(JSON.stringify(tpl.definition))); if (!name) setName(tpl.name); };
  const times: string[] = sc.times ?? [];

  return (
    <div className="space-y-3">
      <PageHeader screenId="fileops-workflow" title={isNew ? "New file workflow" : `${code}: ${wf.data?.name ?? ""}`} subtitle={isNew ? "Choose a starting point, then adjust it." : undefined}
        actions={!isNew && <span className="flex items-center gap-2"><StatusBadge status={status} />{wf.data?.version ? <Badge tone="info">Version {wf.data.version}</Badge> : null}</span>} />
      {isNew && m && <Card title="Start from"><div className="flex flex-wrap gap-2">{m.templates.map((t: any) => <button key={t.id} className="btn btn-secondary" onClick={() => apply(t)} title={t.help}>{t.name}</button>)}</div></Card>}
      <div className="grid gap-3 lg:grid-cols-3">
        <div className="space-y-3 lg:col-span-2">
          <Card title="1. Name">
            <div className="grid gap-3 sm:grid-cols-2"><TextField label="Name" value={name} onChange={(e) => setName(e.target.value)} disabled={!canCfg} /><TextField label="What it does (optional)" value={desc} onChange={(e) => setDesc(e.target.value)} disabled={!canCfg} /></div>
          </Card>
          <Card title="2. When it starts">
            <SelectField label="Starts" value={trig.kind} disabled={!canCfg} onChange={(e) => setTrig(e.target.value === "schedule" ? { kind: "schedule", schedule: sc } : e.target.value === "after" ? { kind: "after", after: [] } : { kind: e.target.value })}
              options={[{ value: "schedule", label: "On a schedule" }, { value: "file_arrival", label: "When a file arrives" }, { value: "after", label: "After another workflow finishes" }, { value: "manual", label: "Only when someone runs it" }]} />
            {trig.kind === "schedule" && (
              <div className="mt-3 space-y-2">
                <SelectField label="How often" value={sc.kind} disabled={!canCfg} onChange={(e) => setSched({ kind: e.target.value })} options={[{ value: "daily", label: "Every day" }, { value: "weekly", label: "On chosen weekdays" }, { value: "monthly", label: "Once a month" }, { value: "intraday", label: "Repeatedly during a time window" }]} />
                {sc.kind === "intraday" ? (
                  <div className="grid gap-3 sm:grid-cols-3"><TextField label="From (hh:mm)" value={sc.window?.[0] ?? ""} onChange={(e) => setSched({ window: [e.target.value, sc.window?.[1] ?? ""] })} /><TextField label="To (hh:mm)" value={sc.window?.[1] ?? ""} onChange={(e) => setSched({ window: [sc.window?.[0] ?? "", e.target.value] })} />
                    <TextField label="Every (minutes)" inputMode="numeric" value={String(sc.interval_min ?? "")} onChange={(e) => setSched({ interval_min: Number(e.target.value) || 0 })} /></div>
                ) : (
                  <TextField label="Times, separated by commas (hh:mm, bank time)" value={times.join(", ")} onChange={(e) => setSched({ times: e.target.value.split(",").map((x) => x.trim()).filter(Boolean) })} />
                )}
                {sc.kind === "weekly" && <fieldset className="flex flex-wrap gap-3"><legend className="text-sm">Days</legend>{DAYS.map((d) => <label key={d} className="text-sm"><input type="checkbox" checked={(sc.days ?? []).includes(d)} onChange={(e) => setSched({ days: e.target.checked ? [...(sc.days ?? []), d] : (sc.days ?? []).filter((x: string) => x !== d) })} /> {d}</label>)}</fieldset>}
                {sc.kind === "monthly" && <TextField label="Day of month (1 to 28)" inputMode="numeric" value={String(sc.day ?? 1)} onChange={(e) => setSched({ day: Number(e.target.value) || 1 })} />}
                <label className="block text-sm"><input type="checkbox" checked={!!sc.business_days_only} onChange={(e) => setSched({ business_days_only: e.target.checked })} /> Skip weekends and bank holidays</label>
              </div>
            )}
            {trig.kind === "after" && <SelectField label="Follows" value={trig.after?.[0] ?? ""} onChange={(e) => setTrig({ kind: "after", after: e.target.value ? [e.target.value] : [] })} options={[{ value: "", label: "Choose a workflow" }, ...wfOptions]} />}
          </Card>
          <Card title="3. Where the file comes from">
            <SelectField label="Source" value={def.source?.type} disabled={!canCfg} onChange={(e) => setDef({ ...def, source: e.target.value === "extract" ? { type: "extract", extract: "sample" } : { type: "endpoint", endpoint: "", pattern: "*" } })}
              options={[{ value: "endpoint", label: "A file on a server or mailbox" }, { value: "extract", label: "A file built from portal data" }]} />
            {def.source?.type === "endpoint" ? (
              <div className="mt-2 grid gap-3 sm:grid-cols-2">
                <SelectField label="Connection" value={def.source.endpoint} onChange={(e) => setDef({ ...def, source: { ...def.source, endpoint: e.target.value } })} options={[{ value: "", label: "Choose a connection" }, ...inEps.map((e: any) => ({ value: e.code, label: `${e.name} (${e.code})` }))]} />
                <TextField label="Pick up files named like" value={def.source.pattern ?? ""} onChange={(e) => setDef({ ...def, source: { ...def.source, pattern: e.target.value } })} help="Use * for any characters, for example PAY_*.csv" />
              </div>
            ) : (
              <SelectField label="Data" value={def.source?.extract} onChange={(e) => setDef({ ...def, source: { type: "extract", extract: e.target.value } })} options={(m?.extracts ?? []).map((x: any) => ({ value: x.code, label: `${x.label}` }))} help={(m?.extracts ?? []).find((x: any) => x.code === def.source?.extract)?.help} />
            )}
          </Card>
          <Card title="4. Steps, in order">
            <ol className="space-y-2">
              {def.steps.map((st: any, i: number) => {
                const spec = (m?.step_types ?? []).find((x: any) => x.type === st.type);
                return (
                  <li key={i} className="rounded border border-line p-2">
                    <div className="flex items-center justify-between"><strong className="text-sm">{i + 1}. {spec?.label ?? st.type}</strong>
                      {canCfg && <span className="flex gap-1"><button className="btn btn-secondary" disabled={i === 0} aria-label="Move up" onClick={() => move(i, -1)}>Up</button><button className="btn btn-secondary" disabled={i === def.steps.length - 1} aria-label="Move down" onClick={() => move(i, 1)}>Down</button><button className="btn btn-secondary" onClick={() => setDef({ ...def, steps: def.steps.filter((_: any, j: number) => j !== i) })}>Remove</button></span>}</div>
                    <p className="text-xs text-ink-muted">{spec?.help}</p>
                    <div className="mt-2 grid gap-3 sm:grid-cols-2">
                      {st.type === "process" && <SelectField label="Interface" value={st.interface} onChange={(e) => setStep(i, { interface: e.target.value })} options={[{ value: "", label: "Choose an interface" }, ...(m?.interfaces ?? []).map((x: any) => ({ value: x.id, label: `${x.id} ${x.name}` }))]} />}
                      {st.type === "rename" && <TextField label="New file name" value={st.pattern} onChange={(e) => setStep(i, { pattern: e.target.value })} help={m?.tokens?.join(" ")} />}
                      {st.type === "send" && <>
                        <SelectField label="Send to" value={st.endpoint} onChange={(e) => setStep(i, { endpoint: e.target.value })} options={[{ value: "", label: "Choose a connection" }, ...outEps.map((e: any) => ({ value: e.code, label: `${e.name} (${e.code})` }))]} />
                        <TextField label="Mailbox or folder (optional)" value={st.destination ?? ""} onChange={(e) => setStep(i, { destination: e.target.value })} />
                        <TextField label="File name there" value={st.name ?? "{name}"} onChange={(e) => setStep(i, { name: e.target.value })} /></>}
                      {st.type === "notify" && <><TextField label="Team" value={st.team} onChange={(e) => setStep(i, { team: e.target.value })} />
                        <SelectField label="Tell them" value={st.on} onChange={(e) => setStep(i, { on: e.target.value })} options={[{ value: "failure", label: "When it fails" }, { value: "success", label: "When it works" }, { value: "always", label: "Every time" }]} /></>}
                    </div>
                  </li>
                );
              })}
            </ol>
            {canCfg && <div className="mt-2 flex flex-wrap gap-2">{(m?.step_types ?? []).map((t: any) => <button key={t.type} className="btn btn-secondary" onClick={() => setDef({ ...def, steps: [...def.steps, stepDefault(t.type)] })}>Add: {t.label}</button>)}</div>}
          </Card>
        </div>
        <div className="space-y-3">
          <Card title="Check">
            {check?.problems?.length ? <Alert tone="bad" title="Fix before going live"><ul className="list-disc pl-4">{check.problems.map((p: string) => <li key={p}>{p}</li>)}</ul></Alert> : <Alert tone="ok">Looks complete.</Alert>}
            {check?.warnings?.map((w: string) => <div key={w} className="mt-2"><Alert tone="warn">{w}</Alert></div>)}
            {check?.next_runs?.length > 0 && <div className="mt-3"><strong className="text-sm">Next runs</strong><ul className="text-sm">{check.next_runs.map((t: string) => <li key={t}>{t}</li>)}</ul></div>}
          </Card>
          <Card title="Actions">
            {live && canCfg && <TextField label="Why (for a change to a live workflow)" value={reason} onChange={(e) => setReason(e.target.value)} />}
            <div className="mt-2 flex flex-wrap gap-2">
              {canCfg && <button className="btn btn-primary" disabled={save.isPending || !name} onClick={() => save.mutate(undefined)}>{live ? "Send change for approval" : "Save draft"}</button>}
              {!isNew && canOp && <button className="btn btn-secondary" disabled={run.isPending} onClick={() => run.mutate(true)}>Test run</button>}
              {!isNew && canOp && status === "active" && <button className="btn btn-secondary" disabled={run.isPending} onClick={() => run.mutate(false)}>Run now</button>}
              {!isNew && canOp && status === "active" && <button className="btn btn-secondary" onClick={() => act.mutate("pause")}>Pause</button>}
              {!isNew && canOp && status === "paused" && <button className="btn btn-secondary" onClick={() => act.mutate("resume")}>Resume</button>}
              {!isNew && canCfg && status !== "active" && status !== "retired" && <button className="btn btn-primary" disabled={!reason && status !== "draft" ? false : false} onClick={() => act.mutate("activate")}>Make live</button>}
              {!isNew && canCfg && (status === "active" || status === "paused") && <button className="btn btn-secondary" onClick={() => act.mutate("retire")}>Retire</button>}
              {!isNew && canCfg && status === "draft" && <button className="btn btn-secondary" onClick={() => del.mutate(undefined)}>Delete draft</button>}
            </div>
            {[save, run, act].map((x, i) => x.error ? <p key={i} role="alert" className="error-text mt-2">{(x.error as any).message}</p> : null)}
            <p className="mt-2 text-xs text-ink-muted">A test run does every step but loads nothing, sends nothing and marks nothing as sent. Copies go to the connection's test folder.</p>
          </Card>
          {!isNew && wf.data?.recent_runs?.length > 0 && <Card title="Recent runs"><ul className="space-y-1 text-sm">{wf.data.recent_runs.map((r: any) => <li key={r.id} className="flex justify-between gap-2"><span>{fmtDateTime(r.started_at)} {r.test && <Badge tone="info">Test</Badge>}</span><StatusBadge status={r.status} /></li>)}</ul></Card>}
        </div>
      </div>
      {result && (
        <Card title={`${result.test ? "Test run" : "Run"}: ${result.status}`}>
          {result.error && <Alert tone="bad">{result.error}</Alert>}
          <ol className="mt-2 space-y-1 text-sm">{result.steps.map((s: any, i: number) => <li key={i} className="flex gap-2"><Badge tone={s.status === "ok" ? "ok" : s.status === "warn" ? "warn" : "bad"}>{s.status}</Badge><span className="text-ink-muted">{s.file !== "-" ? `${s.file}: ` : ""}</span><span>{s.detail}</span></li>)}</ol>
        </Card>
      )}
    </div>
  );
}

function useWorkflowOptions() {
  const l = useGet<any>("/fileops/workflows");
  return (l.data?.items ?? []).map((w: any) => ({ value: w.code, label: `${w.code} ${w.name}` }));
}
