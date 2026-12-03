p = "tests/test_enh25_pospay.py"
s = open(p, encoding="utf-8").read()
s = s.replace('''    a = (await s.scalars(select(Account).where(Account.account_number_enc.is_not(None), Account.status == "open", Account.is_external.is_(False), Account.currency == "USD").order_by(Account.id).limit(1))).first()''', '''    nw = await _northwind_id()
    a = (await s.scalars(select(Account).where(Account.company_id == nw, Account.account_number_enc.is_not(None), Account.status == "open", Account.is_external.is_(False), Account.currency == "USD").order_by(Account.id).limit(1))).first()''')
s = s.replace('''    me = login_for = None
    h = await login(c, "northwind" if company == (await _northwind_id()) else "maple", "pospay1") if company != (await _northwind_id()) else u["pp"]
''', '''    h = u["pp"]
''')
s = s.replace("    _ = (co, me, login_for)\n", "")
s = s.replace("        co = (await s.get(Account, aid)).company_id\n", "")
s = s.replace("        eid, company = e.id, e.company_id\n", "        eid = e.id\n")
open(p, "w", encoding="utf-8").write(s)
