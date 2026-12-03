p = "app/fileops/directory.py"
s = open(p, encoding="utf-8").read()
old = '''                await alerts.emit(s, "directory.bank_removed", cid, title'''
new = '''                await alerts.emit(s, "directory.bank_removed", cid, user_ids=await alerts._admins(s, cid), title'''
assert old in s
open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
