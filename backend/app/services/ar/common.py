"""Shared helpers of the AR package (ARCHITECTURE §4.17, §5.1).

* :func:`share_scene_visible` – a scene is visible through a share link when it belongs to the link's
  event, is not deleted, has a client-facing status (``client_visible`` / ``client_selected`` /
  ``approved``) and – when the link restricts ``scene_ids`` – is one of them.
* :func:`signed_url` – signed file URLs with the long offline TTL (24 h). The expiry is rounded up to the
  next full hour, so every AR package / offline manifest built within the same hour references the
  **same** URLs (service-worker and HTTP caches hit instead of downloading the asset again).
* :func:`resolve_real_size` – ``{width_m, height_m, depth_m, source}`` per dimension from the design asset
  (``real_size``), else the catalog item ``dimensions``, else :data:`CATEGORY_DEFAULT_SIZES`.
* :func:`load_bundle` / :func:`ar_item` – the AR item shape of a ``PlacedItem`` (catalog name/category,
  real size, GLB/USDZ when the 3D model is ``ready``/``accepted``, cut-out of the variant or asset,
  colour of the variant or the item's first colour).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.timeutil import utcnow
from app.db.models.catalog import CatalogItem, CatalogVariant, DesignAsset
from app.db.models.event import PlacedItem, Scene
from app.db.models.share import ShareLink
from app.schemas.common import normalize_hex
from app.storage import get_storage
from app.storage.failures import log_storage_failure

log = logging.getLogger(__name__)

API_PREFIX = "/api/v1"
VENUE3D = "venue3d"
#: Scene statuses a client can see through a share link.
SHARE_VISIBLE_STATUSES: frozenset[str] = frozenset({"client_visible", "client_selected", "approved"})
#: ``DesignAsset.model3d_status`` values whose GLB/USDZ is served to viewers.
MODEL_READY_STATUSES: frozenset[str] = frozenset({"ready", "accepted"})
#: Lifetime of signed asset URLs in AR packages and offline manifests (DV-FR-110).
OFFLINE_URL_TTL_SEC = 24 * 60 * 60
#: Signed URL expiries are rounded up to this bucket so repeated builds reuse identical URLs.
URL_BUCKET_SEC = 60 * 60

#: Category defaults ``(width_m, height_m, depth_m)`` when neither the asset nor the item has a size.
CATEGORY_DEFAULT_SIZES: dict[str, tuple[float, float, float]] = {
    "arch": (2.4, 2.6, 0.6),
    "backdrop": (4.0, 3.0, 0.3),
    "flower_stand": (0.5, 1.4, 0.5),
    "centerpiece": (0.4, 0.5, 0.4),
    "ceiling_drape": (3.0, 0.6, 3.0),
    "chandelier": (0.8, 1.0, 0.8),
    "lighting": (0.3, 0.4, 0.3),
    "aisle_runner": (1.2, 0.01, 10.0),
    "table_linen": (1.8, 0.75, 1.8),
    "chair": (0.45, 0.9, 0.5),
    "chair_cover": (0.45, 0.9, 0.5),
    "gate": (3.0, 3.0, 0.6),
    "signage": (0.6, 1.6, 0.4),
    "carpet": (3.0, 0.01, 4.0),
    "stage": (6.0, 0.6, 4.0),
    "pelaminan": (6.0, 3.0, 2.5),
    "florals": (0.6, 0.6, 0.4),
    "props": (0.5, 0.8, 0.5),
    "furniture": (1.2, 0.8, 0.6),
    "table": (1.8, 0.75, 1.8),
    "other": (0.5, 0.5, 0.5),
}
_SIZE_KEYS = ("width_m", "height_m", "depth_m")


def ws_path(scene_id: str) -> str:
    """WebSocket path of the live sync room of *scene_id* (§5.9)."""
    return f"{API_PREFIX}/ws/scenes/{scene_id}"


def ar_package_path(scene_id: str, *, share_token: str | None = None) -> str:
    """API path of the AR package (vendor or share-link variant)."""
    if share_token:
        return f"{API_PREFIX}/public/share/{share_token}/scenes/{scene_id}/ar"
    return f"{API_PREFIX}/scenes/{scene_id}/ar"


# ---------------------------------------------------------------------------------------------
# share links
# ---------------------------------------------------------------------------------------------
def share_scene_visible(link: ShareLink, scene: Scene | None) -> bool:
    """True when *scene* may be shown through *link* (see module docs)."""
    if scene is None or scene.deleted_at is not None or scene.event_id != link.event_id:
        return False
    if scene.status not in SHARE_VISIBLE_STATUSES:
        return False
    allowed = link.scene_ids
    if allowed is None:
        return True
    return isinstance(allowed, list) and scene.id in {str(s) for s in allowed}


# ---------------------------------------------------------------------------------------------
# signed URLs & sizes
# ---------------------------------------------------------------------------------------------
def long_ttl(now_ts: int | None = None) -> int:
    """TTL (seconds) whose expiry is ``now + 24 h`` rounded up to the next full hour."""
    now = int(utcnow().timestamp()) if now_ts is None else int(now_ts)
    target = ((now + OFFLINE_URL_TTL_SEC) // URL_BUCKET_SEC + 1) * URL_BUCKET_SEC
    return target - now


def signed_url(key: str | None, ttl: int | None = None) -> str | None:
    """Signed URL of a storage key (long offline TTL by default); ``None`` for empty/invalid keys."""
    if not key:
        return None
    try:
        return get_storage().url(key, ttl=ttl if ttl is not None else long_ttl())
    except Exception:  # invalid key / storage misconfigured: never break an AR package
        log.warning("cannot sign a URL for an AR asset", exc_info=True)
        return None


def file_size(key: str | None) -> int | None:
    """Size in bytes of a stored object when the backend can tell (``None`` otherwise)."""
    if not key:
        return None
    try:
        size_fn = getattr(get_storage(), "size", None)
        if size_fn is None:
            return None
        value = size_fn(key)
        return int(value) if value is not None and int(value) >= 0 else None
    except Exception as exc:
        log_storage_failure("size", exc)
        return None


def _positive(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and number > 0 else None


def resolve_real_size(category: str | None, asset: DesignAsset | None, item: CatalogItem | None) -> dict[str, Any]:
    """``{width_m, height_m, depth_m, source}``: asset ``real_size`` > item ``dimensions`` > category default.

    Each dimension is resolved on its own; ``source`` names the most authoritative source used
    (``asset``, ``item`` or ``default``).
    """
    defaults = CATEGORY_DEFAULT_SIZES.get(str(category or "other"), CATEGORY_DEFAULT_SIZES["other"])
    sources: list[tuple[str, Any]] = []
    if asset is not None:
        sources.append(("asset", asset.real_size))
    if item is not None:
        sources.append(("item", item.dimensions))
    out: dict[str, Any] = {}
    used: set[str] = set()
    for index, key in enumerate(_SIZE_KEYS):
        value: float | None = None
        for name, data in sources:
            if isinstance(data, dict):
                value = _positive(data.get(key))
                if value is not None:
                    used.add(name)
                    break
        if value is None:
            value = defaults[index]
            used.add("default")
        out[key] = round(value, 4)
    out["source"] = "asset" if "asset" in used else "item" if "item" in used else "default"
    return out


def first_color_hex(colors: Any) -> str | None:
    """First valid ``#RRGGBB`` of a catalog ``colors`` list (``[{hex, name}]`` or plain strings)."""
    if not isinstance(colors, list):
        return None
    for color in colors:
        value = color.get("hex") if isinstance(color, dict) else color if isinstance(color, str) else None
        if not isinstance(value, str):
            continue
        try:
            return normalize_hex(value)
        except ValueError:
            continue
    return None


