def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
S = "backend/app/domain/pospay/service.py"
sub(S, 're.match(r"^R\d{2}$", reason or "")', 're.match(r"^R\d{2}(\s|$)", reason or "")')
sub(S, '''description=f"ACH DEBIT RETURNED {reason or 'R29'} {exc.originator_name}"[:240], sec_code=exc.sec_code,
                                    rail_subtype=reason or "R29",''', '''description=f"ACH DEBIT RETURNED {(reason or 'R29')[:3]} {exc.originator_name}"[:240], sec_code=exc.sec_code,
                                    rail_subtype=(reason or "R29")[:3],''')
F = "frontend/src/features/fraud/Fraud.tsx"
sub(F, '''  const [open, setOpen] = useState<any>(null);
  const q = useGet<any>("/pp-exceptions", { status, kind, limit: 300 });''', '''  const [open, setOpen] = useState<any>(null);
  const [view, setView] = useState("auth");   // ACH only: debits a filter stopped, or entries the bank already posted for you to review
  const review = kind === "ach" ? view === "review" : undefined;
  const q = useGet<any>("/pp-exceptions", { status, kind, review, limit: 300 });''')
sub(F, '''      <Tabs tabs={[{ key: "open", label: "To decide" }''', '''      {kind === "ach" && <Tabs tabs={[{ key: "auth", label: "Stopped by a rule" }, { key: "review", label: "ACH review" }]} value={view} onChange={setView} />}
      {review && <p className="my-2 text-sm text-ink-muted">These debits are already on your account. Accept them, or return them with a Nacha return code before the cut-off.</p>}
      <Tabs tabs={[{ key: "open", label: "To decide" }''')
sub(F, '''{ key: "status", label: "Status", render: (e: any) => <StatusBadge status={e.status} /> }, { key: "a", label: "", render: (e: any) => e.status === "open" && canDecide && <span className="flex gap-1"><button className="btn btn-sm btn-primary" onClick={(ev) => { ev.stopPropagation(); setDec({ decision: "pay", ids: [e.id] }); }}>Pay</button>''', '''{ key: "status", label: "Status", render: (e: any) => <span className="flex gap-1"><StatusBadge status={e.status} />{e.final_status && <Badge tone="ok">Final</Badge>}</span> }, { key: "a", label: "", render: (e: any) => e.status === "open" && canDecide && <span className="flex gap-1"><button className="btn btn-sm btn-primary" onClick={(ev) => { ev.stopPropagation(); setDec({ decision: "pay", ids: [e.id] }); }}>{review ? "Accept" : "Pay"}</button>''')
sub(F, '''          {open.reasons.map((r: any) => <Alert key={r.code} tone="warn">{r.text}</Alert>)}''', '''          {open.reasons.map((r: any) => <Alert key={r.code} tone="warn">{r.text}</Alert>)}
          {open.final_status && <Alert tone="ok">Final: the bank confirmed this item as {open.final_status}.</Alert>}
          {(open.trail_json ?? []).length > 0 && <div><h3 className="mb-1 text-sm font-semibold">History</h3><ol className="space-y-1 text-sm">{open.trail_json.map((t: any, i: number) => <li key={i}><span className="text-ink-muted">{fmtDateTime(t.at)}</span> <b>{t.step}</b>. {t.detail}{t.ref ? ` (${t.ref})` : ""}</li>)}</ol></div>}''')
