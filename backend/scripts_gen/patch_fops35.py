def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:50])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
R = "app/domain/fileops/router.py"
sub(R, '''        if q and q.lower() not in (code + i["name"]).lower():
            continue''', '''        if q and q.lower() not in (code + i["name"] + (i.get("host_file_name") or "")).lower():  # FOPS-35: the host file name is searchable
            continue''')
sub(R, '''"sla": i.get("sla", {}), "loads_into": i.get("loads_into", [])})''', '''"sla": i.get("sla", {}), "loads_into": i.get("loads_into", []), "host_file_name": i.get("host_file_name")})''')
sub(R, '''async def list_runs(interface: str | None = None, status: str | None = None, limit: int = Query(100, le=500), ctx''', '''async def list_runs(interface: str | None = None, status: str | None = None, file: str | None = None, limit: int = Query(100, le=500), ctx''')
sub(R, '''    q = select(JobRun).order_by(JobRun.started_at.desc()).limit(limit)
    if interface:
        q = q.where(JobRun.job_code == interface)
    if status:
        q = q.where(JobRun.status == status)
    return {"items": [to_dict(r) for r in (await db.scalars(q)).all()]}''', '''    q = select(JobRun).order_by(JobRun.started_at.desc()).limit(limit)
    if interface:
        q = q.where(JobRun.job_code == interface)
    if status:
        q = q.where(JobRun.status == status)
    if file:  # FOPS-35: find a run by the host file name (the name the host gave it) or by the name of the file that arrived
        term = file.strip().lower()
        by_host = [c for c, i in registry.interfaces().items() if term in (i.get("host_file_name") or "").lower()]
        by_file = select(FileInstance.id).where(func.lower(FileInstance.name).like(f"%{term}%"))
        q = q.where(or_(JobRun.job_code.in_(by_host), JobRun.file_instance_id.in_(by_file)))
    rows = (await db.scalars(q)).all()
    names = {f.id: f.name for f in (await db.scalars(select(FileInstance).where(FileInstance.id.in_([r.file_instance_id for r in rows if r.file_instance_id])))).all()} if rows else {}
    return {"items": [{**to_dict(r), "file_name": names.get(r.file_instance_id), "host_file_name": (registry.interfaces().get(r.job_code) or {}).get("host_file_name")} for r in rows]}''')
