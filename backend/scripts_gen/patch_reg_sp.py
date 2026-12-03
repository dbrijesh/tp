def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:50])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
sub("frontend/src/app/routes.tsx", '  { screen: "report-catalogue",', '  { screen: "special-reports", path: "/reports/special", el: L(() => import("@/features/reports/SpecialReports"), "SpecialReports"), any: ["reports.special.view"] },\n  { screen: "report-catalogue",')
sub("frontend/src/app/nav.ts", '{ label: "Report catalogue", path: "/reports/catalogue"', '{ label: "Special reports", path: "/reports/special", any: ["reports.special.view"], screen: "special-reports" }, { label: "Report catalogue", path: "/reports/catalogue"')
sub("frontend/src/app/nav.ts", 'any: ["reports.view", "statements.view", "documents.view"], items: [', 'any: ["reports.view", "statements.view", "documents.view", "reports.special.view"], items: [')
sub("backend/app/core/screens.py", '    ("report-catalogue",', '    ("special-reports", "Special reports", "/reports/special", "Reports", "Reports the bank\'s systems produce for you, such as ACH returns, account analysis and EDI reports. Open, search, print or download them.", ["Pick a report from the list to read it.", "Type words in Search inside reports to find an account number, amount or trace.", "Select reports and choose Download as ZIP to save several at once."]),\n    ("report-catalogue",')
