p = "app/core/screens.py"
s = open(p, encoding="utf-8").read()
new = '''    ("sam-personnel", "Personnel", "/backoffice/sam/personnel", "Back Office", "Bank staff, approval limits, leavers and who looks after which customers.", ["Search by name or filter by team.", "Pick a person to see their customers and limits.", "Send a limit change for approval, or end access for someone who has left."]),
]

SCREEN_IDS'''
if "sam-personnel" not in s:
    s = s.replace("]\n\nSCREEN_IDS", new, 1)
    open(p, "w", encoding="utf-8").write(s)
p = "../frontend/src/app/routes.tsx"
s = open(p, encoding="utf-8").read()
add = '''  { screen: "sam-personnel", path: "/backoffice/sam/personnel", el: L(() => import("@/features/backoffice/Personnel"), "Personnel"), any: ["bo.clients.view"], staff: true },
'''
if "sam-personnel" not in s:
    j = s.index("\n", s.index('{ screen: "sam-catalogue"')) + 1
    s = s[:j] + add + s[j:]
    open(p, "w", encoding="utf-8").write(s)
