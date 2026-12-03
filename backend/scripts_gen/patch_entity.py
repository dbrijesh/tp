"""One-off: an 'entity' dimension on payments and transactions, shown by name. Safe to rerun."""
import re

p = "app/semantic/core.yaml"
s = open(p, encoding="utf-8").read()
for mid in ("payments", "transactions"):
    i = s.index(f"  - id: {mid}\n")
    j = s.index("    measures:", i)
    block = s[i:j]
    if "entity:" not in block and "account.nickname" in block:
        block2 = block.rstrip("\n") + "\n      entity: {column: account.legal_entity_id, label: Legal entity}\n"
        s = s[:i] + block2 + s[j:]
open(p, "w", encoding="utf-8").write(s)

p = "app/semantic/engine.py"
s = open(p, encoding="utf-8").read()
if "_entity_names" not in s:
    a = "    truncated = len(rows) > limit\n    rows = rows[:limit]\n    totals = _totals(m, measures, raw, need, nd)\n"
    assert a in s
    s = s.replace(a, "    truncated = len(rows) > limit\n    rows = rows[:limit]\n    await _entity_names(db, dimensions, rows)\n    totals = _totals(m, measures, raw, need, nd)\n", 1)
    s += '''

async def _entity_names(db: AsyncSession, dimensions: list[str], rows: list[dict]) -> None:
    """The entity dimension holds an id; people read names. Only entities already in the (scoped) result are looked up."""
    if "entity" not in dimensions or not rows:
        return
    from sqlalchemy import select as _select

    from app.models.identity import LegalEntity
    ids = {r["entity"] for r in rows if r.get("entity")}
    if not ids:
        return
    names = dict((await db.execute(_select(LegalEntity.id, LegalEntity.name).where(LegalEntity.id.in_(ids)))).all())
    for r in rows:
        if r.get("entity"):
            r["entity"] = names.get(r["entity"], r["entity"])
'''
    open(p, "w", encoding="utf-8").write(s)
print("ok")
