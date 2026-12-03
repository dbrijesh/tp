p = "app/core/screens.py"
s = open(p, encoding="utf-8").read()
new = '''    ("sam-system", "System settings", "/backoffice/sam/system", "Back Office", "Global settings, version details and cache control.", ["Find the setting you want to change.", "Type the new value and send it for approval.", "A second person approves it under Products and classes of service, Pending changes."]),
]

SCREEN_IDS'''
if "sam-system" not in s:
    s = s.replace("]\n\nSCREEN_IDS", new, 1)
    open(p, "w", encoding="utf-8").write(s)
p = "../frontend/src/app/routes.tsx"
s = open(p, encoding="utf-8").read()
add = '''  { screen: "sam-system", path: "/backoffice/sam/system", el: L(() => import("@/features/backoffice/SystemSettings"), "SystemSettings"), any: ["bo.clients.view"], staff: true },
'''
if "sam-system" not in s:
    j = s.index("\n", s.index('{ screen: "sam-catalogue"')) + 1
    s = s[:j] + add + s[j:]
    open(p, "w", encoding="utf-8").write(s)