def safe_hex(value: Any) -> str | None:
    """``#RRGGBB`` or ``None``."""
    if not isinstance(value, str):
        return None
    try:
        return normalize_hex(value)
    except ValueError:
        return None


def vec(value: Any, length: int, default: Sequence[float]) -> list[float]:
    """Finite float list of *length* (``default`` when malformed)."""
    if isinstance(value, (list, tuple)) and len(value) == length:
        out: list[float] = []
        for v in value:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
                return [float(d) for d in default]
            out.append(float(v))
        return out
    return [float(d) for d in default]


# ---------------------------------------------------------------------------------------------
# AR items
# ---------------------------------------------------------------------------------------------
@dataclass
class CatalogBundle:
    """Catalog rows referenced by a set of placed items (loaded in three queries)."""

    items: dict[str, CatalogItem] = field(default_factory=dict)
    assets: dict[str, DesignAsset] = field(default_factory=dict)
    variants: dict[str, CatalogVariant] = field(default_factory=dict)


def load_bundle(db: Session, placed: Iterable[PlacedItem]) -> CatalogBundle:
    """Load the catalog items, design assets and variants of *placed*."""
    placed = list(placed)
    bundle = CatalogBundle()
    item_ids = {p.catalog_item_id for p in placed if p.catalog_item_id}
    if item_ids:
        bundle.items = {c.id: c for c in db.scalars(select(CatalogItem).where(CatalogItem.id.in_(item_ids)))}
    asset_ids = {c.asset_id for c in bundle.items.values() if c.asset_id}
    if asset_ids:
        bundle.assets = {a.id: a for a in db.scalars(select(DesignAsset).where(DesignAsset.id.in_(asset_ids)))}
    variant_ids = {p.variant_id for p in placed if p.variant_id}
    if variant_ids:
        bundle.variants = {
            v.id: v for v in db.scalars(select(CatalogVariant).where(CatalogVariant.id.in_(variant_ids)))
        }
    return bundle


