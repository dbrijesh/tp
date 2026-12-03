p = "app/fileops/special.py"
s = open(p, encoding="utf-8").read()
old = '''            for p in g["pages"]:
                s.add(SpecialReportPage(report_id=rid, company_id=company.id, account_id=acct_id, page_no=p.no, text=p.text))
                await s.execute(text("INSERT INTO special_report_fts(body, report_id, company_id, page_no, account_id) VALUES (:b, :r, :c, :p, :a)"), {"b": p.text, "r": rid, "c": company.id, "p": p.no, "a": acct_id or ""})'''
new = '''            for no, p in enumerate(g["pages"], 1):  # pages are numbered within the report, not within the source file
                s.add(SpecialReportPage(report_id=rid, company_id=company.id, account_id=acct_id, page_no=no, text=p.text))
                await s.execute(text("INSERT INTO special_report_fts(body, report_id, company_id, page_no, account_id) VALUES (:b, :r, :c, :p, :a)"), {"b": p.text, "r": rid, "c": company.id, "p": no, "a": acct_id or ""})'''
assert old in s
open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
