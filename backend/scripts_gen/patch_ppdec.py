def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
H = "app/fileops/handlers.py"
sub(H, '"arps_defaults": _load_noop,', '"arps_defaults": _load_host_decisions,')
sub(H, "async def _load_auth_rules(st) -> None:  # noqa: ANN001", '''async def _load_host_decisions(st) -> None:  # noqa: ANN001
    """PPDEC02: decisions and defaults the host recorded. Each one is added to the trail of the exception it belongs to; items we do not know are counted and skipped."""
    from app.fileops.pospay25 import add_trail
    n = 0
    for r in st.records:
        ref = (r.get("key") or "").strip()
        e = (await st.s.scalars(select(PPException).where((PPException.check_number == ref) | (PPException.ach_entry_ref == ref)).order_by(PPException.created_at.desc()).limit(1))).first()
        if e is None:
            continue
        code = (r.get("status") or "").strip().upper()
        add_trail(e, "Host recorded decision", f"The host recorded {'a default' if code == 'DF' else 'the decision'} ({code or 'no code'})", st.iface.get("host_file_name"))
        n += 1
    st.tables = {"pp_exception": n}
    st.counts["loaded"] = n


async def _load_auth_rules(st) -> None:  # noqa: ANN001''')
