"""Catalog tables: items, variants, design assets, packages (§2.3).

``CatalogItem.asset_id`` ↔ ``DesignAsset.item_id`` reference each other; both are optional links with
``ON DELETE SET NULL`` (the item FK uses ``use_alter`` to break the creation cycle).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import AssetKind, Model3DStatus, PricingMode, QuantityRule, Unit
from app.db.base import Base, IdMixin, JSONType, TimestampMixin, UTCDateTime


class CatalogItem(IdMixin, TimestampMixin, Base):
    """A decor item the vendor can deliver (price in integer IDR; ``stock_qty NULL`` = unlimited)."""

    __tablename__ = "catalog_items"
    __table_args__ = (
        Index("ix_catalog_items_org_status", "org_id", "deleted_at", "status"),
        Index("ix_catalog_items_org_category", "org_id", "category"),
        Index("ix_catalog_items_org_sku", "org_id", "sku"),
    )

    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    sku: Mapped[str | None] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    #: ``{width_m, depth_m, height_m}``
    dimensions: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    #: list of ``{hex, name}``
    colors: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    materials: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    flower_types: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    style_tags: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    #: list of ZoneLabel values or area names
    suitable_zones: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    pricing_mode: Mapped[str] = mapped_column(String(16), nullable=False, default=PricingMode.rental.value)
    unit: Mapped[str] = mapped_column(String(16), nullable=False, default=Unit.pcs.value)
    unit_price: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    stock_qty: Mapped[int | None] = mapped_column(Integer)
    quantity_rule: Mapped[str] = mapped_column(
        String(32), nullable=False, default=QuantityRule.per_placement.value
    )
    quantity_params: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")  # active|archived
    is_concept: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    asset_id: Mapped[str | None] = mapped_column(
        ForeignKey("design_assets.id", ondelete="SET NULL", use_alter=True, name="fk_catalog_items_asset_id")
    )
    cover_image_key: Mapped[str | None] = mapped_column(String(512))
    created_by: Mapped[str | None] = mapped_column(String(32))
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    variants: Mapped[list[CatalogVariant]] = relationship(
        back_populates="item",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="CatalogVariant.created_at",
    )
    asset: Mapped[DesignAsset | None] = relationship(foreign_keys=[asset_id], post_update=True)


class CatalogVariant(IdMixin, TimestampMixin, Base):
    """Color/flower variant of a catalog item with optional price/stock overrides."""

    __tablename__ = "catalog_variants"
    __table_args__ = (Index("ix_catalog_variants_item_id", "item_id"),)

    item_id: Mapped[str] = mapped_column(ForeignKey("catalog_items.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    color_hex: Mapped[str | None] = mapped_column(String(7))
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    unit_price: Mapped[int | None] = mapped_column(BigInteger)
    stock_qty: Mapped[int | None] = mapped_column(Integer)
    image_key: Mapped[str | None] = mapped_column(String(512))
    sku_suffix: Mapped[str | None] = mapped_column(String(32))

    item: Mapped[CatalogItem] = relationship(back_populates="variants")

    @property
    def effective_unit_price(self) -> int:
        """Variant price override or the item's price."""
        return int(self.unit_price if self.unit_price is not None else self.item.unit_price)

    @property
    def effective_stock_qty(self) -> int | None:
        """Variant stock overrides item stock (``None`` = unlimited)."""
        return self.stock_qty if self.stock_qty is not None else self.item.stock_qty


class DesignAsset(IdMixin, TimestampMixin, Base):
    """Photographed decor item → cut-out, real size, attributes, optional 3D model (DV-FR-80..87)."""

    __tablename__ = "design_assets"
    __table_args__ = (
        Index("ix_design_assets_org_deleted", "org_id", "deleted_at"),
        Index("ix_design_assets_item_id", "item_id"),
    )

    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    item_id: Mapped[str | None] = mapped_column(ForeignKey("catalog_items.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default=AssetKind.item.value)
    #: list of ``{key, thumb_key, angle, width, height}``
    photos: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    cutout_key: Mapped[str | None] = mapped_column(String(512))
    #: none|queued|processing|ready|failed
    cutout_status: Mapped[str] = mapped_column(String(16), nullable=False, default="none")
    cutout_bbox: Mapped[list[Any] | None] = mapped_column(JSONType)
    #: §4.9 ``{width_m, height_m, depth_m, reference, method}``
    real_size: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    #: §4.10 ``{proposed, confirmed, proposed_by, confirmed_by, confirmed_at}``
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    glb_key: Mapped[str | None] = mapped_column(String(512))
    usdz_key: Mapped[str | None] = mapped_column(String(512))
    model3d_status: Mapped[str] = mapped_column(String(16), nullable=False, default=Model3DStatus.none.value)
    model3d_source: Mapped[str | None] = mapped_column(String(32))
    model3d_meta: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    #: §4.11 ``{captured_by_user_id, owner_org_id, usage_rights, source, source_url?, notes?}``
    rights: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    created_by: Mapped[str | None] = mapped_column(String(32))
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    item: Mapped[CatalogItem | None] = relationship(foreign_keys=[item_id])


class Package(IdMixin, TimestampMixin, Base):
    """Package template, e.g. "Paket Silver, 300 tamu" (DV-FR-32)."""

    __tablename__ = "packages"
    __table_args__ = (Index("ix_packages_org_id", "org_id"),)

    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    guest_count: Mapped[int | None] = mapped_column(Integer)
    price: Mapped[int | None] = mapped_column(BigInteger)
    discount_pct: Mapped[float | None] = mapped_column(Float)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    items: Mapped[list[PackageItem]] = relationship(
        back_populates="package", cascade="all, delete-orphan", passive_deletes=True
    )


class PackageItem(IdMixin, TimestampMixin, Base):
    """Catalog item × quantity inside a package."""

    __tablename__ = "package_items"
    __table_args__ = (Index("ix_package_items_package_id", "package_id"),)

    package_id: Mapped[str] = mapped_column(ForeignKey("packages.id", ondelete="CASCADE"), nullable=False)
    item_id: Mapped[str] = mapped_column(ForeignKey("catalog_items.id", ondelete="CASCADE"), nullable=False)
    variant_id: Mapped[str | None] = mapped_column(String(32))
    quantity: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    quantity_rule: Mapped[str | None] = mapped_column(String(32))

    package: Mapped[Package] = relationship(back_populates="items")
    item: Mapped[CatalogItem] = relationship()


__all__ = ["CatalogItem", "CatalogVariant", "DesignAsset", "Package", "PackageItem"]
