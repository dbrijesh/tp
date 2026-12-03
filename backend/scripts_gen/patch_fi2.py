def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))

e = "app/fileops/extracts.py"
sub(e, '    month_end = clock.today().day == clock.month_end(clock.today()).day if hasattr(clock, "month_end") else False\n', '    month_end = (clock.today() + timedelta(days=1)).day == 1\n')
sub(e, "from collections import Counter\n", "from collections import Counter\nfrom datetime import timedelta\n")
sub(e, 'FINAL" if clock.today().day >= 28 else "DAILY"', 'FINAL" if (clock.today() + timedelta(days=1)).day == 1 else "DAILY"')
sv = "app/fileops/service.py"
sub(sv, '''        else:
            name, data, n, total = _empty_outbound(iface)
        run.totals_json''', '''        elif handler in ("billing_service_out", "billing_count_out", "user_state_out", "configurable_out"):
            from app.fileops import extracts
            fn = {"billing_service_out": extracts.billing_service, "billing_count_out": extracts.billing_counts, "user_state_out": extracts.user_state, "configurable_out": extracts.configurable}[handler]
            name, data, n, total = await fn(s, iface)
        else:
            name, data, n, total = _empty_outbound(iface)
        run.totals_json''')
sub(sv, '''    return f"{iface['id']}_{stamp}.out", body.encode(), 0, Decimal(0)''', '''    return f"{iface.get('host_file_name') or iface['id']}_{stamp}.out", body.encode(), 0, Decimal(0)''')
