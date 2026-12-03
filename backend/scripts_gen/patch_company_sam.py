"""One-off: SAM columns on Company. Safe to rerun."""
p = "app/models/identity.py"
s = open(p, encoding="utf-8").read()
if "holding_company_id" not in s:
    a = '    settings_json: Mapped[dict] = mapped_column(JSON, default=dict)\n'
    i = s.index("class Company(")
    j = s.index(a, i) + len(a)
    add = (
        '    holding_company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)  # SAM-41\n'
        '    cos_code: Mapped[str | None] = mapped_column(String(24), nullable=True)  # SAM-68\n'
        '    cos_version: Mapped[int | None] = mapped_column(Integer, nullable=True)\n'
        '    cif: Mapped[str | None] = mapped_column(String(24), nullable=True)\n'
        '    risk_rating: Mapped[str | None] = mapped_column(String(8), nullable=True)\n'
        '    status_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)\n'
    )
    open(p, "w", encoding="utf-8").write(s[:j] + add + s[j:])
q = "app/models/__init__.py"
t = open(q, encoding="utf-8").read()
if "models.sam" not in t:
    open(q, "a", encoding="utf-8").write("from app.models.sam import *  # noqa: F401,F403\n")
print("ok")
