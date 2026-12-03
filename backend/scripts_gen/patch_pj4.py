p = "app/domain/fileops/purge_router.py"
s = open(p, encoding="utf-8").read()
old = '''async def run_purge(code: str, body: RunIn, ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    if code not in purge.JOBS:
        raise AppError("NOT_FOUND", "Purge job not found.")
    if not body.dry_run and not ctx.has("bo.fileops.approve"):
        raise AppError("FORBIDDEN", "Removing data needs the approver right. Run it as a dry run to see what would go.", {"permission": "bo.fileops.approve"})'''
new = '''async def run_purge(code: str, body: RunIn, ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    if code not in purge.JOBS:
        raise AppError("NOT_FOUND", "Purge job not found.")
    need = "bo.fileops.operate" if body.dry_run else "bo.fileops.approve"  # a dry run only reports; removing data is the approver's call
    if not ctx.has(need):
        raise AppError("FORBIDDEN", "Removing data needs the approver right. Run it as a dry run to see what would go." if not body.dry_run else "You do not have permission to do this.", {"permission": need})'''
assert old in s
open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
