p = "app/core/screens.py"
s = open(p, encoding="utf-8").read()
new = '''    ("sam-txn-types", "Transaction types and groups", "/backoffice/sam/txn-types", "Back Office", "How host transaction codes map to a type, a BAI2 code and groups.", ["Search for a host code or filter by group.", "Add a code or change one. Each change needs two approvers.", "Approve it under Products and classes of service, Pending changes."]),
]

SCREEN_IDS'''
if "sam-txn-types" not in s:
    s = s.replace("]\n\nSCREEN_IDS", new, 1)
    open(p, "w", encoding="utf-8").write(s)
p = "../frontend/src/app/routes.tsx"
s = open(p, encoding="utf-8").read()
add = '''  { screen: "sam-txn-types", path: "/backoffice/sam/txn-types", el: L(() => import("@/features/backoffice/TxnTypes"), "TxnTypes"), any: ["bo.clients.view"], staff: true },
'''
if "sam-txn-types" not in s:
    j = s.index("\n", s.index('{ screen: "sam-catalogue"')) + 1
    s = s[:j] + add + s[j:]
    open(p, "w", encoding="utf-8").write(s)
