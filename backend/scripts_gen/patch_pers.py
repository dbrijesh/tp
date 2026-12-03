p = "app/seed/world.py"
s = open(p, encoding="utf-8").read()
s = s.replace("from app.models.ops import ApprovalRule\n", "from app.models.ops import ApprovalRule\nfrom app.models.sam import Personnel\n", 1) if "import Personnel" not in s else s
old = '        W["staff"][login] = u.id\n'
new = '''        W["staff"][login] = u.id
        n = len(W["staff"])
        team = {"ops": "ACH Ops", "fraud": "Fraud", "compliance": "Compliance", "specialist": "Client Services", "content": "Client Services", "platform_admin": "Platform", "account_researcher": "Wire Ops", "auditor": "Audit", "fileops_config": "FileOps", "fileops_approver": "FileOps", "ops_supervisor": "Wire Ops"}[role]
        s.add(Personnel(id=uuid7(), employee_id=f"E{1000 + n}", user_id=u.id, name=display, title=role.replace("_", " ").title(), department="Operations" if team in ("ACH Ops", "Wire Ops", "FileOps") else team, team=team, region="East", branch="HQ",
                        manager_employee_id=None if login == "sup1" else "E1012", email=u.email, phone=u.mobile, status="active", start_date="2022-01-10", sso_id=f"{login}@demobank.example",
                        limits_json={"wire_release": 250_000_000_000 if login == "sup1" else 50_000_000_000, "cutoff_extension_minutes": 60 if login == "sup1" else 15}))
'''
assert old in s
s = s.replace(old, new, 1)
open(p, "w", encoding="utf-8").write(s)
