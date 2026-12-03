p = "tests/test_enh25_testmode.py"
L = open(p, encoding="utf-8").read().split("\n")
L[49] = '    assert brep["reason"] == "file name starts with TEST_" and brep["rejected"] > 0 and "not enrolled" in str(brep["rejects"]) and brep["message"].startswith(("Test failed", "Test finished"))'
open(p, "w", encoding="utf-8").write("\n".join(L))
