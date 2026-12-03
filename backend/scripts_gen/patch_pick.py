def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:50])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
sub("backend/app/domain/fileops/purge_router.py", '@router.post("/sam/legal-holds")', '''@router.get("/sam/legal-holds/clients")
async def hold_clients(ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Just enough to choose a client for a hold, so file operations staff do not need the client directory right."""
    return {"items": [{"id": c.id, "name": c.name} for c in (await db.scalars(select(Company).where(Company.parent_company_id.is_(None)).order_by(Company.name))).all()]}


@router.post("/sam/legal-holds")''')
sub("frontend/src/features/backoffice/PurgeJobs.tsx", 'useGet<any>(tab === "holds" ? "/sam/companies" : null, { limit: 200 })', 'useGet<any>(tab === "holds" ? "/sam/legal-holds/clients" : null)')
