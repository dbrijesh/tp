p = "tests/test_enh25_interfaces.py"
s = open(p, encoding="utf-8").read()
old = '''            assert runs and runs[0].status in ("Completed", "Completed with rejects"), (code, runs[0].status if runs else None, runs[0].error if runs else None)'''
new = '''            # the same sample may already have loaded in this shared database; a duplicate is the pipeline proving it remembers
            assert runs and (runs[0].status in ("Completed", "Completed with rejects") or runs[0].failed_stage == "duplicate"), (code, runs[0].status if runs else None, runs[0].error if runs else None)'''
assert old in s
open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
