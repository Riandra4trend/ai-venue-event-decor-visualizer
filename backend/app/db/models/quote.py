"""Quote tables: bills of materials, BOM lines, quotes, setup guides, checklist items (§2.3).

All money columns are ``BigInteger`` integer IDR.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, Date, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import ChecklistStatus, QuoteStatus
from app.db.base import Base, IdMixin, JSONType, TimestampMixin, UTCDateTime


def default_quote_proposal() -> dict[str, Any]:
    """Initial ``Quote.proposal`` (§4.16)."""
    return {"status": "none"}


class BillOfMaterials(IdMixin, TimestampMixin, Base):
    """BOM computed from a scene version (DV-FR-60/62)."""

    __tablename__ = "bills_of_materials"
    __table_args__ = (Index("ix_boms_event_id", "event_id"), Index("ix_boms_org_id", "org_id"))

    event_id: Mapped[str] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), nullable=False)
    org_id: Mapped[str] = mapped_column(String(32), nullable=False)
    scene_id: Mapped[str] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"), nullable=False)
    scene_version_number: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")  # draft|final
    #: §5.4 inputs (guest_count, tables, chairs, measurements, …)
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    warnings: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    created_by: Mapped[str | None] = mapped_column(String(32))

    lines: Mapped[list[BomLine]] = relationship(
        back_populates="bom",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="[BomLine.sort_order, BomLine.created_at]",
    )


class BomLine(IdMixin, TimestampMixin, Base):
    """One BOM line; ``basis`` records inputs + formula so quantities can be audited (±10 % goal)."""

    __tablename__ = "bom_lines"
    __table_args__ = (Index("ix_bom_lines_bom_id", "bom_id"),)

    bom_id: Mapped[str] = mapped_column(ForeignKey("bills_of_materials.id", ondelete="CASCADE"), nullable=False)
    catalog_item_id: Mapped[str | None] = mapped_column(String(32))
    variant_id: Mapped[str | None] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    area_label: Mapped[str | None] = mapped_column(String(120))
    unit: Mapped[str] = mapped_column(String(16), nullable=False, default="pcs")
    quantity: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    computed_quantity: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    quantity_rule: Mapped[str | None] = mapped_column(String(32))
    basis: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    unit_price: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    pricing_mode: Mapped[str | None] = mapped_column(String(16))
    line_total: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    override_reason: Mapped[str | None] = mapped_column(Text)
    is_manual: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    stock_qty_snapshot: Mapped[int | None] = mapped_column(Integer)
    stock_warning: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    bom: Mapped[BillOfMaterials] = relationship(back_populates="lines")


class Quote(IdMixin, TimestampMixin, Base):
    """Priced quote from a BOM (§5.5). ``number`` = ``Q-YYYY-NNNN`` unique per organization."""

    __tablename__ = "quotes"
    __table_args__ = (
        UniqueConstraint("org_id", "number"),
        Index("ix_quotes_event_id", "event_id"),
    )

    event_id: Mapped[str] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), nullable=False)
    org_id: Mapped[str] = mapped_column(String(32), nullable=False)
    bom_id: Mapped[str] = mapped_column(ForeignKey("bills_of_materials.id", ondelete="CASCADE"), nullable=False)
    number: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=QuoteStatus.draft.value)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="IDR")
    package_id: Mapped[str | None] = mapped_column(String(32))
    subtotal: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    package_discount: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    #: list of ``{label, type: pct|fixed, value}``
    discounts: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    discount_total: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    #: list of ``{label, amount}``
    fees: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    fees_total: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    taxable_base: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    tax_rate_bp: Mapped[int] = mapped_column(Integer, nullable=False, default=1100)
    tax_amount: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    total: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    deposit_pct: Mapped[float] = mapped_column(Float, nullable=False, default=30.0)
    deposit_amount: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    valid_until: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    #: §4.16 ``{status, locale, text{intro,concept,closing}, model, pdf_key, generated_at, job_id}``
    proposal: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=default_quote_proposal)
    share_with_client: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_by: Mapped[str | None] = mapped_column(String(32))

    bom: Mapped[BillOfMaterials] = relationship()


class SetupGuide(IdMixin, TimestampMixin, Base):
    """Crew setup guide for the approved option (DV-FR-63)."""

    __tablename__ = "setup_guides"
    __table_args__ = (Index("ix_setup_guides_event_id", "event_id"),)

    event_id: Mapped[str] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), nullable=False)
    scene_id: Mapped[str] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"), nullable=False)
    bom_id: Mapped[str | None] = mapped_column(String(32))
    data: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    created_by: Mapped[str | None] = mapped_column(String(32))

    items: Mapped[list[ChecklistItem]] = relationship(
        back_populates="guide",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="[ChecklistItem.sort_order, ChecklistItem.created_at]",
    )


class ChecklistItem(IdMixin, TimestampMixin, Base):
    """Event-day checklist entry with optional photo confirmation."""

    __tablename__ = "checklist_items"
    __table_args__ = (Index("ix_checklist_items_guide_id", "guide_id"),)

    guide_id: Mapped[str] = mapped_column(ForeignKey("setup_guides.id", ondelete="CASCADE"), nullable=False)
    area_label: Mapped[str | None] = mapped_column(String(120))
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    placed_item_id: Mapped[str | None] = mapped_column(String(32))
    bom_line_id: Mapped[str | None] = mapped_column(String(32))
    catalog_item_id: Mapped[str | None] = mapped_column(String(32))
    quantity_planned: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    quantity_actual: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=ChecklistStatus.todo.value)
    photo_key: Mapped[str | None] = mapped_column(String(512))
    checked_by_user_id: Mapped[str | None] = mapped_column(String(32))
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    notes: Mapped[str | None] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    guide: Mapped[SetupGuide] = relationship(back_populates="items")


__all__ = [
    "BillOfMaterials",
    "BomLine",
    "ChecklistItem",
    "Quote",
    "SetupGuide",
    "default_quote_proposal",
]
