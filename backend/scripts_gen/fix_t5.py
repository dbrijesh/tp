p = "tests/test_enh25_purge.py"
s = open(p, encoding="utf-8").read()
s = s.replace('    purge.DEFAULT_DAYS["PJ-16"] = 400\n    try:', '    orig = purge.retention_days\n    purge.retention_days = lambda code: 400 if code == "PJ-16" else orig(code)\n    try:')
s = s.replace('    finally:\n        purge.DEFAULT_DAYS["PJ-16"] = 90', '    finally:\n        purge.retention_days = orig')
open(p, "w", encoding="utf-8").write(s)
