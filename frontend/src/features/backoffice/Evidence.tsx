import { useState } from "react";
import { api } from "@/api/client";
import { useGet } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { Alert, Badge, Card, PageHeader } from "@/components/ui/Layout";
import { useCan } from "@/lib/store";

type Msg = { tone: "ok" | "bad"; text: string } | null;
const row = (r: any, i: number) => ({ ...r, _k: i });

/** SAM-331..337: the control library, the checks that watch it, the audit seals, and evidence packs for auditors. */
export function Evidence() {
  useScreen("sam-evidence", "Evidence");
  const canBuild = useCan("bo.evidence.build"), canSeal = useCan("bo.audit.seal"), canEngage = useCan("bo.evidence.engage");
  const ctl = useGet<any>("/sam/evidence/controls");
  const packs = useGet<any>("/sam/evidence/packs");
  const ex = useGet<any>("/sam/evidence/exceptions");
  const eng = useGet<any>("/sam/evidence/engagements");
  const [msg, setMsg] = useState<Msg>(null);
  const refresh = () => { ctl.refetch(); packs.refetch(); ex.refetch(); eng.refetch(); };
  const act = (p: Promise<any>, ok: string) => p.then(() => { setMsg({ tone: "ok", text: ok }); refresh(); }).catch((e) => setMsg({ tone: "bad", text: e.message }));
  const build = () => {
    const framework = window.prompt("Framework: ffiec or soc2", "soc2"); if (!framework) return;
    const date_from = window.prompt("From, like 2026-01-01"); if (!date_from) return;
    const date_to = window.prompt("To, like 2026-12-31"); if (!date_to) return;
    act(api.post("/sam/evidence/packs", { framework, date_from, date_to }), "Evidence pack built. Download it from the list.");
  };
  const open = () => {
    const user_id = window.prompt("Auditor's user id"); if (!user_id) return;
    const name = window.prompt("Name of the engagement"); if (!name) return;
    const starts_on = window.prompt("Starts, like 2026-01-01"); if (!starts_on) return;
    const ends_on = window.prompt("Ends, like 2026-03-31"); if (!ends_on) return;
    act(api.post("/sam/evidence/engagements", { user_id, name, starts_on, ends_on }), "Engagement opened. Access ends on the last date.");
  };
  return (
    <div>
      <PageHeader screenId="sam-evidence" title="Evidence" subtitle="Controls, the checks that watch them and the packs auditors download. Every pack carries a manifest and a signature."
        actions={<span className="flex gap-2">{canBuild && <button className="btn btn-secondary" onClick={() => act(api.post("/sam/evidence/tests/run", {}), "Control tests ran.")}>Run checks</button>}
          {canSeal && <button className="btn btn-secondary" onClick={() => act(api.post("/sam/evidence/seal", {}), "Audit chain sealed.")}>Seal audit chain</button>}
          {canBuild && <button className="btn btn-primary" onClick={build}>Build pack</button>}</span>} />
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      <Card title="Controls">
        <DataTable caption="Controls" rows={ctl.data?.controls?.map(row)} rowKey={(r: any) => r._k} loading={ctl.isLoading} emptyTitle="No controls"
          columns={[{ key: "id", label: "Control" }, { key: "area", label: "Area" }, { key: "title", label: "What it says" },
            { key: "checks", label: "Checks", render: (r: any) => r.checks.length ? r.checks.map((c: any) => <Badge key={c.test} tone={c.passed == null ? "neutral" : c.passed ? "ok" : "bad"}>{c.test.replace(/_/g, " ")}</Badge>) : "None" }]} />
      </Card>
      <Card title="Control exceptions">
        <DataTable caption="Control exceptions" rows={ex.data?.items?.map(row)} rowKey={(r: any) => r._k} loading={ex.isLoading} emptyTitle="No exceptions. Every check passes."
          columns={[{ key: "at", label: "Opened", render: (r: any) => r.at.slice(0, 16).replace("T", " ") }, { key: "test", label: "Check" }, { key: "detail", label: "What failed" }, { key: "status", label: "Status" }]} />
      </Card>
      <Card title="Evidence packs">
        <DataTable caption="Evidence packs" rows={packs.data?.items?.map(row)} rowKey={(r: any) => r._k} loading={packs.isLoading} emptyTitle="No packs built yet"
          columns={[{ key: "at", label: "Built", render: (r: any) => r.at.slice(0, 16).replace("T", " ") }, { key: "framework", label: "Framework", render: (r: any) => r.framework.toUpperCase() }, { key: "period", label: "Period", render: (r: any) => `${r.from} to ${r.to}` },
            { key: "files", label: "Files" }, { key: "chain_valid", label: "Audit chain", render: (r: any) => <Badge tone={r.chain_valid ? "ok" : "bad"}>{r.chain_valid ? "Valid" : "Broken"}</Badge> },
            { key: "dl", label: "", render: (r: any) => <span className="flex gap-2"><button className="btn btn-secondary" onClick={() => api.download(`/sam/evidence/packs/${r.id}/download`, `evidence-${r.framework}.zip`).catch((e: any) => setMsg({ tone: "bad", text: e.message }))}>Download</button>
              <button className="btn btn-secondary" onClick={() => api.get(`/sam/evidence/packs/${r.id}/verify`).then((v: any) => setMsg({ tone: v.ok ? "ok" : "bad", text: v.ok ? "Every file matches the manifest and the signature is good." : `These files changed: ${v.bad_files.join(", ") || "the signature does not match"}.` })).catch((e: any) => setMsg({ tone: "bad", text: e.message }))}>Verify</button></span> }]} />
      </Card>
      <Card title="Auditor engagements" actions={canEngage ? <button className="btn btn-secondary" onClick={open}>Open engagement</button> : undefined}>
        <DataTable caption="Auditor engagements" rows={eng.data?.items?.map(row)} rowKey={(r: any) => r._k} loading={eng.isLoading} emptyTitle="No engagements. Auditors see evidence only while one is open for them."
          columns={[{ key: "name", label: "Engagement" }, { key: "user_id", label: "Auditor" }, { key: "starts_on", label: "From" }, { key: "ends_on", label: "To" }]} />
      </Card>
    </div>
  );
}
