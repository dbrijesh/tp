"""One-off: register governance router, seed extra staff, extend BJ-13. Safe to rerun."""
p = "app/api.py"
s = open(p, encoding="utf-8").read()
if "domain.sam.governance" not in s:
    s = s.replace('    ("app.domain.sam.research", ("router",)),', '    ("app.domain.sam.research", ("router",)),\n    ("app.domain.sam.governance", ("router",)),', 1)
    open(p, "w", encoding="utf-8").write(s)

p = "app/seed/world.py"
s = open(p, encoding="utf-8").read()
if "platform2" not in s:
    s = s.replace('("platform1", "Pat Okafor", "platform_admin"),', '("platform1", "Pat Okafor", "platform_admin"), ("platform2", "Pia Danvers", "platform_admin"), ("res1", "Rae Sutton", "account_researcher"),\n         ("aud1", "Avery Quill", "auditor"),', 1)
    open(p, "w", encoding="utf-8").write(s)

p = "app/fileops/service.py"
s = open(p, encoding="utf-8").read()
if "escalate_overdue" not in s:
    s = s.replace('''    from app.entitlements import admin as eadm
    return {"expired": await eadm.expire_grants(s)}''', '''    from app.entitlements import admin as eadm
    from app.entitlements import governance as gov
    # ENT-18 expire grants, ENT-19 escalate overdue recertification lines, ENT-29 end emergency access that ran out
    return {"expired": await eadm.expire_grants(s), "escalated": await gov.escalate_overdue(s), "break_glass_expired": await gov.expire_break_glass(s)}''', 1)
    open(p, "w", encoding="utf-8").write(s)
print("ok")
