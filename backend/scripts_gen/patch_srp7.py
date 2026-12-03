import re
p = "app/sam/cos.yaml"
lines = open(p, encoding="utf-8").read().split("\n")
out = []
for ln in lines:
    m = re.match(r"\s*- \{code: (\w+),", ln)
    if m and m.group(1) in ("COMM_PREM", "CORP_ENT", "CORRESP", "PUBLIC", "INT_TEST"):
        ln = ln.replace("available: [SPECRPT, ", "available: [", 1).replace("included: [", "included: [SPECRPT, ", 1)
    out.append(ln)
open(p, "w", encoding="utf-8").write("\n".join(out))
def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
sub("app/domain/fileops/special_router.py", '''    row = await special.enroll(db, body.company_id, body.products)''', '''    co = await db.get(Company, body.company_id)
    if co is None:
        raise AppError("NOT_FOUND", "Company not found.")
    if co.cos_code:  # SRP-07: the Class of Service says whether special reports are included, available on request, or not offered
        from app.sam import admin as sam_admin
        cv = await sam_admin.current_cos(db, co.cos_code)
        d = cv.definition_json if cv else {}
        if cv is not None and "SPECRPT" not in d.get("included", []) and "SPECRPT" not in d.get("available", []):
            raise AppError("VALIDATION_ERROR", f"The {co.cos_code} Class of Service does not offer special reports. Change the Class of Service first.")
    row = await special.enroll(db, body.company_id, body.products)''')
