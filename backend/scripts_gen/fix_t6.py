p = "tests/test_enh18_checks.py"
s = open(p, encoding="utf-8").read()
s = s.replace('    print("RUN", run)\n', '')
s = s.replace('json={"lines": lines, "value_date": "2026-11-04"})).json()', 'json={"lines": lines, "value_date": _next_business_day()})).json()', 1)
if "def _next_business_day" not in s:
    s = s.replace("\nasync def test_group_types_run_grid", '''\ndef _next_business_day() -> str:
    """A value date that is always in the future, so the test does not age."""
    from datetime import timedelta
    from app.core.clock import clock
    d = clock.today() + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d.isoformat()


async def test_group_types_run_grid''', 1)
open(p, "w", encoding="utf-8").write(s)
