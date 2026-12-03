def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))

sub("backend/app/core/screens.py", '    ("fileops-console", "File operations",', '''    ("fileops-workflows", "File workflows", "/backoffice/fileops/workflows", "Back Office", "Set up and schedule file processing: connections to servers and mailboxes, workflows, changes waiting and run history.", ["Open Connections to add an SFTP, FTP or TIBCO mailbox and test it.", "Choose New workflow to build one from a template.", "Changes to live workflows need a second person to approve."]),
    ("fileops-workflow", "File workflow", "/backoffice/fileops/workflows/:code", "Back Office", "Design one workflow: when it starts, where the file comes from and what happens to it.", ["Pick when it starts, the source and the steps.", "Use Test run to try it without loading or sending anything.", "Make live sends it for approval."]),
    ("fileops-console", "File operations",''')
r = "frontend/src/app/routes.tsx"
sub(r, '  { screen: "fileops-console",', '''  { screen: "fileops-workflows", path: "/backoffice/fileops/workflows", el: L(() => import("@/features/backoffice/FileWorkflows"), "FileWorkflows"), any: ["bo.fileops.view"], staff: true },
  { screen: "fileops-workflow", path: "/backoffice/fileops/workflows/:code", el: L(() => import("@/features/backoffice/FileWorkflowDesigner"), "FileWorkflowDesigner"), any: ["bo.fileops.view"], staff: true },
  { screen: "fileops-console",''')
sub("frontend/src/app/nav.ts", '''items: [{ label: "FileOps console", path: "/backoffice/fileops", any: ["bo.fileops.view"], screen: "fileops-console" }]''',
    '''items: [{ label: "FileOps console", path: "/backoffice/fileops", any: ["bo.fileops.view"], screen: "fileops-console" }, { label: "File workflows", path: "/backoffice/fileops/workflows", any: ["bo.fileops.view"], screen: "fileops-workflows" }]''')
