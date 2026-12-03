def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:50])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
M = "app/models/ops.py"
sub(M, '''    pending_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    __table_args__ = (Index("ix_ppexc_company_status"''', '''    pending_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    trail_json: Mapped[list] = mapped_column(JSON, default=list)  # FI-136: every step from the host file to the final disposition, in order
    final_status: Mapped[str | None] = mapped_column(String(12), nullable=True)  # paid|returned|defaulted|cleared once the bank confirms (FI-136)
    final_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    __table_args__ = (Index("ix_ppexc_company_status"''')
sub(M, '''    expiry_alerted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
''', '''    expiry_alerted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    source: Mapped[str] = mapped_column(String(10), default="portal", server_default="portal")  # portal|PEP+ (FI-127: rules made or changed directly in PEP+)
    rule_ref: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)  # the reference both sides use to match a rule
''')
