p = "app/fileops/sim.py"
s = open(p, encoding="utf-8").read()
old = '    p = channels.partner_dir(iface["partner"], "inbound") / (name or fname)\n'
new = '''    prefix = iface.get("file_pattern", "").split("{")[0].split("*")[0]
    if not name and prefix and not fname.startswith(prefix) and "_" in fname:  # name the file the way the host does (FOPS-35)
        fname = prefix + fname.split("_", 1)[1]
    p = channels.partner_dir(iface["partner"], "inbound") / (name or fname)
'''
assert old in s
open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
