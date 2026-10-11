"""Catalog references of a preview (catalog mode, ARCHITECTURE §5.6): which items, where, and their cut-outs.

Sources: the brief's ``catalog_matches``, the ``catalog_item_ids`` of brief elements (target zone = the
element's zone key) and — except for region edits — the scene's photo placements of this photo
(``PlacedItem.space == "photo"``: ``position = [u, v]``, ``scale = [s, …]``, ``rotation = [deg]``).
Only the organization's own, non-deleted, active items are used; concept items are never references in
catalog mode. The cut-out is the variant's image when the variant has one, else the item's design asset
cut-out. Inspiration mode has no references.
"""

from __future__ import annotations

import logging
import math
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.base import RefImage
from app.db.models.catalog import CatalogItem, CatalogVariant, DesignAsset
from app.db.models.event import PlacedItem, Scene
from app.imaging.io import decode_rgba
from app.storage import get_storage

log = logging.getLogger(__name__)

__all__ = ["RefSpec", "collect_references", "load_reference_images"]

MAX_REFERENCES = 16
_REPEAT_CATEGORIES = {"flower_stand": 8, "florals": 4, "props": 2, "lighting": 4}


@dataclass
class RefSpec:
    item_id: str
    variant_id: str | None
    name: str
    category: str
    zone: str | None
    placed: bool
    placement: dict[str, Any] | None
    quantity: int
    has_cutout: bool
    cutout_key: str | None
    real_size: dict[str, Any] | None

    def public(self) -> dict[str, Any]:
        """The part shown in API responses (no storage keys)."""
        return {"item_id": self.item_id, "variant_id": self.variant_id, "name": self.name, "category": self.category,
                "zone": self.zone, "placed": self.placed, "has_cutout": self.has_cutout}

    def stored(self) -> dict[str, Any]:
        return asdict(self)


def _num(value: Any) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _placement(item: PlacedItem) -> dict[str, Any] | None:
    pos = item.position if isinstance(item.position, list) else []
    if len(pos) < 2:
        return None
    u, v = _num(pos[0]), _num(pos[1])
    if u is None or v is None:
        return None
    scale = item.scale if isinstance(item.scale, list) and item.scale else [1.0]
    rot = item.rotation if isinstance(item.rotation, list) and item.rotation else [0.0]
    s = _num(scale[0]) or 1.0
    r = _num(rot[0]) or 0.0
    return {"u": u, "v": v, "scale": max(0.05, min(20.0, s)), "rotation_deg": max(-180.0, min(180.0, r))}


def _asset_for(db: Session, item: CatalogItem) -> DesignAsset | None:
    asset = db.get(DesignAsset, item.asset_id) if item.asset_id else None
    if asset is not None and asset.deleted_at is None and asset.cutout_key:
        return asset
    return db.scalar(
        select(DesignAsset)
        .where(DesignAsset.item_id == item.id, DesignAsset.deleted_at.is_(None), DesignAsset.cutout_key.is_not(None))
        .order_by(DesignAsset.created_at.desc())
        .limit(1)
    )


def _real_size(asset: DesignAsset | None, item: CatalogItem) -> dict[str, Any] | None:
    for source in ((asset.real_size if asset is not None else None), item.dimensions):
        if isinstance(source, dict) and any(_num(source.get(k)) for k in ("height_m", "width_m")):
            return {k: _num(source.get(k)) for k in ("width_m", "height_m", "depth_m") if _num(source.get(k))}
    return None


def collect_references(db: Session, org_id: str, *, brief: dict[str, Any], scene: Scene | None, photo_id: str,
                       mode: str) -> list[RefSpec]:
    """Reference specs for a request (no image data yet)."""
    if mode == "inspiration":
        return []
    wanted: list[tuple[str, str | None, str | None, int, dict[str, Any] | None]] = []
    for match in brief.get("catalog_matches") or []:
        wanted.append((match["item_id"], match.get("variant_id"), match.get("zone"), int(match.get("quantity_hint") or 1), None))
    for key, entry in (brief.get("zones") or {}).items():
        for element in entry.get("elements") or []:
            for item_id in element.get("catalog_item_ids") or []:
                wanted.append((item_id, None, key, 1, None))
    if scene is not None and mode != "region_edit":
        placed = db.scalars(
            select(PlacedItem)
            .where(PlacedItem.scene_id == scene.id, PlacedItem.space == "photo", PlacedItem.photo_id == photo_id)
            .order_by(PlacedItem.sort_order, PlacedItem.created_at)
        ).all()
        for p in placed:
            placement = _placement(p)
            if placement is not None:
                wanted.append((p.catalog_item_id, p.variant_id, None, 1, placement))
    if not wanted:
        return []
    ids = list({w[0] for w in wanted})
    items = {
        i.id: i
        for i in db.scalars(
            select(CatalogItem).where(CatalogItem.id.in_(ids), CatalogItem.org_id == org_id, CatalogItem.deleted_at.is_(None))
        ).all()
    }
    specs: list[RefSpec] = []
    seen: dict[tuple[str, str | None, str | None], RefSpec] = {}
    for item_id, variant_id, zone, qty, placement in wanted:
        item = items.get(item_id)
        if item is None or item.status == "archived" or item.is_concept:
            continue
        variant = db.get(CatalogVariant, variant_id) if variant_id else None
        if variant is not None and variant.item_id != item.id:
            variant = None
        asset = _asset_for(db, item)
        cutout = (variant.image_key if variant is not None and variant.image_key else None) or (
            asset.cutout_key if asset is not None else None)
        name = item.name if variant is None else f"{item.name} ({variant.name})"
        if placement is None:
            key = (item.id, variant.id if variant else None, zone)
            if key in seen:
                seen[key].quantity = max(seen[key].quantity, qty)
                continue
        spec = RefSpec(item.id, variant.id if variant else None, name, item.category, zone, placement is not None,
                       placement, max(1, qty), bool(cutout), cutout, _real_size(asset, item))
        specs.append(spec)
        if placement is None:
            seen[(item.id, spec.variant_id, zone)] = spec
        if len(specs) >= MAX_REFERENCES:
            break
    return specs


def load_reference_images(specs: list[dict[str, Any]]) -> tuple[list[RefImage], list[dict[str, Any]]]:
    """Decode the cut-outs of stored specs → ``(RefImage list, spec per RefImage)``.

    Items placed several times automatically (flower stands in pairs …) are repeated up to their quantity.
    Missing or unreadable cut-outs are skipped.
    """
    storage = get_storage()
    refs: list[RefImage] = []
    owners: list[dict[str, Any]] = []
    for spec in specs:
        key = spec.get("cutout_key")
        if not key:
            continue
        try:
            rgba = decode_rgba(storage.get(key))
        except Exception:  # noqa: BLE001 - a broken cut-out must not fail the whole preview
            log.warning("cannot read cut-out of catalog item %s", spec.get("item_id"))
            continue
        if not (np.asarray(rgba)[..., 3] > 8).any():
            continue
        repeat = 1
        if not spec.get("placed"):
            repeat = max(1, min(_REPEAT_CATEGORIES.get(str(spec.get("category")), 1), int(spec.get("quantity") or 1)))
        for _ in range(repeat):
            refs.append(RefImage(name=str(spec.get("name") or ""), rgba=rgba, category=str(spec.get("category") or "other"),
                                 real_size=spec.get("real_size"), item_id=spec.get("item_id"),
                                 variant_id=spec.get("variant_id"), target_zone=spec.get("zone"),
                                 placement=spec.get("placement")))
            owners.append(spec)
    return refs, owners