@dataclass
class ItemFiles:
    """Storage keys of the files a viewer needs for one placed item."""

    glb_key: str | None = None
    usdz_key: str | None = None
    cutout_key: str | None = None


def _item_parts(
    item: PlacedItem, bundle: CatalogBundle
) -> tuple[CatalogItem | None, DesignAsset | None, CatalogVariant | None]:
    catalog = bundle.items.get(item.catalog_item_id)
    if catalog is None:
        return None, None, None
    asset = bundle.assets.get(catalog.asset_id) if catalog.asset_id else None
    if asset is not None and (asset.deleted_at is not None or asset.org_id != catalog.org_id):
        asset = None
    variant = bundle.variants.get(item.variant_id) if item.variant_id else None
    if variant is not None and variant.item_id != catalog.id:
        variant = None
    return catalog, asset, variant


def item_files(item: PlacedItem, bundle: CatalogBundle) -> ItemFiles:
    """Storage keys of the GLB / USDZ (model ``ready``/``accepted`` only) and the cut-out of *item*."""
    _catalog, asset, variant = _item_parts(item, bundle)
    files = ItemFiles()
    if asset is not None and asset.model3d_status in MODEL_READY_STATUSES:
        files.glb_key = asset.glb_key or None
        files.usdz_key = asset.usdz_key or None
    if variant is not None and variant.image_key:
        files.cutout_key = variant.image_key
    elif asset is not None and asset.cutout_key and asset.cutout_status != "failed":
        files.cutout_key = asset.cutout_key
    return files


def is_hidden_from_clients(item: PlacedItem, bundle: CatalogBundle) -> bool:
    """Concept (inspiration-only) catalog items never reach client-facing surfaces."""
    catalog = bundle.items.get(item.catalog_item_id)
    return catalog is None or bool(catalog.is_concept)


def ar_item(item: PlacedItem, bundle: CatalogBundle, *, public: bool, ttl: int | None = None) -> dict[str, Any] | None:
    """The §4.17 AR item of *item* (``None`` when its catalog item is missing or hidden from clients)."""
    catalog, asset, variant = _item_parts(item, bundle)
    if catalog is None or (public and catalog.is_concept):
        return None
    files = item_files(item, bundle)
    color = safe_hex(variant.color_hex) if variant is not None and variant.color_hex else None
    return {
        "id": item.id,
        "catalog_item_id": catalog.id,
        "variant_id": variant.id if variant is not None else None,
        "name": catalog.name,
        "category": catalog.category,
        "position": vec(item.position, 3, (0.0, 0.0, 0.0)),
        "rotation": vec(item.rotation, 4, (0.0, 0.0, 0.0, 1.0)),
        "scale": vec(item.scale, 3, (1.0, 1.0, 1.0)),
        "real_size": resolve_real_size(catalog.category, asset, catalog),
        "glb_url": signed_url(files.glb_key, ttl),
        "usdz_url": signed_url(files.usdz_key, ttl),
        "cutout_url": signed_url(files.cutout_key, ttl),
        "color_hex": color or first_color_hex(catalog.colors),
        "locked": bool(item.locked),
        "anchor": item.anchor,
        "quantity": int(item.quantity or 1),
    }


def venue3d_items(db: Session, scene_id: str) -> list[PlacedItem]:
    """Placed items of *scene_id* in venue coordinates (``space='venue3d'``), in display order."""
    return list(
        db.scalars(
            select(PlacedItem)
            .where(PlacedItem.scene_id == scene_id, PlacedItem.space == VENUE3D)
            .order_by(PlacedItem.sort_order, PlacedItem.created_at, PlacedItem.id)
        )
    )


def ar_items(db: Session, scene_id: str, *, public: bool, ttl: int | None = None) -> list[dict[str, Any]]:
    """Every AR item of *scene_id* (concept items are omitted for share viewers)."""
    placed = venue3d_items(db, scene_id)
    bundle = load_bundle(db, placed)
    out = []
    for item in placed:
        data = ar_item(item, bundle, public=public, ttl=ttl)
        if data is not None:
            out.append(data)
    return out


__all__ = [
    "API_PREFIX",
    "CATEGORY_DEFAULT_SIZES",
    "MODEL_READY_STATUSES",
    "OFFLINE_URL_TTL_SEC",
    "SHARE_VISIBLE_STATUSES",
    "VENUE3D",
    "CatalogBundle",
    "ItemFiles",
    "ar_item",
    "ar_items",
    "ar_package_path",
    "file_size",
    "first_color_hex",
    "is_hidden_from_clients",
    "item_files",
    "load_bundle",
    "long_ttl",
    "resolve_real_size",
    "safe_hex",
    "share_scene_visible",
    "signed_url",
    "vec",
    "venue3d_items",
    "ws_path",
]
