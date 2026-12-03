p = "tests/test_enh25_special_reports.py"
s = open(p, encoding="utf-8").read()
old = '''    c = app_client
    await _clean()
    async with read_session() as s:
        name, data = await special.demo_report(s, "ACH_RETURN_DETAIL", companies=["northwind", "maple"])'''
new = '''    c = app_client
    await _clean()
    async with write_session() as s:                                                                                            # other tests change enrolments in the shared database
        for short in ("northwind", "maple"):
            co = await s.scalar(select(Company).where(func.lower(Company.short_code) == short))
            await special.enroll(s, co.id, ["*"])
    async with read_session() as s:
        name, data = await special.demo_report(s, "ACH_RETURN_DETAIL", companies=["northwind", "maple"])'''
assert old in s
open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
