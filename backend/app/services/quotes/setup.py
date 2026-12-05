"""Setup guide and event-day checklist for the crew (DV-FR-63).

``create_setup_guide`` builds, for the chosen (default: approved) option:

* **areas**: one per venue photo that shows the design (placements or a selected preview), plus one per
  other area named by 3D placements or BOM lines; each with the selected preview (labeled "AI preview") and
  the original photo, the items to place with human-readable positions in English and Indonesian
  (:mod:`~app.services.quotes.positions`) and venue-frame coordinates, and the BOM lines of that area;
* **checklist items**: one per placed-item group (``placement``) and one per BOM line (``material``) with
  ``quantity_planned``. Regenerating a guide carries the crew's progress (status, actual quantity, notes,
  photo) over to matching items of the new guide, which replaces the previous one (one live guide per event).

The stored ``SetupGuide.data`` keeps ids and texts only; URLs are signed when the guide is read. The guide
never shows prices (crew members cannot read quotes).
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import OrgContext
from app.core.enums import ChecklistStatus
from app.core.errors import NotFound
from app.core.i18n import t
from app.core.ids import new_id
from app.core.timeutil import to_iso, today_in, utcnow
from app.db.models import (
    BomLine,
    CatalogItem,
    CatalogVariant,
    ChecklistItem,
    Event,
    GeneratedImage,
    PlacedItem,
    Scene,
    SetupGuide,
    Twin,
    User,
    Venue,
    VenueMarker,
    VenuePhoto,
    Zone,
)
from app.imaging.io import encode_jpeg, load_upload
from app.schemas.quotes import (
    ChecklistItemOut,
    ChecklistProgressOut,
    ChecklistUpdateOut,
    SetupAccuracyOut,
    SetupAreaOut,
    SetupBomLineOut,
    SetupCoordsOut,
    SetupGuideOut,
    SetupItemOut,
    SetupOriginOut,
    SetupPhotoOut,
    SetupPlacementOut,
)
from app.services.access import venue_access_level, visible_photos_query
from app.services.privacy import mask_people
from app.services.quotes import constants as C
from app.services.quotes.bom import bom_lines, create_bom, display_name, latest_bom, resolve_scene
from app.services.quotes.labels import area_key, area_name, unit_label
from app.services.quotes.money import format_number, round2
from app.services.quotes.pdf import (
    SetupDoc,
    SetupDocArea,
    SetupItemRow,
    SetupMaterialRow,
    build_setup_pdf,
    prepare_image,
)
from app.services.quotes.positions import (
    describe_photo_position,
    describe_venue_position,
    marker_ref,
    zone_shapes,
)
from app.services.quotes.proposal import format_date, selected_previews
from app.storage import get_storage, join_key
from app.storage.failures import log_storage_failure

log = logging.getLogger(__name__)

_KNOWN_3D_AREAS = {"aisle", "stage", "pelaminan", "entrance", "ceiling", "table", "tables", "guest_tables", "chair",
                   "backdrop", "photo_booth", "registration", "floor", "carpet", "wall", "pillar", "window", "door"}


# ---------------------------------------------------------------------------------------------
# lookups
# ---------------------------------------------------------------------------------------------
def latest_guide(db: Session, event_id: str) -> SetupGuide | None:
    return db.scalar(
        select(SetupGuide)
        .where(SetupGuide.event_id == event_id)
        .order_by(SetupGuide.created_at.desc(), SetupGuide.id.desc())
        .limit(1)
    )


def get_checklist_item_or_404(db: Session, ctx: OrgContext, item_id: str) -> tuple[ChecklistItem, SetupGuide, Event]:
    """Checklist item of the context organization (404 ``setup.checklist_item_not_found``)."""
    item = db.get(ChecklistItem, item_id) if isinstance(item_id, str) else None
    guide = db.get(SetupGuide, item.guide_id) if item is not None else None
    event = db.get(Event, guide.event_id) if guide is not None else None
    if item is None or guide is None or event is None or event.org_id != ctx.org.id or event.deleted_at is not None:
        raise NotFound("setup.checklist_item_not_found")
    return item, guide, event


def guide_items(db: Session, guide: SetupGuide) -> list[ChecklistItem]:
    return list(
        db.scalars(
            select(ChecklistItem)
            .where(ChecklistItem.guide_id == guide.id)
            .order_by(ChecklistItem.sort_order, ChecklistItem.created_at, ChecklistItem.id)
        )
    )


def progress_of(items: list[ChecklistItem]) -> ChecklistProgressOut:
    done = sum(1 for i in items if i.status == ChecklistStatus.done.value)
    issue = sum(1 for i in items if i.status == ChecklistStatus.issue.value)
    total = len(items)
    todo = total - done - issue
    percent = int(round(done * 100 / total)) if total else 0
    return ChecklistProgressOut(done=done, issue=issue, todo=todo, total=total, percent=percent)


# ---------------------------------------------------------------------------------------------
# generation
# ---------------------------------------------------------------------------------------------
def _origin(db: Session, venue: Venue | None) -> tuple[dict[str, Any], Any]:
    """Stored origin description + the primary marker reference (if any)."""
    marker_row = None
    if venue is not None:
        marker_row = db.scalar(
            select(VenueMarker)
            .where(VenueMarker.venue_id == venue.id)
            .order_by(VenueMarker.is_primary.desc(), VenueMarker.code)
            .limit(1)
        )
        if marker_row is not None and not marker_row.is_primary:
            # without a primary marker fall back to the only marker (else none)
            count = len(db.scalars(select(VenueMarker.id).where(VenueMarker.venue_id == venue.id)).all())
            marker_row = marker_row if count == 1 else None
    marker = marker_ref(marker_row)
    if marker is not None:
        label = f" ({marker.label})" if marker.label else ""
        origin = {"frame": "marker", "marker_code": marker.code, "marker_label": marker.label,
                  "description": {loc: t("setup.origin.marker", loc, code=marker.code, label=label) for loc in ("en", "id")}}
        return origin, marker
    has_twin = venue is not None and (
        venue.frame_source == "twin"
        or db.scalar(select(Twin.id).where(Twin.venue_id == venue.id, Twin.status == "ready").limit(1)) is not None
    )
    key = "setup.origin.twin" if has_twin else "setup.origin.none"
    origin = {"frame": "twin" if has_twin else "venue", "marker_code": None, "marker_label": None,
              "description": {loc: t(key, loc) for loc in ("en", "id")}}
    return origin, None


def _area_label_3d(placement: PlacedItem, item: CatalogItem, zones: dict[str, Zone]) -> str:
    zone = zones.get(placement.zone_id) if placement.zone_id else None
    if zone is not None:
        return zone.label
    anchor = (placement.anchor or "").strip()
    if anchor in _KNOWN_3D_AREAS:
        return anchor
    suitable = [z for z in (item.suitable_zones or []) if isinstance(z, str) and z.strip()]
    return suitable[0].strip()[:120] if suitable else "venue3d"


def create_setup_guide(db: Session, ctx: OrgContext, event: Event, scene_id: str | None) -> SetupGuide:
    """Build and store a new setup guide (+ checklist) for the event (the caller commits)."""
    org_id = ctx.org.id
    scene: Scene = resolve_scene(db, ctx, event, scene_id, missing_code="setup.no_approved_scene")
    bom = latest_bom(db, event.id, scene_id=scene.id)
    if bom is None:
        bom = create_bom(db, ctx, event, scene)
    lines = [line for line in bom_lines(db, bom) if line.quantity > 0]
    venue = db.get(Venue, event.venue_id)
    visible_photos: dict[str, VenuePhoto] = {}
    if venue is not None and venue_access_level(db, org_id, venue) is not None:
        visible_photos = {p.id: p for p in db.scalars(visible_photos_query(org_id, venue))}
    origin, marker = _origin(db, venue)

    placements = list(db.scalars(
        select(PlacedItem).where(PlacedItem.scene_id == scene.id)
        .order_by(PlacedItem.sort_order, PlacedItem.created_at, PlacedItem.id)
    ))
    item_ids = {p.catalog_item_id for p in placements}
    items = {i.id: i for i in db.scalars(select(CatalogItem).where(CatalogItem.id.in_(item_ids)))} if item_ids else {}
    variants = ({v.id: v for v in db.scalars(select(CatalogVariant).where(CatalogVariant.item_id.in_(item_ids)))}
                if item_ids else {})
    zone_rows = list(db.scalars(select(Zone).where(Zone.photo_id.in_(list(visible_photos))))) if visible_photos else []
    zones_by_id = {z.id: z for z in zone_rows}
    zones_by_photo: dict[str, list[Zone]] = {}
    for zone in zone_rows:
        zones_by_photo.setdefault(zone.photo_id, []).append(zone)
    storage = get_storage()
    shapes_cache: dict[str, list[Any]] = {}

    def shapes_for(photo: VenuePhoto) -> list[Any]:
        if photo.id not in shapes_cache:
            size = (photo.width, photo.height) if photo.width and photo.height else None
            shapes_cache[photo.id] = zone_shapes(zones_by_photo.get(photo.id, []), storage, size)
        return shapes_cache[photo.id]

    previews = selected_previews(db, org_id, scene)
    areas: OrderedDict[str, dict[str, Any]] = OrderedDict()
    photo_area_by_label: dict[str, str] = {}

    def photo_area(photo: VenuePhoto) -> dict[str, Any]:
        key = f"photo:{photo.id}"
        if key not in areas:
            label = (photo.area_label or "").strip() or photo.shot_type
            preview = previews.get(photo.id)
            areas[key] = {"key": key, "area_label": label, "photo_id": photo.id,
                          "preview_image_id": preview.id if preview is not None else None,
                          "groups": OrderedDict(), "bom_line_ids": [], "checklist_item_ids": [],
                          "_order": (0, photo.sort_order, photo.created_at.isoformat(), photo.id)}
            photo_area_by_label.setdefault(area_key(label), key)
        return areas[key]

    def named_area(label: str) -> dict[str, Any]:
        norm = area_key(label)
        if norm in photo_area_by_label:
            return areas[photo_area_by_label[norm]]
        key = f"area:{norm}"
        if key not in areas:
            areas[key] = {"key": key, "area_label": label, "photo_id": None, "preview_image_id": None,
                          "groups": OrderedDict(), "bom_line_ids": [], "checklist_item_ids": [],
                          "_order": (1, len(areas), "", key)}
        return areas[key]

    # photos with a selected preview or placements come first, in shooting order
    for photo in sorted(visible_photos.values(), key=lambda p: (p.sort_order, p.created_at, p.id)):
        if photo.id in previews or any(p.photo_id == photo.id and p.space == "photo" for p in placements):
            photo_area(photo)

    for placement in placements:
        item = items.get(placement.catalog_item_id)
        if item is None or item.org_id != org_id or item.deleted_at is not None or item.is_concept:
            continue
        variant = variants.get(placement.variant_id) if placement.variant_id else None
        if variant is not None and variant.item_id != item.id:
            variant = None
        photo = visible_photos.get(placement.photo_id) if placement.photo_id else None
        if placement.space == "photo" and photo is not None:
            area = photo_area(photo)
            text, uv = describe_photo_position(placement.position, zones=shapes_for(photo), camera=photo.camera,
                                               width=photo.width, height=photo.height, zone_id=placement.zone_id)
            coords = None
        else:
            area = named_area(_area_label_3d(placement, item, zones_by_id))
            if placement.space == "venue3d":
                text, coords = describe_venue_position(placement.position, marker)
            else:
                text, coords = {loc: t("setup.pos.unknown", loc) for loc in ("en", "id")}, None
            uv = None
        group_key = f"{item.id}:{variant.id if variant else ''}"
        group = area["groups"].get(group_key)
        if group is None:
            group = area["groups"][group_key] = {
                "catalog_item_id": item.id, "variant_id": variant.id if variant else None,
                "name": display_name(item, variant), "category": item.category, "quantity": 0,
                "checklist_item_id": None, "placements": [],
            }
        quantity = max(0, int(placement.quantity or 0))
        group["quantity"] += quantity
        group["placements"].append({"placed_item_id": placement.id, "quantity": quantity, "space": placement.space,
                                    "position": text, "coords": coords, "uv": uv, "notes": placement.notes})

    for line in lines:
        named_area(line.area_label or "general")["bom_line_ids"].append(line.id)

    # checklist (carry the crew's progress over from the previous guide)
    previous = latest_guide(db, event.id)
    carry: dict[tuple[str, str | None, str, str], ChecklistItem] = {}
    if previous is not None:
        for old in guide_items(db, previous):
            kind = "placement" if old.placed_item_id else "material" if old.bom_line_id else "task"
            carry.setdefault((kind, old.catalog_item_id, area_key(old.area_label), old.title), old)

    guide = SetupGuide(id=new_id(), event_id=event.id, scene_id=scene.id, bom_id=bom.id, data={},
                       created_by=ctx.user.id)
    db.add(guide)
    lines_by_id = {line.id: line for line in lines}
    checklist: list[ChecklistItem] = []
    order = 0
    for area in sorted(areas.values(), key=lambda a: a["_order"]):
        for group in area["groups"].values():
            order += 10
            first = group["placements"][0]
            item = ChecklistItem(
                id=new_id(), guide_id=guide.id, area_label=str(area["area_label"])[:120],
                title=str(group["name"])[:300],
                description="; ".join(p["position"][ctx.locale] for p in group["placements"])[:2000],
                placed_item_id=first["placed_item_id"], bom_line_id=None, catalog_item_id=group["catalog_item_id"],
                quantity_planned=float(group["quantity"]), status=ChecklistStatus.todo.value, sort_order=order,
            )
            group["checklist_item_id"] = item.id
            area["checklist_item_ids"].append(item.id)
            checklist.append(item)
        for line_id in area["bom_line_ids"]:
            line = lines_by_id[line_id]
            order += 10
            item = ChecklistItem(
                id=new_id(), guide_id=guide.id, area_label=str(area["area_label"])[:120],
                title=line.description[:300], description=None, placed_item_id=None, bom_line_id=line.id,
                catalog_item_id=line.catalog_item_id, quantity_planned=float(line.quantity),
                status=ChecklistStatus.todo.value, sort_order=order,
            )
            area["checklist_item_ids"].append(item.id)
            checklist.append(item)
    for item in checklist:
        kind = "placement" if item.placed_item_id else "material"
        old = carry.get((kind, item.catalog_item_id, area_key(item.area_label), item.title))
        if old is not None:
            item.status = old.status
            item.quantity_actual = old.quantity_actual
            item.notes = old.notes
            item.photo_key = old.photo_key
            item.checked_by_user_id = old.checked_by_user_id
            item.checked_at = old.checked_at
        db.add(item)

    areas_data = [
        {
            "key": area["key"],
            "area_label": area["area_label"],
            "photo_id": area["photo_id"],
            "preview_image_id": area["preview_image_id"],
            "items": list(area["groups"].values()),
            "bom_line_ids": list(area["bom_line_ids"]),
            "checklist_item_ids": list(area["checklist_item_ids"]),
        }
        for area in sorted(areas.values(), key=lambda a: a["_order"])
    ]
    guide.data = {
        "version": 1,
        "scene": {"id": scene.id, "label": scene.label, "name": scene.name},
        "bom_id": bom.id,
        "origin": origin,
        "generated_at": to_iso(utcnow()),
        "areas": areas_data,
    }
    db.flush()
    # one live guide per event: the crew's progress was carried over, superseded guides are removed so that
    # nothing (e.g. the BOM-accuracy metric over checklist actuals) counts the same work twice
    for old_guide in db.scalars(select(SetupGuide).where(SetupGuide.event_id == event.id, SetupGuide.id != guide.id)):
        db.delete(old_guide)
    db.flush()
    return guide


# ---------------------------------------------------------------------------------------------
# checklist updates
# ---------------------------------------------------------------------------------------------
def update_checklist_item(db: Session, ctx: OrgContext, item: ChecklistItem, fields: dict[str, Any]) -> ChecklistItem:
    """Apply ``status`` / ``quantity_actual`` / ``notes`` (only the given keys). The caller commits."""
    if "status" in fields and fields["status"] is not None:
        status = str(fields["status"])
        item.status = status
        if status in (ChecklistStatus.done.value, ChecklistStatus.issue.value):
            item.checked_by_user_id = ctx.user.id
            item.checked_at = utcnow()
        else:
            item.checked_by_user_id = None
            item.checked_at = None
    if "quantity_actual" in fields:
        value = fields["quantity_actual"]
        item.quantity_actual = round2(value) if value is not None else None
    if "notes" in fields:
        item.notes = (fields["notes"] or "").strip() or None
    return item


def attach_photo(db: Session, ctx: OrgContext, item: ChecklistItem, guide: SetupGuide, data: bytes) -> ChecklistItem:
    """Store a privacy-masked confirmation photo and mark the item done (unless it has an issue).

    ``ProviderUnavailable`` from :func:`mask_people` propagates (503) and nothing is stored.
    """
    settings = get_settings()
    loaded = load_upload(data, max_side=min(C.CHECKLIST_PHOTO_MAX_SIDE, settings.MAX_IMAGE_SIDE))
    masked, _report = mask_people(loaded.rgb)
    # short keys: Windows paths of the local storage backend must stay below 260 characters
    key = join_key("orgs", ctx.org.id, "events", guide.event_id, "checklist", f"{item.id}-{new_id()[:8]}.jpg")
    get_storage().put(key, encode_jpeg(masked, 88), "image/jpeg")
    item.photo_key = key
    if item.status != ChecklistStatus.issue.value:
        item.status = ChecklistStatus.done.value
    item.checked_by_user_id = ctx.user.id
    item.checked_at = utcnow()
    return item


# ---------------------------------------------------------------------------------------------
# read model
# ---------------------------------------------------------------------------------------------
def _url(key: str | None) -> str | None:
    if not key:
        return None
    try:
        return get_storage().url(key)
    except Exception as exc:  # noqa: BLE001 - an invalid key never breaks the guide
        log_storage_failure("sign", exc)
        return None


class _GuideContext:
    """Rows needed to render a guide (loaded once)."""

    def __init__(self, db: Session, guide: SetupGuide, locale: str) -> None:
        self.db = db
        self.guide = guide
        self.locale = locale
        self.data = guide.data if isinstance(guide.data, dict) else {}
        self.items = guide_items(db, guide)
        self.items_by_id = {i.id: i for i in self.items}
        line_ids = {i.bom_line_id for i in self.items if i.bom_line_id}
        for area in self.data.get("areas") or []:
            line_ids.update(area.get("bom_line_ids") or [])
        self.lines = {l.id: l for l in db.scalars(select(BomLine).where(BomLine.id.in_(line_ids)))} if line_ids else {}
        user_ids = {i.checked_by_user_id for i in self.items if i.checked_by_user_id}
        self.users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids)))} if user_ids else {}
        photo_ids = {a.get("photo_id") for a in self.data.get("areas") or [] if a.get("photo_id")}
        self.photos = ({p.id: p for p in db.scalars(select(VenuePhoto).where(VenuePhoto.id.in_(photo_ids)))
                        if p.deleted_at is None} if photo_ids else {})
        image_ids = {a.get("preview_image_id") for a in self.data.get("areas") or [] if a.get("preview_image_id")}
        self.images = ({g.id: g for g in db.scalars(select(GeneratedImage).where(GeneratedImage.id.in_(image_ids)))
                        if g.deleted_at is None} if image_ids else {})
        item_ids = {g.get("catalog_item_id") for a in self.data.get("areas") or [] for g in a.get("items") or []}
        item_ids.discard(None)
        self.catalog = {c.id: c for c in db.scalars(select(CatalogItem).where(CatalogItem.id.in_(item_ids)))} if item_ids else {}
        variant_ids = {g.get("variant_id") for a in self.data.get("areas") or [] for g in a.get("items") or []}
        variant_ids.discard(None)
        self.variants = ({v.id: v for v in db.scalars(select(CatalogVariant).where(CatalogVariant.id.in_(variant_ids)))}
                         if variant_ids else {})
        self.positions: dict[str, dict[str, str]] = {}
        for area in self.data.get("areas") or []:
            for group in area.get("items") or []:
                if group.get("checklist_item_id"):
                    texts = [p.get("position") or {} for p in group.get("placements") or []]
                    self.positions[group["checklist_item_id"]] = {
                        loc: "; ".join(str(x.get(loc) or "") for x in texts if x.get(loc)) for loc in ("en", "id")
                    }


def checklist_item_out(gc: _GuideContext, item: ChecklistItem) -> ChecklistItemOut:
    line = gc.lines.get(item.bom_line_id) if item.bom_line_id else None
    kind = "placement" if item.placed_item_id else "material" if item.bom_line_id else "task"
    unit = line.unit if line is not None else "pcs"
    position = gc.positions.get(item.id)
    user = gc.users.get(item.checked_by_user_id) if item.checked_by_user_id else None
    return ChecklistItemOut(
        id=item.id,
        guide_id=item.guide_id,
        kind=kind,
        area_label=item.area_label,
        area_name=area_name(item.area_label, gc.locale),
        title=item.title,
        description=(position.get(gc.locale) if position else None) or item.description,
        position=position,
        placed_item_id=item.placed_item_id,
        bom_line_id=item.bom_line_id,
        catalog_item_id=item.catalog_item_id,
        quantity_planned=float(item.quantity_planned),
        quantity_actual=item.quantity_actual,
        unit=unit,
        unit_name=unit_label(unit, gc.locale),
        status=item.status,
        photo_url=_url(item.photo_key),
        checked_by_user_id=item.checked_by_user_id,
        checked_by_name=(user.full_name or user.email) if user is not None else None,
        checked_at=item.checked_at,
        notes=item.notes,
        sort_order=item.sort_order,
        updated_at=item.updated_at,
    )


def checklist_update_out(db: Session, ctx: OrgContext, item: ChecklistItem, guide: SetupGuide) -> ChecklistUpdateOut:
    """``{item, progress}`` after a checklist change (progress of the whole guide)."""
    gc = _GuideContext(db, guide, ctx.locale)
    return ChecklistUpdateOut(item=checklist_item_out(gc, item), progress=progress_of(gc.items))


def _accuracy(items: list[ChecklistItem]) -> SetupAccuracyOut:
    errors = [abs(float(i.quantity_actual) - float(i.quantity_planned)) / float(i.quantity_planned)
              for i in items if i.bom_line_id and i.quantity_actual is not None and i.quantity_planned > 0]
    within = sum(1 for e in errors if e <= 0.10 + 1e-9)
    mean = round(sum(errors) / len(errors) * 100, 1) if errors else None
    return SetupAccuracyOut(measured=len(errors), within_10pct=within, mean_abs_pct_error=mean)


def setup_guide_out(db: Session, ctx: OrgContext, guide: SetupGuide) -> SetupGuideOut:
    loc = ctx.locale
    gc = _GuideContext(db, guide, loc)
    event = db.get(Event, guide.event_id)
    venue = db.get(Venue, event.venue_id) if event is not None else None
    scene = db.get(Scene, guide.scene_id)
    areas_out: list[SetupAreaOut] = []
    referenced: set[str] = set()
    for area in gc.data.get("areas") or []:
        photo = gc.photos.get(area.get("photo_id")) if area.get("photo_id") else None
        preview = gc.images.get(area.get("preview_image_id")) if area.get("preview_image_id") else None
        photo_out = None
        if photo is not None:
            photo_out = SetupPhotoOut(
                photo_id=photo.id, shot_type=photo.shot_type, original_url=_url(photo.image_key),
                thumb_url=_url(photo.thumb_key), preview_url=_url(preview.image_key) if preview is not None else None,
                preview_image_id=preview.id if preview is not None else None, width=photo.width, height=photo.height,
            )
        items_out = []
        for group in area.get("items") or []:
            catalog = gc.catalog.get(group.get("catalog_item_id"))
            variant = gc.variants.get(group.get("variant_id")) if group.get("variant_id") else None
            image_key = (variant.image_key if variant is not None and variant.image_key else None) or (
                catalog.cover_image_key if catalog is not None else None)
            placements_out = []
            for p in group.get("placements") or []:
                position = p.get("position") or {}
                coords = p.get("coords")
                placements_out.append(SetupPlacementOut(
                    placed_item_id=p["placed_item_id"], quantity=int(p.get("quantity") or 0), space=p.get("space") or "",
                    position={"en": position.get("en", ""), "id": position.get("id", "")},
                    position_text=position.get(loc) or position.get("en") or "",
                    coords=SetupCoordsOut(**coords) if isinstance(coords, dict) else None,
                    uv=p.get("uv"), notes=p.get("notes"),
                ))
            items_out.append(SetupItemOut(
                catalog_item_id=group["catalog_item_id"], variant_id=group.get("variant_id"), name=group.get("name") or "",
                category=group.get("category"), quantity=int(group.get("quantity") or 0), image_url=_url(image_key),
                placements=placements_out, checklist_item_id=group.get("checklist_item_id"),
            ))
        checklist_by_line = {i.bom_line_id: i.id for i in gc.items if i.bom_line_id}
        lines_out = []
        for line_id in area.get("bom_line_ids") or []:
            line = gc.lines.get(line_id)
            if line is None:
                continue
            lines_out.append(SetupBomLineOut(id=line.id, description=line.description, quantity=float(line.quantity),
                                             unit=line.unit, unit_name=unit_label(line.unit, loc),
                                             checklist_item_id=checklist_by_line.get(line.id)))
        area_items = [gc.items_by_id[i] for i in area.get("checklist_item_ids") or [] if i in gc.items_by_id]
        referenced.update(i.id for i in area_items)
        areas_out.append(SetupAreaOut(
            key=area.get("key") or "", area_label=area.get("area_label"), name=area_name(area.get("area_label"), loc),
            photo=photo_out, items=items_out, bom_lines=lines_out,
            checklist=[checklist_item_out(gc, i) for i in area_items], progress=progress_of(area_items),
        ))
    orphans = [i for i in gc.items if i.id not in referenced]
    if orphans:
        areas_out.append(SetupAreaOut(key="area:general", area_label="general", name=area_name("general", loc),
                                      photo=None, items=[], bom_lines=[],
                                      checklist=[checklist_item_out(gc, i) for i in orphans],
                                      progress=progress_of(orphans)))
    origin = gc.data.get("origin") or {"frame": "venue", "description": {"en": "", "id": ""}}
    description = origin.get("description") or {"en": "", "id": ""}
    return SetupGuideOut(
        id=guide.id,
        event_id=guide.event_id,
        event_name=event.name if event is not None else "",
        event_date=event.event_date,
        venue_name=venue.name if venue is not None else None,
        scene_id=guide.scene_id,
        scene_label=scene.label if scene is not None else (gc.data.get("scene") or {}).get("label"),
        scene_name=scene.name if scene is not None else (gc.data.get("scene") or {}).get("name"),
        bom_id=guide.bom_id,
        origin=SetupOriginOut(frame=origin.get("frame") or "venue", marker_code=origin.get("marker_code"),
                              marker_label=origin.get("marker_label"),
                              description={"en": description.get("en", ""), "id": description.get("id", "")},
                              description_text=description.get(loc) or description.get("en") or ""),
        areas=areas_out,
        progress=progress_of(gc.items),
        accuracy=_accuracy(gc.items),
        created_by=guide.created_by,
        created_at=guide.created_at,
        updated_at=guide.updated_at,
    )


def _check(status: str) -> str:
    return {"done": "[x]", "issue": "[!]"}.get(status, "[ ]")


def _image_bytes(key: str | None) -> bytes | None:
    if not key:
        return None
    try:
        return get_storage().get(key)
    except Exception as exc:  # noqa: BLE001
        log_storage_failure("read", exc)
        return None


def setup_pdf(db: Session, ctx: OrgContext, guide: SetupGuide) -> bytes:
    """Printable guide in the request locale (built from the current checklist state)."""
    loc = ctx.locale
    out = setup_guide_out(db, ctx, guide)
    gc_images = {g.id: g for g in db.scalars(select(GeneratedImage).where(GeneratedImage.id.in_(
        [a.photo.preview_image_id for a in out.areas if a.photo is not None and a.photo.preview_image_id])))}
    photos = {p.id: p for p in db.scalars(select(VenuePhoto).where(VenuePhoto.id.in_(
        [a.photo.photo_id for a in out.areas if a.photo is not None])))}
    areas = []
    for area in out.areas:
        preview = photo = None
        if area.photo is not None:
            image = gc_images.get(area.photo.preview_image_id or "")
            preview = prepare_image(_image_bytes(image.image_key if image is not None else None), 1000)
            row = photos.get(area.photo.photo_id)
            photo = prepare_image(_image_bytes((row.thumb_key or row.image_key) if row is not None else None), 700)
        by_id = {c.id: c for c in area.checklist}
        item_rows = []
        for group in area.items:
            check_item = by_id.get(group.checklist_item_id or "")
            positions = "; ".join(p.position_text for p in group.placements if p.position_text)
            item_rows.append(SetupItemRow(_check(check_item.status if check_item else "todo"), group.name,
                                          format_number(group.quantity, loc), positions))
        material_rows = []
        for line in area.bom_lines:
            check_item = by_id.get(line.checklist_item_id or "")
            actual = ""
            if check_item is not None and check_item.quantity_actual is not None:
                actual = format_number(check_item.quantity_actual, loc)
            material_rows.append(SetupMaterialRow(
                _check(check_item.status if check_item else "todo"), line.description,
                f"{format_number(line.quantity, loc)} {line.unit_name}", actual,
                (check_item.notes or "") if check_item else "",
            ))
        areas.append(SetupDocArea(name=area.name, preview=preview, photo=photo, items=item_rows,
                                  materials=material_rows))
    progress = out.progress
    header_rows = [
        (t("pdf.proposal.date", loc), format_date(out.event_date, loc)),
        (t("pdf.proposal.venue", loc), out.venue_name or ""),
        (t("pdf.setup.option", loc), f"{out.scene_label or ''} {out.scene_name or ''}".strip()),
        (t("pdf.setup.generated", loc), format_date(today_in(ctx.org.timezone), loc)),
    ]
    accent = next((c for c in (ctx.org.brand_colors or []) if isinstance(c, str) and c.startswith("#")), None)
    return build_setup_pdf(SetupDoc(
        locale=loc,
        vendor_name=ctx.org.name,
        accent=accent,
        event_name=out.event_name,
        header_rows=header_rows,
        origin_text=out.origin.description_text,
        progress_text=t("pdf.setup.progress", loc, done=progress.done, issue=progress.issue, todo=progress.todo,
                        percent=progress.percent),
        areas=areas,
    ))


__all__ = [
    "attach_photo",
    "checklist_item_out",
    "checklist_update_out",
    "create_setup_guide",
    "get_checklist_item_or_404",
    "guide_items",
    "latest_guide",
    "progress_of",
    "setup_guide_out",
    "setup_pdf",
    "update_checklist_item",
]
