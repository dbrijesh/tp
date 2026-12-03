"""Enterprise hierarchy (SPEC_BANK_ADMIN 3.4, SAM-176..187): parent, subsidiary and location nodes with settings that inherit down the tree."""
from __future__ import annotations

from sqlalchemy import Float, Index

from app.models.base import *  # noqa: F403


class HierarchyNode(Mixin, Base):
    """SAM-176. A parent (holding or sub-holding), a subsidiary (a company that enrols and has users) or a location (a site, store or division under a subsidiary)."""
    __tablename__ = "hierarchy_node"
    parent_id: Mapped[str | None] = mapped_column(GUID, nullable=True, index=True)
    node_type: Mapped[str] = mapped_column(String(12))  # parent|subsidiary|location
    name: Mapped[str] = mapped_column(String(160))
    company_id: Mapped[str | None] = mapped_column(GUID, nullable=True, unique=True)  # set for parent and subsidiary nodes that are companies
    status: Mapped[str] = mapped_column(String(10), default="active")  # active|dormant|closed
    status_since: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class HierarchySetting(Mixin, Base):
    """SAM-177/178: a value set at a node. It applies to every node below unless a lower node overrides it within `mode`: locked, tighten (only stricter), loosen (stricter, or looser up to `bound`), free."""
    __tablename__ = "hierarchy_setting"
    node_id: Mapped[str] = fk("hierarchy_node.id")
    key: Mapped[str] = mapped_column(String(64))  # e.g. limit.wire_daily, approval.dual_over, security.session_minutes
    value_json: Mapped[dict] = mapped_column(JSON)  # {"v": 250000}
    mode: Mapped[str] = mapped_column(String(8), default="free")  # how lower nodes may change it
    bound: Mapped[float | None] = mapped_column(Float, nullable=True)
    stricter: Mapped[str] = mapped_column(String(6), default="lower")  # lower|higher: which direction is stricter for this key
    __table_args__ = (Index("ux_hier_setting", "node_id", "key", unique=True),)


class HierarchyChange(Mixin, Base):
    """SAM-180..184: a move, acquisition, divestiture or close. Previewed first, approved by a second person, then run as one job that ends with a certificate."""
    __tablename__ = "hierarchy_change"
    kind: Mapped[str] = mapped_column(String(10))  # move|acquire|divest|close
    node_id: Mapped[str] = fk("hierarchy_node.id")
    target_parent_id: Mapped[str | None] = mapped_column(GUID, nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="preview")  # preview|approved|done|cancelled
    effective_on: Mapped[str | None] = mapped_column(String(10), nullable=True)
    plan_json: Mapped[dict] = mapped_column(JSON, default=dict)
    certificate_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    requested_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(GUID, nullable=True)
    reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
