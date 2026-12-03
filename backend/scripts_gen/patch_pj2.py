def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
r = "app/fileops/registry.py"
sub(r, 'JOB_SCHEMA = {"type": "object", "required": ["id", "name", "schedule"], "properties": {"id": {"pattern": r"^BJ-\d{2}$"}}}', 'JOB_SCHEMA = {"type": "object", "required": ["id", "name", "schedule"], "properties": {"id": {"pattern": r"^(BJ|PJ)-\d{2}$"}}}')
sub(r, '''    return {d["id"]: d for d in (_load(p, JOB_SCHEMA) for p in sorted((BASE / "jobs").glob("BJ-*.yaml")))}''', '''    return {d["id"]: d for d in (_load(p, JOB_SCHEMA) for p in sorted([*(BASE / "jobs").glob("BJ-*.yaml"), *(BASE / "jobs").glob("PJ-*.yaml")]))}''')
sv = "app/fileops/service.py"
sub(sv, '''        fn = JOB_HANDLERS.get(code)''', '''        from app.fileops import batch25
        fn = JOB_HANDLERS.get(code) or batch25.HANDLERS.get(code)''')
