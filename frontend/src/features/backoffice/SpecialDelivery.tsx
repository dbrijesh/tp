import { useState } from "react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, PageHeader, Tabs } from "@/components/ui/Layout";
import { fmtDateTime } from "@/lib/dates";
import { toast, useCan } from "@/lib/store";

/** Where each special report product stands today, which pages could not be matched to a client, and which clients receive what. */
export function SpecialDelivery() {
  useScreen("special-delivery", "Special report delivery");
  const [tab, setTab] = useState("status");
  const canEnrol = useCan("bo.clients.edit");
  const status = useGet<any>("/fileops/special-reports/status");
  const repair = useGet<any>(tab === "repair" ? "/fileops/special-reports/repair" : null);
  const clients = useGet<any>(tab === "enrol" ? "/sam/legal-holds/clients" : null);
  const prods = useGet<any>(tab === "enrol" ? "/fileops/special-reports/products" : null);
  const [e, setE] = useState({ company_id: "", product: "", reason: "" });
  const enrol = useMut(async () => { await api.post("/fileops/special-reports/enrol", { company_id: e.company_id, products: [e.product], reason: e.reason }); toast("ok", "Client enrolled."); setE({ company_id: "", product: "", reason: "" }); }, { quiet: false });
  const miss: string[] = status.data?.missing ?? [];

  return (
    <div className="space-y-3">
      <PageHeader screenId="special-delivery" title="Special report delivery" subtitle="Reports from the bank systems, split by client and account." />
      {miss.length > 0 && <Alert tone="warn">{miss.length} daily report(s) have not arrived yet: {miss.join(", ")}. Check the interface in the FileOps console.</Alert>}
      <Tabs value={tab} onChange={setTab} tabs={[{ key: "status", label: "Today" }, { key: "repair", label: `Pages to fix${status.data?.repair_queue ? ` (${status.data.repair_queue})` : ""}` }, { key: "enrol", label: "Enrol a client" }]} />
      {tab === "status" && (
        <DataTable
          columns={[
            { key: "name", label: "Report" }, { key: "interface", label: "Interface" }, { key: "frequency", label: "How often" },
            { key: "last_received", label: "Last received", render: (r: any) => (r.last_received ? fmtDateTime(r.last_received) : "Never") },
            { key: "reports_today", label: "Today", align: "right" },
            { key: "missing", label: "State", render: (r: any) => (r.missing ? <Badge tone="warn">Late</Badge> : <Badge tone="success">OK</Badge>) },
          ]}
          rows={status.data?.products} rowKey={(r: any) => r.code} loading={status.isLoading} error={status.error} caption="Special report delivery" columnPicker={false}
        />
      )}
      {tab === "repair" && (
        <DataTable
          columns={[{ key: "interface", label: "Interface" }, { key: "page", label: "Page", align: "right" }, { key: "error", label: "What is wrong" }, { key: "preview", label: "Start of page" }]}
          rows={repair.data?.items} rowKey={(r: any) => r.id} loading={repair.isLoading} error={repair.error} caption="Pages that could not be matched" columnPicker={false} emptyTitle="Every page was matched to a client"
        />
      )}
      {tab === "enrol" && (
        <Card title="Enrol a client in a report">
          {!canEnrol && <Alert tone="info">Enrolling a client needs the client edit right.</Alert>}
          <div className="grid gap-3 md:grid-cols-4">
            <SelectField label="Client" value={e.company_id} onChange={(x) => setE({ ...e, company_id: x.target.value })} options={[{ value: "", label: "Choose a client" }, ...(clients.data?.items ?? []).map((c: any) => ({ value: c.id, label: c.name }))]} />
            <SelectField label="Report" value={e.product} onChange={(x) => setE({ ...e, product: x.target.value })} options={[{ value: "", label: "Choose a report" }, { value: "*", label: "All reports" }, ...(prods.data?.items ?? []).map((p: any) => ({ value: p.code, label: p.name }))]} />
            <TextField label="Reason" value={e.reason} onChange={(x) => setE({ ...e, reason: x.target.value })} />
            <div className="flex items-end"><button className="btn btn-primary" disabled={!canEnrol || !e.company_id || !e.product || e.reason.trim().length < 3 || enrol.isPending} onClick={() => enrol.mutate(undefined)}>Enrol</button></div>
          </div>
        </Card>
      )}
    </div>
  );
}
