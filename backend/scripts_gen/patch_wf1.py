def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:70])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))


sv = "app/fileops/service.py"
sub(sv, "async def _extract_ach_rules(s: AsyncSession, iface: dict) -> tuple[str, bytes, int, Decimal]:", "async def _extract_ach_rules(s: AsyncSession, iface: dict, dry: bool = False) -> tuple[str, bytes, int, Decimal]:")
sub(sv, '        r.sync_status = "Sent"\n', '        if not dry:  # a test run builds the file but does not mark the rules as sent\n            r.sync_status = "Sent"\n')
sub(sv, "    await sla_monitor(s)\n    return ran\n", "    from app.fileops import workflows\n\n    ran.update(await workflows.tick(s))\n    await sla_monitor(s)\n    return ran\n")
sub("app/sam/config.py", '    if area in HIGH_RISK_AREAS:\n        return "high"\n', '    if area in HIGH_RISK_AREAS:\n        return "high"\n    if area == "workflow":\n        return "medium"  # a workflow can send files to partners\n')
sub("app/core/bootstrap.py", '        out["fileops"] = await registry.seed(s)\n', '        out["fileops"] = await registry.seed(s)\n        from app.fileops import workflows\n\n        out["workflows"] = await workflows.seed(s)\n')
