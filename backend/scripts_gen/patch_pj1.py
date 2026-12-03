p = "app/fileops/purge.py"
s = open(p, encoding="utf-8").read()
a = s.index("async def _delete_ids")
b = s.index("def _unlink")
s = s[:a] + '''async def _delete_ids(s: AsyncSession, t: Table, ids: list) -> None:
    """Delete rows and everything that points at them, children first."""
    pk = list(t.primary_key.columns)[0]
    for child, colname in _children(t):
        cpk = list(child.primary_key.columns)
        if len(cpk) == 1 and _children(child):
            cids = [r for (r,) in (await s.execute(select(cpk[0]).where(child.c[colname].in_(ids)))).all()]
            if cids:
                await _delete_ids(s, child, cids)
        else:
            await s.execute(delete(child).where(child.c[colname].in_(ids)))
    await s.execute(delete(t).where(pk.in_(ids)))


''' + s[b:]
open(p, "w", encoding="utf-8").write(s)
