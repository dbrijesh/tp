p = "app/domain/fileops/router.py"
s = open(p, encoding="utf-8").read()
old = '''"rejects": (r.counts_json or {}).get("rejected", 0),
             "seconds"'''
new = '''"rejects": (r.counts_json or {}).get("rejected", 0), "by_account_type": (r.counts_json or {}).get("by_account_type"),
             "seconds"'''
assert old in s
s = s.replace(old, new, 1)
old2 = '''"upstream": upstream, "downstream": downstream, "paused": row.paused,'''
new2 = '''"upstream": upstream, "downstream": downstream, "paused": row.paused, "host_file_name": i.get("host_file_name"), "account_types": i.get("account_types"),'''
assert old2 in s
s = s.replace(old2, new2, 1)
open(p, "w", encoding="utf-8").write(s)
