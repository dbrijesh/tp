def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
sub("app/domain/pospay/router.py", "kind: str | None = None, account_id: str | None = None, date_from: str | None = None, date_to: str | None = None, due_today: bool = False,\n                          limit", "kind: str | None = None, review: bool | None = None, account_id: str | None = None, date_from: str | None = None, date_to: str | None = None, due_today: bool = False,\n                          limit")
s = open("app/domain/pospay/service.py", encoding="utf-8").read()
if "\nimport re\n" not in s:
    s = s.replace("from __future__ import annotations\n", "from __future__ import annotations\n\nimport re\n", 1)
    open("app/domain/pospay/service.py", "w", encoding="utf-8").write(s)
