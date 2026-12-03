def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
e = "app/fileops/extracts.py"
sub(e, "    lines = [_header(iface, d, \"FINAL\" if (clock.today() + timedelta(days=1)).day == 1 else \"DAILY\")]\n    total = 0\n",
    '''    from app.fileops import special
    from app.models.fileops import SpecialReport
    for r in (await s.scalars(select(SpecialReport).where(func.date(SpecialReport.created_at) == day))).all():  # SRP-11: every report delivered counts toward billing
        cnt[(r.company_id, r.account_id, special.products().get(r.product_code, {}).get("fee_code", "SRP009"))] += 1
    lines = [_header(iface, d, "FINAL" if (clock.today() + timedelta(days=1)).day == 1 else "DAILY")]
    total = 0
''')
