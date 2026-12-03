"""One-off: NOTE-35 group_type on TemplateGroup and the InitiationSet table. Safe to rerun."""
p = "app/models/payments.py"
s = open(p, encoding="utf-8").read()
if "group_type" not in s:
    a = '    description: Mapped[str | None] = mapped_column(String(300), nullable=True)\n'
    i = s.index("class TemplateGroup(")
    j = s.index(a, i) + len(a)
    s = s[:j] + '    group_type: Mapped[str] = mapped_column(String(16), default="general", server_default="general")  # NOTE-35\n' + s[j:]
    open(p, "w", encoding="utf-8").write(s)
q = "app/models/enh18.py"
t = open(q, encoding="utf-8").read()
if "InitiationSet" not in t:
    t += '''

class InitiationSet(Mixin, Base):
    """NOTE-36/37: payments created together from a template group run or a multi-template selection."""
    __tablename__ = "initiation_set"
    company_id: Mapped[str] = company_fk()
    name: Mapped[str] = mapped_column(String(100))
    source: Mapped[str] = mapped_column(String(12))  # group|selection
    group_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    payment_ids_json: Mapped[list] = mapped_column(JSON, default=list)
    totals_json: Mapped[dict] = mapped_column(JSON, default=dict)
'''
    open(q, "w", encoding="utf-8").write(t)
print("ok")
