import re
def sub(p, old, new, count=1):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, count))
sub("app/sam/products.yaml", "  - {code: AI, name: AI Services,", "  - {code: SPECRPT, name: Special Reports, category: Reporting, level: company, state: active, requires: [IR], features: [ach_reports, edi_reports, account_analysis, positive_pay_reports, loan_notices]}\n  - {code: AI, name: AI Services,")
c = open("app/sam/cos.yaml", encoding="utf-8").read()
c = re.sub(r"available: \[", "available: [SPECRPT, ", c)
open("app/sam/cos.yaml", "w", encoding="utf-8").write(c)
sub("app/sam/admin.py", '("reports.designer", ["RPT"]),', '("reports.special", ["SPECRPT"]), ("reports.designer", ["RPT"]),')
r = "app/sam/report_products.yaml"
t = open(r, encoding="utf-8").read()
t = t.replace(", required_product: PPAY", ", required_product: CHKPP").replace(", required_product: EDI", "")
open(r, "w", encoding="utf-8").write(t)
