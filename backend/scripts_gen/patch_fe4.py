p = "app/core/screens.py"
s = open(p, encoding="utf-8").read()
new = '''    ("admin-access", "Access tools", "/admin/access", "Administration", "See why someone can or cannot do something, who holds a right, pending changes, conflicts and reviews.", ["Open Why can they? and pick a person and a right.", "Read the checks in order to see where access stops.", "Use Pending changes to approve or decline a request from another administrator."]),
]

SCREEN_IDS'''
if "admin-access" not in s:
    s = s.replace("]\n\nSCREEN_IDS", new, 1)
    open(p, "w", encoding="utf-8").write(s)
p = "../frontend/src/app/routes.tsx"
s = open(p, encoding="utf-8").read()
add = '''  { screen: "admin-access", path: "/admin/access", el: L(() => import("@/features/admin/AccessTools"), "AccessTools"), any: ["admin.entitlements.view"] },
'''
if "admin-access" not in s:
    j = s.index("\n", s.index('{ screen: "admin-matrix"')) + 1
    s = s[:j] + add + s[j:]
    open(p, "w", encoding="utf-8").write(s)
