import { useRef, useState } from "react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { SelectField } from "@/components/ui/Form";
import { Alert, Card, PageHeader } from "@/components/ui/Layout";
import { toast, useCan } from "@/lib/store";

/** Check a file from a partner without loading it, or make a test file for a partner to try. Nothing here changes client data or reaches a partner mailbox. */
export function FileTesting() {
  useScreen("file-testing", "File testing");
  const canOp = useCan("bo.fileops.operate");
  const list = useGet<any>("/fileops/interfaces", { limit: 300 });
  const items: any[] = list.data?.items ?? [];
  const [code, setCode] = useState("");
  const [result, setResult] = useState<any>(null);
  const [pack, setPack] = useState<any>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const chosen = items.find((i) => i.id === code);
  const out = chosen?.direction === "out";

  const check = useMut(async () => {
    const f = fileRef.current?.files?.[0];
    if (!f) { toast("err", "Choose a file first."); return; }
    const fd = new FormData(); fd.append("file", f); setResult(await api.upload(`/fileops/interfaces/${code}/test-file`, fd));
  }, { quiet: false });
  const make = useMut(async () => { setPack(await api.post(`/fileops/interfaces/${code}/test-pack`, {})); toast("ok", "Test file made. It was not sent to the partner."); }, { quiet: false });
  const rep = result?.report;

  return (
    <div className="space-y-3">
      <PageHeader screenId="file-testing" title="File testing" subtitle="Try a file before it goes live. Nothing is loaded and nothing is sent." />
      <Card>
        <div className="grid gap-3 md:grid-cols-3">
          <SelectField label="Interface" value={code} onChange={(e) => { setCode(e.target.value); setResult(null); setPack(null); }}
            options={[{ value: "", label: "Choose an interface" }, ...items.map((i) => ({ value: i.id, label: `${i.id} ${i.name}` }))]} />
          {code && !out && <div><label className="block text-sm font-medium" htmlFor="tf">File to check</label><input id="tf" ref={fileRef} type="file" className="mt-1 block w-full text-sm" /></div>}
          <div className="flex items-end gap-2">
            {code && !out && canOp && <button className="btn btn-primary" disabled={check.isPending} onClick={() => check.mutate(undefined)}>Check file</button>}
            {code && out && canOp && <button className="btn btn-primary" disabled={make.isPending} onClick={() => make.mutate(undefined)}>Make test file</button>}
          </div>
        </div>
        {!canOp && <p className="mt-2 text-sm text-ink-muted">You can look at this page. Testing a file needs the operator right.</p>}
      </Card>
      {rep && (
        <Card title={`Result for ${rep.file}`}>
          <Alert tone={rep.rejected || !String(rep.status).startsWith("Completed") ? "warn" : "ok"}>{rep.message}</Alert>
          <p className="my-2 text-sm">{rep.read} records read, {rep.accepted} accepted, {rep.rejected} rejected. This was a test, so nothing was loaded.</p>
          {rep.rejects.length > 0 && <DataTable columns={[{ key: "record", label: "Record", align: "right" }, { key: "field", label: "Field" }, { key: "error", label: "What is wrong" }]} rows={rep.rejects} rowKey={(r: any) => `${r.record}-${r.field}`} caption="Rejected records" columnPicker={false} />}
        </Card>
      )}
      {pack && <Card title="Test file made"><p className="text-sm">{pack.status}. Find it in the test packs folder for {code}. Every record is marked as a test.</p></Card>}
    </div>
  );
}
