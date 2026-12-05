"""Placed items of a scene (DV-FR-92; ARCHITECTURE §4.13, §5.1, §5.3, §5.9).

Shared by the REST endpoints of B6 and the live-sync WebSocket of B9::

    values = normalize_placement(db, scene, data, existing=None)       # validated column values
    result = apply_item_op(db, scene, {"op": "item.add", "item": {...}}, user_id=user.id)
    # result == {"op", "item": serialize_item(item) | None, "item_id", "revision"}; the caller commits
    payload = serialize_item(placed_item)                                # JSON-compatible dict

Validation (422 ``ValidationFailed`` unless noted):

* the catalog item belongs to the scene's organization, is not deleted (404 ``catalog.item_not_found``) and is
  not archived (``events.item_archived``); concept items are allowed (serialized with ``is_concept: true``);
* ``variant_id`` belongs to the catalog item (``events.variant_mismatch``);
* ``space="venue3d"`` (§5.1): ``position=[x,y,z]`` finite with ``|x|,|z| ≤ 500`` and ``0 ≤ y ≤ 50``;
  ``rotation`` a quaternion ``[x,y,z,w]`` (normalized; zero → ``events.rotation_invalid``); ``scale=[sx,sy,sz]``
  each in ``[0.05, 20]`` (a single number means uniform); ``photo_id`` must be empty;
* ``space="photo"`` (§5.3): ``photo_id`` is a non-deleted photo of the event's venue visible to the organization
  (``events.photo_required`` / ``events.photo_not_in_venue``); ``position=[u,v]`` in ``[-0.2, 1.2]``;
  ``rotation=[deg]`` in ``[-360, 360]`` (a number is accepted); ``scale=[s,s,s]`` uniform, ``s`` in ``[0.05, 20]``;
* ``zone_id`` is a zone of the item's photo (``photo`` space) or of a photo of the venue (``venue3d``);
* ``quantity`` 1–1000, ``locked`` boolean, ``notes`` ≤ 2000 chars, ``anchor`` ≤ 64 chars;
* a locked item rejects changes of ``position``/``rotation``/``scale`` (and of ``space``/``photo_id``, which move it
  too) with 409 ``scene.item_locked`` unless the same patch sets ``locked=false``. Values equal to the stored ones
  are not changes (clients may resend the whole item).

Keys of *data* / *patch* that are not placement columns (``id``, ``name``, URLs …) are ignored, so clients may
send back serialized items; for a new item an explicit ``null`` space / pose / quantity / locked / sort_order means
the default. Every operation bumps ``scene.revision`` (``versioning.bump_revision``) and flushes.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, object_session

from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.timeutil import to_iso
from app.db.models.catalog import CatalogItem, CatalogVariant, DesignAsset
from app.db.models.event import Event, PlacedItem, Scene
from app.db.models.venue import Venue, VenuePhoto, Zone
from app.services.access import photo_access_level
from app.services.versioning import bump_revision
from app.storage.failures import log_storage_failure

SPACES: tuple[str, ...] = ("venue3d", "photo")
OPS: tuple[str, ...] = ("item.add", "item.update", "item.remove")

VENUE_XZ_LIMIT = 500.0
VENUE_Y_MIN, VENUE_Y_MAX = 0.0, 50.0
PHOTO_UV_MIN, PHOTO_UV_MAX = -0.2, 1.2
PHOTO_ROTATION_LIMIT = 360.0
SCALE_MIN, SCALE_MAX = 0.05, 20.0
QUANTITY_MIN, QUANTITY_MAX = 1, 1000
NOTES_MAX_LENGTH = 2000
ANCHOR_MAX_LENGTH = 64
ID_MAX_LENGTH = 64
SORT_ORDER_LIMIT = 1_000_000

#: Every PlacedItem column a client may set (the order of the returned dict of :func:`normalize_placement`).
PLACEMENT_FIELDS: tuple[str, ...] = (
    "catalog_item_id",
    "variant_id",
    "space",
    "photo_id",
    "zone_id",
    "position",
    "rotation",
    "scale",
    "anchor",
    "quantity",
    "locked",
    "notes",
    "sort_order",
)
#: Fields a locked item refuses to change (they move the item).
LOCK_GUARDED_FIELDS: tuple[str, ...] = ("space", "photo_id", "position", "rotation", "scale")
_REFERENCE_FIELDS = frozenset({"catalog_item_id", "variant_id", "photo_id", "zone_id"})
_CREATE_DEFAULTED_FIELDS = frozenset({"space", "position", "rotation", "scale", "quantity", "locked", "sort_order"})

_ITEM_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_DEFAULT_POSE: dict[str, dict[str, list[float]]] = {
    "venue3d": {"position": [0.0, 0.0, 0.0], "rotation": [0.0, 0.0, 0.0, 1.0], "scale": [1.0, 1.0, 1.0]},
    "photo": {"position": [0.5, 0.75], "rotation": [0.0], "scale": [1.0, 1.0, 1.0]},
}


# ---------------------------------------------------------------------------------------------
# primitive validators
# ---------------------------------------------------------------------------------------------
def _invalid(field: str, reason: str, **extra: Any) -> ValidationFailed:
    return ValidationFailed(
        "events.invalid_placement", params={"field": field}, details={"field": field, "reason": reason, **extra}
    )


def _number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _invalid(field, "not_a_number")
    number = float(value)
    if not math.isfinite(number):
        raise _invalid(field, "not_finite")
    return number + 0.0  # normalises -0.0


def _vector(value: Any, field: str, length: int) -> list[float]:
    if isinstance(value, tuple):
        value = list(value)
    if not isinstance(value, list) or len(value) != length:
        raise _invalid(field, "wrong_length", expected_length=length)
    return [_number(v, field) for v in value]


def _space(value: Any) -> str:
    if value not in SPACES:
        raise _invalid("space", "unknown_space", allowed=list(SPACES))
    return str(value)


def _position(value: Any, space: str) -> list[float]:
    if space == "venue3d":
        x, y, z = _vector(value, "position", 3)
        if abs(x) > VENUE_XZ_LIMIT or abs(z) > VENUE_XZ_LIMIT or not VENUE_Y_MIN <= y <= VENUE_Y_MAX:
            raise ValidationFailed(
                "events.position_out_of_range",
                details={
                    "field": "position",
                    "space": space,
                    "limits": {"x": [-VENUE_XZ_LIMIT, VENUE_XZ_LIMIT], "y": [VENUE_Y_MIN, VENUE_Y_MAX],
                               "z": [-VENUE_XZ_LIMIT, VENUE_XZ_LIMIT]},
                },
            )
        return [x, y, z]
    u, v = _vector(value, "position", 2)
    if not (PHOTO_UV_MIN <= u <= PHOTO_UV_MAX and PHOTO_UV_MIN <= v <= PHOTO_UV_MAX):
        raise ValidationFailed(
            "events.position_out_of_range",
            details={"field": "position", "space": space, "limits": {"u": [PHOTO_UV_MIN, PHOTO_UV_MAX],
                                                                     "v": [PHOTO_UV_MIN, PHOTO_UV_MAX]}},
        )
    return [u, v]


def _rotation(value: Any, space: str) -> list[float]:
    if space == "venue3d":
        quat = _vector(value, "rotation", 4)
        norm = math.sqrt(sum(c * c for c in quat))
        if norm < 1e-9:
            raise ValidationFailed(
                "events.rotation_invalid", details={"field": "rotation", "reason": "zero_quaternion"}
            )
        return [c / norm + 0.0 for c in quat]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = [value]
    (degrees,) = _vector(value, "rotation", 1)
    if abs(degrees) > PHOTO_ROTATION_LIMIT:
        raise ValidationFailed(
            "events.rotation_invalid",
            details={"field": "rotation", "reason": "out_of_range",
                     "limits": [-PHOTO_ROTATION_LIMIT, PHOTO_ROTATION_LIMIT]},
        )
    return [degrees]


def _scale(value: Any, space: str) -> list[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = [value, value, value]
    if space == "photo":
        if isinstance(value, (list, tuple)) and len(value) == 1:
            value = [value[0], value[0], value[0]]
        values = _vector(value, "scale", 3)
        if max(values) - min(values) > 1e-6 * max(1.0, abs(values[0])):
            raise _invalid("scale", "not_uniform")
        values = [values[0]] * 3
    else:
        values = _vector(value, "scale", 3)
    for component in values:
        if not SCALE_MIN <= component <= SCALE_MAX:
            raise ValidationFailed(
                "events.scale_out_of_range",
                params={"min": SCALE_MIN, "max": SCALE_MAX},
                details={"field": "scale", "limits": [SCALE_MIN, SCALE_MAX]},
            )
    return values


def _quantity(value: Any) -> int:
    if isinstance(value, bool):
        raise _invalid("quantity", "not_an_integer")
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        value = int(value)
    if not isinstance(value, int):
        raise _invalid("quantity", "not_an_integer")
    if not QUANTITY_MIN <= value <= QUANTITY_MAX:
        raise ValidationFailed(
            "events.quantity_out_of_range",
            params={"min": QUANTITY_MIN, "max": QUANTITY_MAX},
            details={"field": "quantity", "limits": [QUANTITY_MIN, QUANTITY_MAX]},
        )
    return value


def _bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise _invalid(field, "not_a_boolean")
    return value


def _opt_text(value: Any, field: str, max_length: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _invalid(field, "not_a_string")
    text = value.strip()
    if len(text) > max_length:
        raise _invalid(field, "too_long", max_length=max_length)
    return text or None


def _opt_id(value: Any, field: str) -> str | None:
    return _opt_text(value, field, ID_MAX_LENGTH)


def _sort_order(value: Any) -> int:
    if isinstance(value, bool):
        raise _invalid("sort_order", "not_an_integer")
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        value = int(value)
    if not isinstance(value, int) or abs(value) > SORT_ORDER_LIMIT:
        raise _invalid("sort_order", "not_an_integer")
    return value


def _same(a: Any, b: Any) -> bool:
    """Equality with a float tolerance for vectors (stored JSON may hold ints)."""
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        if len(a) != len(b):
            return False
        try:
            return all(abs(float(x) - float(y)) <= 1e-9 for x, y in zip(a, b, strict=True))
        except (TypeError, ValueError):
            return list(a) == list(b)
    return a == b


# ---------------------------------------------------------------------------------------------
# relational validators
# ---------------------------------------------------------------------------------------------
def scene_event(db: Session, scene: Scene) -> Event:
    """The event of *scene* (via the identity map; never ``None`` for a persisted scene)."""
    event = db.get(Event, scene.event_id)
    if event is None:  # pragma: no cover - FK guarantees existence
        raise NotFound("scene.not_found")
    return event


def _catalog_item(db: Session, org_id: str, item_id: Any) -> CatalogItem:
    item_id = _opt_id(item_id, "catalog_item_id")
    if item_id is None:
        raise _invalid("catalog_item_id", "required")
    item = db.get(CatalogItem, item_id)
    if item is None or item.org_id != org_id or item.deleted_at is not None:
        raise NotFound("catalog.item_not_found")
    if item.status == "archived":
        raise ValidationFailed("events.item_archived", details={"catalog_item_id": item.id})
    return item


def _variant(db: Session, item_id: str, variant_id: Any) -> str | None:
    variant_id = _opt_id(variant_id, "variant_id")
    if variant_id is None:
        return None
    variant = db.get(CatalogVariant, variant_id)
    if variant is None or variant.item_id != item_id:
        raise ValidationFailed(
            "events.variant_mismatch", details={"variant_id": variant_id, "catalog_item_id": item_id}
        )
    return variant.id


def _photo(db: Session, event: Event, photo_id: Any) -> VenuePhoto:
    photo_id = _opt_id(photo_id, "photo_id")
    if photo_id is None:
        raise ValidationFailed("events.photo_required", details={"field": "photo_id"})
    photo = db.get(VenuePhoto, photo_id)
    venue = db.get(Venue, event.venue_id)
    if (
        photo is None
        or venue is None
        or photo.venue_id != event.venue_id
        or photo.deleted_at is not None
        or photo_access_level(db, event.org_id, photo, venue) is None
    ):
        raise ValidationFailed("events.photo_not_in_venue", details={"photo_id": photo_id})
    return photo


def _zone(db: Session, event: Event, zone_id: Any, space: str, photo_id: str | None) -> str | None:
    zone_id = _opt_id(zone_id, "zone_id")
    if zone_id is None:
        return None
    zone = db.get(Zone, zone_id)
    if zone is None:
        raise ValidationFailed("events.zone_mismatch", details={"zone_id": zone_id})
    if space == "photo":
        if zone.photo_id != photo_id:
            raise ValidationFailed("events.zone_mismatch", details={"zone_id": zone_id, "photo_id": photo_id})
    else:
        try:
            _photo(db, event, zone.photo_id)
        except ValidationFailed:
            raise ValidationFailed("events.zone_mismatch", details={"zone_id": zone_id}) from None
    return zone.id


def _next_sort_order(db: Session, scene: Scene) -> int:
    highest = db.scalar(select(func.max(PlacedItem.sort_order)).where(PlacedItem.scene_id == scene.id))
    return int(highest) + 1 if highest is not None else 0


# ---------------------------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------------------------
def normalize_placement(
    db: Session, scene: Scene, data: dict[str, Any], *, existing: PlacedItem | None = None
) -> dict[str, Any]:
    """Validate *data* and return the normalized values of every :data:`PLACEMENT_FIELDS` column.

    Without *existing*, *data* describes a new item (``catalog_item_id`` required; other fields default to
    ``space="venue3d"``, identity pose, quantity 1, appended ``sort_order``). With *existing*, *data* is a patch:
    only the given fields (and the fields that depend on them) are validated and the merged values are returned.
    Raises ``NotFound`` / ``ValidationFailed`` / ``Conflict("scene.item_locked")``.
    """
    if not isinstance(data, Mapping):
        raise _invalid("item", "not_an_object")
    event = scene_event(db, scene)
    patch = {key: data[key] for key in PLACEMENT_FIELDS if key in data}

    if existing is None:
        # explicit nulls of a new item mean "use the default"
        patch = {k: v for k, v in patch.items() if v is not None or k not in _CREATE_DEFAULTED_FIELDS}
        space = _space(patch.get("space", "venue3d"))
        values: dict[str, Any] = {
            "catalog_item_id": None,
            "variant_id": None,
            "space": space,
            "photo_id": None,
            "zone_id": None,
            **{k: list(v) for k, v in _DEFAULT_POSE[space].items()},
            "anchor": None,
            "quantity": 1,
            "locked": False,
            "notes": None,
            "sort_order": None,
        }
        values.update(patch)
        values["space"] = space
        check = set(PLACEMENT_FIELDS)
        current: dict[str, Any] = {}
    else:
        current = {key: getattr(existing, key) for key in PLACEMENT_FIELDS}
        values = {**current, **patch}
        space = _space(values.get("space"))
        values["space"] = space
        # Unchanged references are not re-validated: a client resending the whole item must not fail because
        # e.g. the catalog item was archived after it was placed.
        check = {key for key in patch if key not in _REFERENCE_FIELDS or not _same(patch[key], current.get(key))}
        if space != current.get("space"):
            check |= {"position", "rotation", "scale", "photo_id", "zone_id"}
            if space == "venue3d" and "photo_id" not in patch:
                values["photo_id"] = None
            for key in ("position", "rotation", "scale"):
                if key not in patch:  # the old pose has the other space's shape
                    values[key] = list(_DEFAULT_POSE[space][key])
        if "catalog_item_id" in patch and patch["catalog_item_id"] != current.get("catalog_item_id"):
            check.add("variant_id")
            if "variant_id" not in patch:
                values["variant_id"] = None
        if "photo_id" in check:
            check.add("zone_id")

    out = dict(values)
    if "catalog_item_id" in check:
        out["catalog_item_id"] = _catalog_item(db, event.org_id, values.get("catalog_item_id")).id
    if "variant_id" in check:
        out["variant_id"] = _variant(db, out["catalog_item_id"], values.get("variant_id"))
    if "photo_id" in check:
        if space == "photo":
            out["photo_id"] = _photo(db, event, values.get("photo_id")).id
        elif values.get("photo_id") not in (None, ""):
            raise _invalid("photo_id", "not_allowed_for_venue3d")
        else:
            out["photo_id"] = None
    if "zone_id" in check:
        out["zone_id"] = _zone(db, event, values.get("zone_id"), space, out.get("photo_id"))
    if "position" in check:
        out["position"] = _position(values.get("position"), space)
    if "rotation" in check:
        out["rotation"] = _rotation(values.get("rotation"), space)
    if "scale" in check:
        out["scale"] = _scale(values.get("scale"), space)
    if "anchor" in check:
        out["anchor"] = _opt_text(values.get("anchor"), "anchor", ANCHOR_MAX_LENGTH)
    if "quantity" in check:
        out["quantity"] = _quantity(values.get("quantity"))
    if "locked" in check:
        out["locked"] = _bool(values.get("locked"), "locked")
    if "notes" in check:
        out["notes"] = _opt_text(values.get("notes"), "notes", NOTES_MAX_LENGTH)
    if "sort_order" in check:
        raw = values.get("sort_order")
        out["sort_order"] = _next_sort_order(db, scene) if raw is None and existing is None else _sort_order(raw)

    if existing is not None and bool(existing.locked) and out.get("locked") is not False:
        moved = [key for key in LOCK_GUARDED_FIELDS if key in check and not _same(out.get(key), current.get(key))]
        if moved:
            raise Conflict("scene.item_locked", details={"item_id": existing.id, "fields": moved})
    return {key: out.get(key) for key in PLACEMENT_FIELDS}


def _get_item(db: Session, scene: Scene, item_id: Any) -> PlacedItem:
    if not isinstance(item_id, str) or not item_id:
        raise ValidationFailed(
            "events.invalid_op", params={"reason": "item_id"}, details={"reason": "item_id_required"}
        )
    item = db.get(PlacedItem, item_id)
    if item is None or item.scene_id != scene.id:
        raise NotFound("events.item_not_found", details={"item_id": item_id})
    return item


def _new_item_id(db: Session, requested: Any) -> str | None:
    """A client-chosen id (32 lower-case hex chars, for optimistic UIs) or ``None`` (generated)."""
    if requested is None or requested == "":
        return None
    if not isinstance(requested, str) or not _ITEM_ID_RE.match(requested):
        raise _invalid("id", "invalid_id")
    if db.get(PlacedItem, requested) is not None:
        raise Conflict("events.item_exists", details={"item_id": requested})
    return requested


def apply_item_op(db: Session, scene: Scene, op: dict[str, Any], *, user_id: str | None) -> dict[str, Any]:
    """Apply one item operation to *scene*, bump its revision and flush (the caller commits).

    *op*: ``{"op": "item.add", "item": {...}}`` (optional ``item.id`` = client-chosen 32-hex id),
    ``{"op": "item.update", "item_id": "...", "patch": {...}}`` or ``{"op": "item.remove", "item_id": "..."}``
    (``item_id`` may also be given as ``item.id``; ``patch`` may also be given as ``item``).
    Returns ``{"op", "item": serialize_item(...) | None, "item_id", "revision"}``.
    """
    if not isinstance(op, Mapping):
        raise ValidationFailed("events.invalid_op", params={"reason": "op"}, details={"reason": "not_an_object"})
    kind = op.get("op")
    item_payload = op.get("item")
    if item_payload is not None and not isinstance(item_payload, Mapping):
        raise ValidationFailed("events.invalid_op", params={"reason": "item"}, details={"reason": "item_not_an_object"})

    item: PlacedItem | None
    if kind == "item.add":
        if item_payload is None:
            raise ValidationFailed("events.invalid_op", params={"reason": "item"}, details={"reason": "item_required"})
        values = normalize_placement(db, scene, dict(item_payload))
        requested_id = _new_item_id(db, item_payload.get("id"))
        item = PlacedItem(scene_id=scene.id, updated_by=user_id, **values)
        if requested_id:
            item.id = requested_id
        db.add(item)
        db.flush()
        item_id = item.id
    elif kind == "item.update":
        item_id = op.get("item_id") or (item_payload or {}).get("id")
        patch = op.get("patch")
        if patch is None:
            patch = {k: v for k, v in (item_payload or {}).items() if k != "id"}
        if not isinstance(patch, Mapping):
            raise ValidationFailed(
                "events.invalid_op", params={"reason": "patch"}, details={"reason": "patch_not_an_object"}
            )
        item = _get_item(db, scene, item_id)
        values = normalize_placement(db, scene, dict(patch), existing=item)
        for key, value in values.items():
            if not _same(getattr(item, key), value) or type(getattr(item, key)) is not type(value):
                setattr(item, key, value)
        item.updated_by = user_id
    elif kind == "item.remove":
        item_id = op.get("item_id") or (item_payload or {}).get("id")
        target = _get_item(db, scene, item_id)
        db.delete(target)
        item = None
    else:
        raise ValidationFailed(
            "events.invalid_op", params={"reason": "op"}, details={"reason": "unknown_op", "allowed": list(OPS)}
        )

    revision = bump_revision(scene)
    db.flush()
    return {
        "op": kind,
        "item": serialize_item(item) if item is not None else None,
        "item_id": str(item_id),
        "revision": revision,
    }


# ---------------------------------------------------------------------------------------------
# serialization
# ---------------------------------------------------------------------------------------------
def _url(key: str | None) -> str | None:
    if not key:
        return None
    try:
        from app.storage import get_storage

        return get_storage().url(key)
    except Exception as exc:  # invalid key / storage misconfigured: never break item payloads
        log_storage_failure("sign", exc)
        return None


def _json_list(value: Any) -> list[float]:
    """Stored vector as finite floats (malformed entries become 0.0 so payloads always serialize)."""
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for v in value:
        number = float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0
        out.append(number if math.isfinite(number) else 0.0)
    return out


def serialize_item(item: PlacedItem) -> dict[str, Any]:
    """JSON-compatible dict of a placed item plus catalog details (name, category, ``is_concept`` …).

    ``item_status`` is ``active`` | ``archived`` | ``deleted`` (catalog item state); ``cutout_url`` is the variant
    cut-out or the ready cut-out of the item's design asset; ``image_url`` the item's cover image. URLs are signed;
    storage keys are never exposed.
    """
    session = object_session(item)
    catalog: CatalogItem | None = None
    variant: CatalogVariant | None = None
    asset: DesignAsset | None = None
    if session is not None:
        catalog = session.get(CatalogItem, item.catalog_item_id) if item.catalog_item_id else None
        variant = session.get(CatalogVariant, item.variant_id) if item.variant_id else None
        if catalog is not None and catalog.asset_id:
            asset = session.get(DesignAsset, catalog.asset_id)
    if variant is not None and catalog is not None and variant.item_id != catalog.id:
        variant = None

    if catalog is None:
        status = "deleted"
    elif catalog.deleted_at is not None:
        status = "deleted"
    else:
        status = "archived" if catalog.status == "archived" else "active"
    cutout_key = None
    if variant is not None and variant.image_key:
        cutout_key = variant.image_key
    elif asset is not None and asset.deleted_at is None and asset.cutout_key and asset.cutout_status == "ready":
        cutout_key = asset.cutout_key
    dimensions = dict(catalog.dimensions or {}) if catalog is not None and isinstance(catalog.dimensions, dict) else {}

    return {
        "id": item.id,
        "scene_id": item.scene_id,
        "catalog_item_id": item.catalog_item_id,
        "variant_id": item.variant_id,
        "space": item.space,
        "photo_id": item.photo_id,
        "zone_id": item.zone_id,
        "position": _json_list(item.position),
        "rotation": _json_list(item.rotation),
        "scale": _json_list(item.scale),
        "anchor": item.anchor,
        "quantity": int(item.quantity or 0),
        "locked": bool(item.locked),
        "notes": item.notes,
        "sort_order": int(item.sort_order or 0),
        "updated_by": item.updated_by,
        "created_at": to_iso(item.created_at),
        "updated_at": to_iso(item.updated_at),
        "name": catalog.name if catalog is not None else "",
        "category": catalog.category if catalog is not None else None,
        "is_concept": bool(catalog.is_concept) if catalog is not None else False,
        "item_status": status,
        "variant_name": variant.name if variant is not None else None,
        "color_hex": (variant.color_hex if variant is not None else None),
        "dimensions": {k: v for k, v in dimensions.items() if k in ("width_m", "depth_m", "height_m")},
        "image_url": _url(catalog.cover_image_key) if catalog is not None else None,
        "cutout_url": _url(cutout_key),
    }


__all__ = [
    "LOCK_GUARDED_FIELDS",
    "OPS",
    "PLACEMENT_FIELDS",
    "SPACES",
    "apply_item_op",
    "normalize_placement",
    "scene_event",
    "serialize_item",
]
