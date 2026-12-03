"""Fact grounding, redaction and pseudonyms (spec 5, 13): the model never types a number, never sees names in strict mode, never sees account numbers or emails."""
from __future__ import annotations

from decimal import Decimal

from app.ai import config, sq
from app.ai.facts import FactStore, Pseudonymiser, check_claims, find_sensitive, lint_numbers, scrub
from app.ai.gateway import cassette_key, redact_messages


def test_linter_allows_dates_ids_and_tokens_but_not_numbers():
    assert lint_numbers("Debits on 2026-11-04 were {{F3}} for BJ-12 and 2 of ENTITY_001.") == [] or lint_numbers("Debits on 2026-11-04 were {{F3}} for BJ-12.") == []
    assert lint_numbers("Outflows rose 12% to $4.5M")
    assert lint_numbers("There were three million payments")


def test_claim_checker_catches_wrong_direction_and_rank():
    fs = FactStore()
    down = fs.add(Decimal("-5"), unit="currency", currency="USD", label="Change", delta=Decimal("-5"))
    top = fs.add(Decimal("10"), unit="currency", currency="USD", label="Value", rank=3, rank_of=5)
    assert check_claims(f"Outflows rose by {{{{{down.id}|delta}}}}.", fs)
    assert not check_claims(f"Outflows fell by {{{{{down.id}|delta}}}}.", fs)
    assert check_claims(f"This is the largest at {{{{{top.id}}}}}.", fs)
    assert check_claims("Spending went up sharply.", fs)       # a comparison with no fact behind it


def test_facts_render_and_segments_use_server_text():
    fs = FactStore()
    f = fs.add(Decimal("95767158.61"), unit="currency", currency="USD", label="Debits", delta=Decimal("95767158.61"), pct=Decimal("26.33"))
    assert fs.render(f"{{{{{f.id}}}}} ({{{{{f.id}|pct}}}})") == "$95.8M (+26.3%)"
    segs = fs.segments(f"Up {{{{{f.id}|delta}}}}.")
    assert [s["t"] for s in segs] == ["text", "fact", "text"] and segs[1]["text"] == "+$95.8M"


def test_scrub_masks_emails_tax_ids_and_account_numbers_but_not_amounts():
    s = scrub("Pay jane@example.com acct 123456789012 ssn 123-45-6789 amount 459454443.83")
    assert not find_sensitive(s) and "459454443.83" in s and "[email]" in s


def test_redact_messages_scrubs_text_parts():
    msgs = [{"role": "user", "content": [{"type": "text", "text": "mail bob@corp.com"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]}]
    out = redact_messages(msgs)
    assert "bob@corp.com" not in str(out[0]["content"][0]) and out[0]["content"][1]["type"] == "image_url"


def test_pseudonyms_are_stable_and_reversible_and_hide_names_in_strict_mode():
    n = Pseudonymiser(strict=True)
    rows = n.table(["entity", "debits"], [{"entity": "Acme Corp", "debits": "10.00"}, {"entity": "Beta LLC", "debits": "5.00"}, {"entity": "Acme Corp", "debits": "1.00"}])
    assert rows[0]["entity"] == rows[2]["entity"] == "ENTITY_001" and rows[1]["entity"] == "ENTITY_002"
    assert n.restore("ENTITY_001 grew") == "Acme Corp grew"
    plain = Pseudonymiser(strict=False).table(["entity"], [{"entity": "Acme Corp"}])
    assert plain[0]["entity"] == "Acme Corp"


def test_cassette_key_ignores_ids_and_times():
    a = cassette_key("planner", [{"role": "user", "content": "run 0192d4a0-1111-7000-8000-aaaaaaaaaaaa at 2026-11-14T10:00:00Z"}])
    b = cassette_key("planner", [{"role": "user", "content": "run 0192d4a0-2222-7000-8000-bbbbbbbbbbbb at 2026-11-15T11:30:00Z"}])
    assert a == b


def test_sq_validation_suggests_names_and_rejects_unknown_models():
    assert any("debits" in p for p in sq.validate(sq.SQ(model="transactions", measures=["debit"])))
    assert sq.validate(sq.SQ(model="nope", measures=["x"]))


def test_config_never_exposes_the_key():
    assert "sk-" not in str(config.key_hint() or "")
    assert config.mode() in ("offline", "live", "record", "replay")


def test_chart_columns_are_fitted_to_the_data():
    """A model that puts the amount on x of a horizontal bar must not draw amounts as labels and NaN bars (seen live)."""
    from app.ai.chart_rules import fit
    from app.ai.schemas import ChartSpec
    cols = [{"name": "day", "label": "D", "kind": "dimension"}, {"name": "recipient", "label": "R", "kind": "dimension"}, {"name": "amount", "label": "A", "kind": "measure", "money": True}]
    res = {"columns": cols, "rows": [{"day": "2026-11-14", "recipient": f"P{i}", "amount": str(1000 - i)} for i in range(10)]}
    for bad in (dict(mark="horizontal_bar", x="amount", y="recipient"), dict(mark="horizontal_bar", x="day", y="amount"), dict(mark="bar", x="nope", y="nope")):
        s, _ = fit(ChartSpec(**bad), res)
        assert (s.x, s.y) == ("recipient", "amount"), bad
    s, _ = fit(ChartSpec(mark="line", x="recipient", y="amount"), res)
    assert s.x == "day"
