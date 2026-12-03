p = "app/api.py"
s = open(p, encoding="utf-8").read()
old = '    ("app.domain.fileops.special_router", ("router",)),\n'
assert old in s
open(p, "w", encoding="utf-8").write(s.replace(old, old + '    ("app.domain.fileops.purge_router", ("router",)),\n', 1))
