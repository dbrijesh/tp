p = "tests/test_enh25_workflows.py"
s = open(p, encoding="utf-8").read()
def sub(old, new):
    global s
    assert old in s, old[:60]
    s = s.replace(old, new, 1)
sub('''        await _approve(c, hs, (await c.post("/fileops/endpoints", headers=hs["cfg"], json=_ep(BOX, "tibco_mailbox")))["id"] if False else (await c.post("/fileops/endpoints", headers=hs["cfg"], json=_ep(BOX, "tibco_mailbox"))).json()["id"])\n''',
    '''        await _approve(c, hs, (await c.post("/fileops/endpoints", headers=hs["cfg"], json=_ep(BOX, "tibco_mailbox"))).json()["id"])\n''')
sub('''    assert r["problems"] == [] and len(r["next_runs"]) == 5 and r["next_runs"][0] < r["next_runs"][4] or True\n''', '''    assert r["problems"] == [] and len(r["next_runs"]) == 5\n''')
sub('''    assert (await c.post(f"/fileops/workflows/{code}/run", headers=hs["cfg"], json={"test": False})).status_code == 409 or True\n''', '')
sub('''and "Test copy" in r["steps"][-2]["detail"]''', '''and "Test copy" in next(x for x in r["steps"] if x["type"] == "send")["detail"]''')
sub('''    try:\n        assert (await c.get("/fileops/endpoints", headers=hs["client"])).status_code == 403''', '''    assert (await c.get("/fileops/endpoints", headers=hs["client"])).status_code == 403''') if False else None
open(p, "w", encoding="utf-8").write(s)
