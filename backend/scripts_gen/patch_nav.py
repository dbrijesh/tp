p = "../frontend/src/app/nav.ts"
s = open(p, encoding="utf-8").read()

s = s.replace("MessageSquare, PiggyBank, Plug, Receipt, Settings, ShieldAlert, Users, Wallet,", "MessageSquare, Network, PiggyBank, Plug, Receipt, Settings, ShieldAlert, Sparkles, Users, Wallet,", 1)

# client: assistants group before Learn, catalogue in Reports, access tools in Administration
s = s.replace('  { label: "Learn", icon: LifeBuoy,', '''  { label: "Assistants", icon: Sparkles, any: ["assistant.use"], items: [{ label: "Ask an assistant", path: "/agents", any: ["assistant.use"], screen: "agents" }, { label: "Proposals", path: "/agents/proposals", any: ["assistant.use"], screen: "agent-proposals" }] },
  { label: "Learn", icon: LifeBuoy,''', 1)
s = s.replace('{ label: "Report library", path: "/reports/library", any: ["reports.view"], screen: "report-library" },', '{ label: "Report catalogue", path: "/reports/catalogue", any: ["reports.view"], screen: "report-catalogue" }, { label: "Report library", path: "/reports/library", any: ["reports.view"], screen: "report-library" },', 1)
s = s.replace('{ label: "Access reviews", path: "/admin/reviews", any: ["admin.users.view"], screen: "admin-reviews" }] },', '{ label: "Access reviews", path: "/admin/reviews", any: ["admin.users.view"], screen: "admin-reviews" }, { label: "Access tools", path: "/admin/access", any: ["admin.entitlements.view"], screen: "admin-access" }] },', 1)

# bank staff: SAM group, file operations, assistants, reports
bo_new = '''  { label: "Bank administration", icon: Network, any: ["bo.clients.view", "bo.ops.view", "bo.access.review", "bo.audit.view"], items: [
    { label: "SAM home", path: "/backoffice/sam", any: ["bo.ops.view"], screen: "sam-home" }, { label: "Products and classes", path: "/backoffice/sam/catalogue", any: ["bo.clients.view"], screen: "sam-catalogue" },
    { label: "Transaction types", path: "/backoffice/sam/txn-types", any: ["bo.clients.view"], screen: "sam-txn-types" }, { label: "Personnel", path: "/backoffice/sam/personnel", any: ["bo.clients.view"], screen: "sam-personnel" },
    { label: "System settings", path: "/backoffice/sam/system", any: ["bo.health.view"], screen: "sam-system" }, { label: "Account research", path: "/backoffice/sam/trace", any: ["bo.ops.view"], screen: "sam-trace" },
    { label: "Staff access reviews", path: "/backoffice/sam/reviews", any: ["bo.access.review"], screen: "sam-access-reviews" }, { label: "Break-glass", path: "/backoffice/sam/emergency", any: ["bo.audit.view"], screen: "sam-break-glass" },
    { label: "Agent oversight", path: "/backoffice/sam/agents", any: ["bo.ops.view"], screen: "sam-agents" }] },
  { label: "File operations", icon: Plug, any: ["bo.fileops.view"], items: [{ label: "FileOps console", path: "/backoffice/fileops", any: ["bo.fileops.view"], screen: "fileops-console" }] },
  { label: "Assistants and reports", icon: Sparkles, items: [{ label: "Assistants", path: "/backoffice/agents", screen: "agents" }, { label: "Proposals", path: "/backoffice/agents/proposals", screen: "agent-proposals" }, { label: "Report catalogue", path: "/backoffice/reports", any: ["bo.ops.view"], screen: "report-catalogue" }] },
'''
s = s.replace('  { label: "Platform", icon: Settings, any: ["bo.config.edit"', bo_new + '  { label: "Platform", icon: Settings, any: ["bo.config.edit"', 1)
open(p, "w", encoding="utf-8").write(s)

# the system settings page is read with the health permission on the API, so the route must ask for the same
p = "../frontend/src/app/routes.tsx"
s = open(p, encoding="utf-8").read()
old = '"SystemSettings"), any: ["bo.clients.view"]'
assert old in s
open(p, "w", encoding="utf-8").write(s.replace(old, '"SystemSettings"), any: ["bo.health.view"]', 1))
