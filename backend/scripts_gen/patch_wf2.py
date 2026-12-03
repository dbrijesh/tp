p = "app/api.py"
s = open(p, encoding="utf-8").read()
old = '    ("app.domain.fileops.router", ("router", "cc_router")),\n'
assert old in s
s = s.replace(old, old + '    ("app.domain.fileops.workflow_router", ("router",)),\n', 1)
open(p, "w", encoding="utf-8").write(s)
