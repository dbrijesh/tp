def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
sub("app/api.py", '    ("app.domain.fileops.workflow_router", ("router",)),\n', '    ("app.domain.fileops.workflow_router", ("router",)),\n    ("app.domain.fileops.special_router", ("router",)),\n')
