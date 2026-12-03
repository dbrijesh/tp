"""One-off: wire phase 21 into catalog, entitlement loader and models. Safe to rerun."""
p = "app/entitlements/catalog.py"
s = open(p, encoding="utf-8").read()
if "bo.research.unmask" not in s:
    s = s.replace('''    ("bo.fileops.reverse", "Reverse loads and backfill"),
]''', '''    ("bo.fileops.reverse", "Reverse loads and backfill"),
    ("bo.research.unmask", "Unmask sensitive fields with a reason"), ("bo.breakglass.approve", "Approve emergency access"), ("bo.access.review", "Run staff access reviews"),
]''', 1)
    s = s.replace('''    "platform_admin": BO_ALL,
}''', '''    "platform_admin": BO_ALL,
    # ENT-27: the remaining SAM staff roles. Least rights that do the job; none can approve its own changes.
    "help_desk_1": ["bo.clients.view", "bo.support.reset"],
    "help_desk_2": ["bo.clients.view", "bo.support.reset", "bo.support.impersonate"],
    "account_researcher": ["bo.clients.view", "bo.ops.view", "bo.research.unmask"],
    "auditor": ["bo.clients.view", "bo.ops.view", "bo.audit.view", "bo.fileops.view", "bo.health.view", "bo.access.review"],
    "relationship_manager": ["bo.clients.view", "bo.crm.act"],
    "config_manager": ["bo.config.edit", "bo.ops.config", "bo.clients.view"],
    "config_approver": ["bo.clients.approve", "bo.clients.view"],
    "personnel_admin": ["bo.access.review", "bo.clients.view"],
    "sam_super_admin": [p for p in BO_ALL if p != "bo.breakglass.approve"],
}''', 1)
    s = s.replace('"platform_admin": "Platform administrator"}', '"platform_admin": "Platform administrator", "help_desk_1": "Help desk tier 1", "help_desk_2": "Help desk tier 2", "account_researcher": "Account researcher",\n                "auditor": "Auditor", "relationship_manager": "Relationship manager", "config_manager": "Configuration manager (maker)", "config_approver": "Configuration approver (checker)",\n                "personnel_admin": "Personnel administrator", "sam_super_admin": "SAM super admin"}', 1)
    open(p, "w", encoding="utf-8").write(s)

p = "app/entitlements/service.py"
s = open(p, encoding="utf-8").read()
if "governance" not in s:
    a = '        ent.perms = set(STAFF_ROLES.get(user.staff_role or "", []))\n'
    s = s.replace(a, a + '''        from app.entitlements import governance

        if await governance.active_break_glass(s, user.id):  # ENT-29: emergency role for 2 hours; the short cache TTL makes expiry bite quickly
            ent.perms |= set(STAFF_ROLES["platform_admin"])
''', 1)
    open(p, "w", encoding="utf-8").write(s)

q = "app/models/__init__.py"
t = open(q, encoding="utf-8").read()
if "enh21" not in t:
    open(q, "a", encoding="utf-8").write("from app.models.enh21 import *  # noqa: F401,F403\n")
print("ok")
