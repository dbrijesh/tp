p = "../frontend/src/features/payees/Payees.tsx"
s = open(p, encoding="utf-8").read()
old_start = '      {p.pending_change && <div className="mb-3"><Alert tone="info" title="A change is waiting for approval">'
i = s.index(old_start)
j = s.index("\n", i)
s = s[:i] + '      {p.pending_change && <PendingChange id={p.id} />}' + s[j:]
comp = '''
/** NOTE-30: what the waiting change would alter, side by side. Account numbers are masked by the server. */
function PendingChange({ id }: { id: string }) {
  const rv = useGet<any>(`/payees/${id}/review`);
  const rows: any[] = rv.data?.changes ?? [];
  return (
    <div className="mb-3">
      <Alert tone="info" title="A change is waiting for approval">Payments use the current details until it is approved.{rv.data?.bank_details_change ? ` Bank details are changing, so payments to the new details are held for ${rv.data.cool_off_hours} hours after approval.` : ""}</Alert>
      {rows.length > 0 && (
        <table className="mt-2 w-full text-sm" aria-label="Changes waiting for approval">
          <thead><tr className="text-left text-xs text-ink-muted"><th className="py-1">What</th><th>Now</th><th>After the change</th></tr></thead>
          <tbody>{rows.map((r) => (
            <tr key={r.field} className={r.bank_detail ? "bg-warn/10" : ""}><td className="py-1 pr-3 font-medium">{r.label}{r.bank_detail && <Badge tone="warn">Bank detail</Badge>}</td><td className="pr-3">{r.current ?? "None"}</td><td className="font-semibold">{r.proposed ?? "Removed"}</td></tr>
          ))}</tbody>
        </table>
      )}
    </div>
  );
}
'''
if "function PendingChange" not in s:
    k = s.index("\nexport function PayeeDetail") if "\nexport function PayeeDetail" in s else None
    assert k is not None
    s = s[:k] + comp + s[k:]
open(p, "w", encoding="utf-8").write(s)
