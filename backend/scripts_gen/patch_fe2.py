"""Adds the SAM catalogue page, its registry rows and routes."""
cat = '''

export function SamCatalogue() {
  useScreen("sam-catalogue", "Products and classes of service");
  const [tab, setTab] = useState("products");
  const prod = useGet<any>(tab === "products" ? "/sam/products" : null);
  const cos = useGet<any>(tab === "cos" ? "/sam/cos" : null);
  const hold = useGet<any>(tab === "holding" ? "/sam/holding-companies" : null);
  const log = useGet<any>(tab === "unmask" ? "/sam/unmask-log" : null);
  const chg = useGet<any>(tab === "changes" ? "/sam/changes" : null);
  const dec = useMut((v: any) => api.post(`/sam/changes/${v.id}/${v.op}`, {}), { okMessage: "Saved" });
  const can = useCan("bo.clients.approve");
  return (
    <div>
      <PageHeader screenId="sam-catalogue" title="Products and classes of service" subtitle="What clients can be enrolled in, the limits each class sets, holding companies, pending changes and unmask history." />
      <Tabs value={tab} onChange={setTab} tabs={[{ key: "products", label: "Products" }, { key: "cos", label: "Classes of service" }, { key: "holding", label: "Holding companies" }, { key: "changes", label: "Pending changes" }, { key: "unmask", label: "Unmask log" }]} />
      {tab === "products" && <DataTable columns={[{ key: "code", label: "Code" }, { key: "name", label: "Product" }, { key: "companies_enrolled", label: "Companies enrolled" }]} rows={prod.data?.items} rowKey={(r: any) => r.code} loading={prod.isLoading} error={prod.error} caption="Products" emptyTitle="No products" />}
      {tab === "cos" && <DataTable columns={[{ key: "code", label: "Code" }, { key: "name", label: "Class" }, { key: "version", label: "Version" }, { key: "companies", label: "Companies" }]} rows={cos.data?.items} rowKey={(r: any) => r.code} loading={cos.isLoading} error={cos.error} caption="Classes of service" emptyTitle="No classes" />}
      {tab === "holding" && <DataTable columns={[{ key: "name", label: "Holding company" }, { key: "status", label: "Status", render: (r: any) => <StatusBadge status={r.status ?? "active"} /> }, { key: "member_companies", label: "Members" }]} rows={hold.data?.items} rowKey={(r: any) => r.id} loading={hold.isLoading} error={hold.error} caption="Holding companies" emptyTitle="None yet" />}
      {tab === "changes" && <DataTable columns={[{ key: "summary", label: "Change" }, { key: "area", label: "Area" }, { key: "status", label: "Status", render: (r: any) => <StatusBadge status={r.status} /> }, { key: "act", label: "", render: (r: any) => can && r.status === "pending" ? <span className="flex gap-2"><button className="btn-primary" onClick={() => dec.mutate({ id: r.id, op: "approve" })}>Approve</button><button className="btn-secondary" onClick={() => dec.mutate({ id: r.id, op: "reject" })}>Decline</button></span> : null }]} rows={chg.data?.items} rowKey={(r: any) => r.id} loading={chg.isLoading} error={chg.error} caption="Changes" emptyTitle="No changes" />}
      {tab === "unmask" && <DataTable columns={[{ key: "user", label: "Who", render: (r: any) => r.user_name ?? r.user_id }, { key: "reason", label: "Reason" }, { key: "created_at", label: "When", render: (r: any) => fmtDateTime(r.created_at) }]} rows={log.data?.items} rowKey={(r: any) => r.id} loading={log.isLoading} error={log.error} caption="Unmask log" emptyTitle="No unmask events" />}
    </div>
  );
}
'''
p = "../frontend/src/features/backoffice/Sam.tsx"
s = open(p, encoding="utf-8").read()
if "SamCatalogue" not in s:
    s = s.replace("StatusBadge } from", "StatusBadge, Tabs } from", 1) + cat
    open(p, "w", encoding="utf-8").write(s)

p = "app/core/screens.py"
s = open(p, encoding="utf-8").read()
new = '''    ("sam-catalogue", "Products and classes of service", "/backoffice/sam/catalogue", "Back Office", "Products, classes of service, holding companies, pending changes and the unmask log.", ["Pick a tab.", "Open the list you need.", "Approve or decline a pending change if you are the checker."]),
    ("fileops-console", "File operations", "/backoffice/fileops", "Back Office", "Files due today, interfaces, runs and rejected records.", ["Start on Today to see late or failed files.", "Open Runs to see what failed and where.", "Open Rejects to see records that need repair."]),
]

SCREEN_IDS'''
if "sam-catalogue" not in s:
    s = s.replace("]\n\nSCREEN_IDS", new, 1)
    open(p, "w", encoding="utf-8").write(s)

p = "../frontend/src/app/routes.tsx"
s = open(p, encoding="utf-8").read()
add = '''  { screen: "sam-catalogue", path: "/backoffice/sam/catalogue", el: L(() => import("@/features/backoffice/Sam"), "SamCatalogue"), any: ["bo.clients.view"], staff: true },
  { screen: "fileops-console", path: "/backoffice/fileops", el: L(() => import("@/features/backoffice/FileOps"), "FileOpsConsole"), any: ["bo.fileops.view"], staff: true },
'''
if "sam-catalogue" not in s:
    j = s.index("\n", s.index('{ screen: "sam-agents"')) + 1
    s = s[:j] + add + s[j:]
    open(p, "w", encoding="utf-8").write(s)
