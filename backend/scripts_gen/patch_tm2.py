def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
tm = "app/fileops/testmode.py"
sub(tm, "def results_report(iface: dict, run_name: str, counts: dict, rejects: list[dict], reason: str, status: str) -> dict:", "def results_report(iface: dict, run_name: str, counts: dict, rejects: list[dict], reason: str, status: str, error: str | None = None) -> dict:")
sub(tm, '''"Test failed. The file could not be read. Nothing was loaded.")}''', '''f"Test failed: {error or 'the file could not be read'} Nothing was loaded.")}''')
sub("app/fileops/pipeline.py", "rep = testmode.results_report(iface, name, st.counts, st.rejects, test_reason, run.status)", "rep = testmode.results_report(iface, name, st.counts, st.rejects, test_reason, run.status, run.error)")
t = "tests/test_enh25_testmode.py"
sub(t, '''    good = (SEED / "FI-067_good.dat").read_bytes()''', '''    good = (SEED.parent / "FI-129" / "ACHSTD_20261105_good.txt").read_bytes()''')
sub(t, '''files={"file": ("PPEXC02.dat", good)})
    assert r.status_code''', '''files={"file": ("PPEXC02.dat", good)})
    assert r.status_code''') if False else None
s = open(t, encoding="utf-8").read()
s = s.replace('"/fileops/interfaces/FI-067/test-file", headers=h, files={"file": ("PPEXC02.dat", good)})', '"/fileops/interfaces/FI-129/test-file", headers=h, files={"file": ("ACHSTD.dat", good)})')
s = s.replace('rep["reason"] == "marked as a test by the sender"\n    assert rep["read"]', 'rep["reason"] == "marked as a test by the sender"\n    assert rep["read"]')
s = s.replace('["accepted"] >= 1 and rep["message"]', '["accepted"] == 3 and rep["message"]').replace('startswith("HFI-067")', 'startswith("HFI-129")').replace('["file"] == "PPEXC02.dat"', '["file"] == "ACHSTD.dat"').replace('FileInstance.name == "PPEXC02.dat"', 'FileInstance.name == "ACHSTD.dat"')
s = s.replace('    print("REP", rep)\n', '')
s = s.replace('brep["reason"] == "marked as a test by the sender" and (brep["status"] == "Failed" or brep["rejected"] > 0)', 'brep["reason"] == "file name starts with TEST_" or brep["reason"] == "marked as a test by the sender") and (brep["status"] == "Failed" or brep["rejected"] > 0) and ("not enrolled" in str(brep["rejects"])')
open(t, "w", encoding="utf-8").write(s)
