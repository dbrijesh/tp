def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))

pl = "app/fileops/pipeline.py"
sub(pl, "from app.fileops import channels, codec, registry\n", "from app.fileops import channels, codec, registry, testmode\n")
sub(pl, "                       source_path: str | None = None) -> JobRun:", "                       source_path: str | None = None, test: bool = False) -> JobRun:")
sub(pl, '''    if restart_from is not None:
        run = restart_from''', '''    test_reason = "marked as a test by the sender" if test else testmode.detect(iface, name, data)
    sandbox = sandbox or bool(test_reason)  # FOPS-32: a test file never loads anything
    if restart_from is not None:
        run = restart_from''')
sub(pl, '''    run.counts_json = st.counts
    run.ended_at = utcnow()
    if not sandbox:
        for rj in st.rejects:''', '''    run.counts_json = st.counts
    run.ended_at = utcnow()
    if test_reason:  # FOPS-33: the results report goes back to the sender
        rep = testmode.results_report(iface, name, st.counts, st.rejects, test_reason, run.status)
        rep["response_file"] = testmode.write_response(rep, run.id).name
        run.params_json = {**(run.params_json or {}), "test": True, "test_reason": test_reason, "test_results": rep}
    if not sandbox:
        for rj in st.rejects:''')

rt = "app/domain/fileops/router.py"
sub(rt, '''@router.post("/interfaces/{code}/pause")''', '''@router.post("/interfaces/{code}/test-file")
async def test_file(code: str, file: UploadFile = File(...), ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    """FOPS-32: check a file without loading it. Runs every stage except load and post-processing and returns the results report."""
    iface = registry.interfaces().get(code)
    if iface is None:
        raise AppError("NOT_FOUND")
    if iface["direction"] == "out":
        raise AppError("VALIDATION_ERROR", f"{code} sends files out. Choose an interface that receives them.")
    data = await file.read()
    if len(data) > 20_000_000:
        raise AppError("VALIDATION_ERROR", "The file is larger than 20 MB. Split it and try again.")
    run = await pipeline.process_file(db, code, file.filename or "upload.txt", data, trigger="manual", test=True, requested_by=ctx.user_id, channel="local")
    await audit(db, ctx, "fileops.interface.test_file", "interface", code, after={"run": run.id, "status": run.status})
    return {"run": to_dict(run), "report": (run.params_json or {}).get("test_results")}


@router.get("/runs/{rid}/test-results")
async def test_results(rid: str, ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    run = await db.get(JobRun, rid)
    rep = (run.params_json or {}).get("test_results") if run else None
    if rep is None:
        raise AppError("NOT_FOUND", "This run is not a test run.")
    return rep


@router.post("/interfaces/{code}/test-pack")
async def test_pack(code: str, ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    """FOPS-34: a test file for the partner's integration testing, built from current data and marked as a test. Goes to the test-packs folder, never to the partner's channel."""
    iface = registry.interfaces().get(code)
    if iface is None or iface["direction"] != "out":
        raise AppError("VALIDATION_ERROR", "Test packs are for interfaces that send files out.")
    run = await service.run_outbound(db, code, user_id=ctx.user_id, test=True)
    await audit(db, ctx, "fileops.interface.test_pack", "interface", code, after={"run": run.id, "status": run.status})
    return to_dict(run)


@router.post("/interfaces/{code}/pause")''')

sv = "app/fileops/service.py"
sub(sv, "async def run_outbound(s: AsyncSession, code: str, user_id: str | None = None, params: dict | None = None, trigger: str = \"manual\") -> JobRun:",
    "async def run_outbound(s: AsyncSession, code: str, user_id: str | None = None, params: dict | None = None, trigger: str = \"manual\", test: bool = False) -> JobRun:")
sub(sv, 'requested_by=user_id, status="Processing", params_json=params or {})\n    s.add(run)\n    try:\n        handler',
    'requested_by=user_id, status="Processing", params_json=params or {}, sandbox=test)\n    s.add(run)\n    try:\n        handler')
sub(sv, '''        ch = channels.channel(iface.get("channel", "local"))
        dest = ch.deliver(iface["partner"], name, data, destination=iface["id"].lower())''', '''        if test:  # FOPS-34: a marked test file for the partner, kept apart from real deliveries
            name = "TEST_" + name
            d = channels.root() / "test_packs" / code.lower()
            d.mkdir(parents=True, exist_ok=True)
            dest = d / name
            dest.write_bytes(data)
            run.params_json = {**(run.params_json or {}), "test": True, "file": name}
            run.counts_json = {"read": n, "valid": n, "rejected": 0, "loaded": 0}
            run.status = "Completed"
            run.ended_at = utcnow()
            await s.flush()
            return run
        ch = channels.channel(iface.get("channel", "local"))
        dest = ch.deliver(iface["partner"], name, data, destination=iface["id"].lower())''')
