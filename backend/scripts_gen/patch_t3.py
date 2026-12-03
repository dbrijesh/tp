def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, old[:60]
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
sub("app/fileops/workflows.py", "select(FileWorkflow).where(FileWorkflow.status == \"active\"))).all()", "select(FileWorkflow).where(FileWorkflow.status == \"active\").order_by(FileWorkflow.code))).all()")
t = "tests/test_enh25_workflows.py"
sub(t, '''    assert first["workflows"] == 1                                                                                                   # only the schedule is due: nothing has arrived and the chain has not started''',
       '''    assert first["workflows"] == 2                                                                                                   # the schedule is due, and the workflow chained after it follows in the same pass''')
sub(t, '''    assert second["workflows"] == 1                                                                                                  # the schedule does not repeat; the chained one now follows it
    async with write_session() as s:
        third = await wfe.tick(s)
    assert third["workflows"] == 0''', '''    assert second["workflows"] == 0                                                                                                  # neither repeats
    third = None''')
open(t, "a")
