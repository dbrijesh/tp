p = "app/fileops/handlers.py"
s = open(p, encoding="utf-8").read()
old = '''                        reason_codes=["NOT_ISSUED"], status="open", exception_date=today)'''
new = '''                        reason_codes=["NOT_ISSUED"], status="open", exception_date=today, decision_cutoff_at=decision_cutoff(await s.get(Company, a.company_id)))'''
assert old in s
s = s.replace(old, new, 1)
s = s.replace("async def _load_arps_exceptions(st) -> None:  # noqa: ANN001\n", "async def _load_arps_exceptions(st) -> None:  # noqa: ANN001\n    from app.domain.pospay.service import decision_cutoff\n    from app.models.identity import Company\n", 1)
open(p, "w", encoding="utf-8").write(s)
