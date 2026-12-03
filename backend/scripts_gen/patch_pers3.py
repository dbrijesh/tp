p = "app/sam/personnel.py"
s = open(p, encoding="utf-8").read()
old = "        if heir.user_id:\n            for col"
new = '''        if not heir.user_id and await portfolio(s, p):
            raise AppError("VALIDATION_ERROR", "This person looks after customers. Choose a colleague who has a staff login to take them over.")
        if heir.user_id:
            for col'''
assert old in s
open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
p = "tests/test_enh20_personnel.py"
s = open(p, encoding="utf-8").read()
s = s.replace("    uid, hid = uuid7(), uuid7()\n", "    uid, hid, huid = uuid7(), uuid7(), uuid7()\n", 1)
s = s.replace("        s.add(HoldingCompany(", "        s.add(User(id=huid, company_id=None, user_type=\"bank\", login_id=\"tmpheir\", display_name=\"Temp Heir\", status=\"active\", staff_role=\"ops\", first_login_done=True))\n        s.add(HoldingCompany(", 1)
s = s.replace('{"employee_id": "E9002", "name": "Temp Heir", "team"', '{"employee_id": "E9002", "name": "Temp Heir", "login_id": "tmpheir", "team"', 1)
s = s.replace("            await s.execute(delete(User).where(User.id == uid))", "            await s.execute(delete(User).where(User.id.in_([uid, huid])))", 1)
open(p, "w", encoding="utf-8").write(s)
