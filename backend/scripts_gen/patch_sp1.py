p = "app/fileops/special.py"
s = open(p, encoding="utf-8").read()
s = s.replace("from app.core.logging import get_logger if False else None  # noqa: F401\n", "")
a = s.index("async def enrolled_products")
b = s.index("async def enroll(")
s = s[:a] + '''async def enrolled_products(s: AsyncSession, company_id: str) -> set[str]:
    """The report products a company may see. '*' on the special reports enrolment means every product; named products need the product they depend on (for example ACHO) to be enrolled too."""
    rows = (await s.scalars(select(ProductEnrollment).where(ProductEnrollment.company_id == company_id, ProductEnrollment.status == "active"))).all()
    mine = next((r for r in rows if r.product_code == ENROLL_PRODUCT), None)
    if mine is None:
        return set()
    feats = set(mine.features_json or [])
    if "*" in feats:
        return set(products())
    have = {r.product_code for r in rows}
    return {c for c in feats & set(products()) if not products()[c].get("required_product") or products()[c]["required_product"] in have}


''' + s[b:]
open(p, "w", encoding="utf-8").write(s)
