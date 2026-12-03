p = "tests/test_enh18_wire_intermediary.py"
s = open(p, encoding="utf-8").read()
s = s.replace("from app.models.payments import Payment\n", "from sqlalchemy import select\n\nfrom app.models.identity import LegalEntity\nfrom app.models.payments import Payment\n", 1)
s = s.replace("        msg = await messages.build(s, p, None, None)\n", "        le = await s.scalar(select(LegalEntity).where(LegalEntity.company_id == p.company_id).limit(1))\n        msg = await messages.build(s, p, None, le)\n", 1)
open(p, "w", encoding="utf-8").write(s)
