def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:50])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
R = "frontend/src/app/routes.tsx"
sub(R, '  { screen: "fileops-workflows",', '''  { screen: "purge-jobs", path: "/backoffice/fileops/purge", el: L(() => import("@/features/backoffice/PurgeJobs"), "PurgeJobs"), any: ["bo.fileops.view"], staff: true },
  { screen: "file-testing", path: "/backoffice/fileops/testing", el: L(() => import("@/features/backoffice/FileTesting"), "FileTesting"), any: ["bo.fileops.view"], staff: true },
  { screen: "special-delivery", path: "/backoffice/fileops/special-reports", el: L(() => import("@/features/backoffice/SpecialDelivery"), "SpecialDelivery"), any: ["bo.fileops.view"], staff: true },
  { screen: "fileops-workflows",''')
sub("frontend/src/app/nav.ts", '{ label: "File workflows", path: "/backoffice/fileops/workflows", any: ["bo.fileops.view"], screen: "fileops-workflows" }', '{ label: "File workflows", path: "/backoffice/fileops/workflows", any: ["bo.fileops.view"], screen: "fileops-workflows" }, { label: "File testing", path: "/backoffice/fileops/testing", any: ["bo.fileops.view"], screen: "file-testing" }, { label: "Special report delivery", path: "/backoffice/fileops/special-reports", any: ["bo.fileops.view"], screen: "special-delivery" }, { label: "Purge and legal holds", path: "/backoffice/fileops/purge", any: ["bo.fileops.view"], screen: "purge-jobs" }')
sub("backend/app/core/screens.py", '    ("fileops-workflows",', '''    ("purge-jobs", "Purge jobs and legal holds", "/backoffice/fileops/purge", "Back Office", "See what each purge job removes, run it, and place legal holds that keep a client's data.", ["Choose Dry run to count what would go without removing it.", "Running for real needs the approver right.", "A different person must release a hold."]),
    ("file-testing", "File testing", "/backoffice/fileops/testing", "Back Office", "Check a partner's file without loading it, or make a test file for a partner to try.", ["Choose an interface, then a file to check.", "The result lists each rejected record and what is wrong.", "Nothing is loaded or sent."]),
    ("special-delivery", "Special report delivery", "/backoffice/fileops/special-reports", "Back Office", "See which special reports arrived today, fix pages that could not be matched to a client, and enrol clients.", ["Late shows a daily report that has not arrived by its cut-off.", "Pages to fix lists pages with no matching client.", "Enrol a client to let them see a report."]),
    ("fileops-workflows",''')
