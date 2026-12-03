p = "app/core/screens.py"
s = open(p, encoding="utf-8").read()
new = '''    ("report-catalogue", "Report catalogue", "/reports/catalogue", "Reports", "Find any report, choose Summary or Detail, set the period and run it.", ["Search or pick a category.", "Choose a report.", "Choose Summary or Detail and a period.", "Choose Run."]),
]

SCREEN_IDS'''
if "report-catalogue" not in s:
    s = s.replace("]\n\nSCREEN_IDS", new, 1)
    open(p, "w", encoding="utf-8").write(s)
p = "../frontend/src/app/routes.tsx"
s = open(p, encoding="utf-8").read()
add = '''  { screen: "report-catalogue", path: "/reports/catalogue", el: L(() => import("@/features/reports/Catalogue"), "ReportCatalogue"), any: ["reports.view"] },
  { screen: "report-catalogue", path: "/backoffice/reports", el: lazy(() => import("@/features/reports/Catalogue").then((m) => ({ default: () => <m.ReportCatalogue staff /> }))), any: ["bo.ops.view"], staff: true },
'''
if "report-catalogue" not in s:
    j = s.index("\n", s.index('{ screen: "report-library"')) + 1
    s = s[:j] + add + s[j:]
    open(p, "w", encoding="utf-8").write(s)
