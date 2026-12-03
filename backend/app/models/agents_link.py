"""Helpers that let accepted agent proposals create ordinary user-owned objects through the normal tables."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.deps import Ctx
from app.core.types import uuid7
from app.models.platform import Dashboard, DashboardWidget


async def make_dashboard(s: AsyncSession, ctx: Ctx, name: str, widgets: list[tuple[dict, dict]]) -> Dashboard:
    d = Dashboard(id=uuid7(), company_id=ctx.company_id, owner_user_id=ctx.user_id, name=name[:100], layout_json={"columns": 12}, created_by=ctx.user_id)
    s.add(d)
    await s.flush()
    for spec, pos in widgets:
        s.add(DashboardWidget(id=uuid7(), dashboard_id=d.id, widget_type="chart_spec", settings_json=spec, position_json=pos, created_by=ctx.user_id))
    await audit(s, ctx, "dashboard.created", "dashboard", d.id, after={"name": d.name, "widgets": len(widgets), "source": "agent"})
    return d
