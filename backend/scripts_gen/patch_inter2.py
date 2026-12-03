p = "app/domain/payments/search.py"
s = open(p, encoding="utf-8").read()
old = '    d["format_error"] = (p.format_error_json or {}).get("errors", [])[:1]\n'
assert old in s
s = s.replace(old, old + '    d["intermediary"] = (p.behaviour_json or {}).get("intermediary")\n', 1)
open(p, "w", encoding="utf-8").write(s)
