"""Default dashboards per role (DASH-06). Positions are on a 12-column grid: x, y, w, h."""
from __future__ import annotations


def w(t: str, x: int, y: int, ww: int, h: int, **settings) -> dict:  # noqa: ANN003
    return {"widget_type": t, "settings": settings, "position": {"x": x, "y": y, "w": ww, "h": h}}


TEMPLATES: dict[str, list[dict]] = {
    "Treasury Manager": [
        w("cash_position", 0, 0, 4, 4), w("cutoff_clock", 4, 0, 4, 4), w("pending_approvals", 8, 0, 4, 4),
        w("balances_by_group", 0, 4, 6, 5, group_by="legal_entity"), w("balance_history", 6, 4, 6, 5, days=90),
        w("pospay_exceptions", 0, 9, 4, 4), w("payments_in_flight", 4, 9, 4, 4), w("fraud_alerts", 8, 9, 4, 4),
        w("cash_forecast", 0, 13, 6, 5), w("intraday_trend", 6, 13, 6, 5), w("fx_watchlist", 0, 18, 4, 4), w("top_counterparties", 4, 18, 4, 4), w("recent_alerts", 8, 18, 4, 4),
    ],
    "Payment Initiator": [
        w("quick_actions", 0, 0, 6, 3), w("payments_in_flight", 6, 0, 6, 4), w("account_list", 0, 3, 6, 6, top_n=8), w("upcoming_payments", 6, 4, 6, 5),
        w("cutoff_clock", 0, 9, 4, 4), w("recent_alerts", 4, 9, 4, 4), w("messages", 8, 9, 4, 4), w("academy_next", 0, 13, 4, 3),
    ],
    "Payment Approver": [
        w("pending_approvals", 0, 0, 6, 6), w("payments_in_flight", 6, 0, 6, 4), w("cutoff_clock", 6, 4, 6, 3), w("fraud_alerts", 0, 6, 6, 4), w("recent_alerts", 6, 7, 6, 4),
        w("cash_position", 0, 10, 4, 4),
    ],
    "Viewer / Information Reporting only": [
        w("cash_position", 0, 0, 4, 4), w("account_list", 4, 0, 8, 6, top_n=10), w("balance_history", 0, 4, 4, 5, days=30), w("intraday_trend", 4, 6, 8, 5),
        w("bulletins", 0, 9, 4, 4), w("recent_alerts", 4, 11, 4, 4), w("academy_next", 8, 11, 4, 4),
    ],
    "Company Administrator": [
        w("pending_approvals", 0, 0, 6, 5), w("recent_alerts", 6, 0, 6, 5), w("fraud_alerts", 0, 5, 6, 4), w("messages", 6, 5, 6, 4), w("bulletins", 0, 9, 6, 4), w("academy_next", 6, 9, 6, 4),
    ],
    "Positive Pay Decisioner": [w("pospay_exceptions", 0, 0, 8, 6), w("cutoff_clock", 8, 0, 4, 4), w("cda_presentment", 0, 6, 8, 5), w("recent_alerts", 8, 4, 4, 5)],
    "Receivables Clerk": [w("cash_position", 0, 0, 4, 4), w("top_counterparties", 4, 0, 4, 4), w("recent_alerts", 8, 0, 4, 4), w("account_list", 0, 4, 8, 6, top_n=10), w("messages", 8, 4, 4, 4)],
    "Card Administrator": [w("cards_spend", 0, 0, 8, 6), w("recent_alerts", 8, 0, 4, 6), w("quick_actions", 0, 6, 8, 3)],
    "Auditor": [w("recent_alerts", 0, 0, 6, 5), w("cash_position", 6, 0, 6, 4), w("bulletins", 0, 5, 6, 4)],
    "Payment Releaser": [w("pending_approvals", 0, 0, 6, 5), w("payments_in_flight", 6, 0, 6, 5), w("cutoff_clock", 0, 5, 6, 4)],
    "CFO / Senior Approver": [w("pending_approvals", 0, 0, 6, 5), w("cash_position", 6, 0, 6, 4), w("balances_by_group", 0, 5, 6, 5, group_by="legal_entity"), w("cash_forecast", 6, 4, 6, 5),
                              w("fx_watchlist", 0, 10, 6, 4), w("fraud_alerts", 6, 9, 6, 4)],
}
FALLBACK = "Viewer / Information Reporting only"


def template_for(roles: list[str]) -> tuple[str, list[dict]]:
    for r in ("Treasury Manager", "CFO / Senior Approver", "Payment Approver", "Payment Initiator", "Company Administrator", "Positive Pay Decisioner", "Receivables Clerk",
              "Card Administrator", "Payment Releaser", "Auditor"):
        if r in roles:
            return r, TEMPLATES[r]
    return FALLBACK, TEMPLATES[FALLBACK]
