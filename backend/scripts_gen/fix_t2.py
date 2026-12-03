p = "tests/test_enh25_special_reports.py"
L = open(p, encoding="utf-8").read().split("\n")
out = []
for ln in L:
    if "AFTER TRIPLE\".replace" in ln:
        continue
    if 'pages[0].lines[6].startswith("AFTER TRIPLE")' in ln:
        ln = '    assert pages[0].lines[6] == "AFTOVERRIPLE"                                                                                 # \'+\' prints over the same line, column for column'
    out.append(ln)
open(p, "w", encoding="utf-8").write("\n".join(out))
