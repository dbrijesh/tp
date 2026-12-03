def sub(p, old, new):
    s = open(p, encoding="utf-8").read()
    assert old in s, (p, old[:60])
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
W = "app/fileops/workflows.py"
sub(W, '''STEP_TYPES: dict[str, dict] = {''', '''def _register_feeds() -> None:
    """FOPS-36: every feed in the catalogue is an extract a workflow can use, so XAA and Diamond need no code once their formats are agreed."""
    from app.fileops import feeds
    for code, f in feeds.catalogue().items():
        async def _fn(s: AsyncSession, params: dict, dry: bool, _code: str = code) -> tuple[str, bytes, int]:
            return await feeds.build(s, _code)
        EXTRACTS[f"feed:{code}"] = {"label": f"Feed: {f['name']}", "help": f"{feeds.SOURCES[f['source']]}, written in the {f['layout']} layout. {f.get('note', '')}".strip(), "fn": _fn}


_register_feeds()

STEP_TYPES: dict[str, dict] = {''')
sub(W, '''    dict(code="EP-TIBCO-PEP", name="TIBCO mailbox: PEP+ files",''', '''    dict(code="EP-TIBCO-XAA", name="TIBCO mailbox: XAA", kind="tibco_mailbox", direction="out", remote_path="XAA.FEEDS.IN", secret_ref=None),
    dict(code="EP-TIBCO-DIAMOND", name="TIBCO mailbox: Diamond", kind="tibco_mailbox", direction="out", remote_path="DIAMOND.FEEDS.IN", secret_ref=None),
    dict(code="EP-TIBCO-PEP", name="TIBCO mailbox: PEP+ files",''')
sub(W, '''    dict(code="WF-003", name="Relay a file''', '''    dict(code="WF-004", name="XAA account feed through TIBCO", description="Sample for a partner whose format is not agreed yet: builds the XAA account list in the sample layout and puts it in the XAA mailbox.", status="paused",
         definition={"trigger": {"kind": "schedule", "schedule": {"kind": "daily", "times": ["20:00"], "business_days_only": True}}, "source": {"type": "extract", "extract": "feed:FEED-XAA-ACCOUNTS"},
                     "steps": [{"type": "send", "endpoint": "EP-TIBCO-XAA", "destination": "", "name": "{name}"}, {"type": "notify", "team": "FileOps", "on": "failure"}]}),
    dict(code="WF-005", name="Diamond payments feed through TIBCO", description="Sample for a partner whose format is not agreed yet: builds today's payments in a CSV and puts it in the Diamond mailbox.", status="paused",
         definition={"trigger": {"kind": "schedule", "schedule": {"kind": "daily", "times": ["21:00"], "business_days_only": True}}, "source": {"type": "extract", "extract": "feed:FEED-DIAMOND-PAYMENTS"},
                     "steps": [{"type": "send", "endpoint": "EP-TIBCO-DIAMOND", "destination": "", "name": "{name}"}, {"type": "notify", "team": "FileOps", "on": "failure"}]}),
    dict(code="WF-003", name="Relay a file''')
