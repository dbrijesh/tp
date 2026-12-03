p = "tests/test_enh25_special_reports.py"
s = open(p, encoding="utf-8").read()
s = s.replace('r"REPORT DATE:\s*(\d+)"', 'r"REPORT DATE:\s*([\d/]+)"', 1)
open(p, "w", encoding="utf-8").write(s)
