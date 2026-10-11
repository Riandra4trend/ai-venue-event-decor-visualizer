"""API schemas of package B6: clients, events, options (scenes), versions, placed items, templates, compare,
search and calendar (ARCHITECTURE §3 "B6", §4.13–§4.15)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

from app.core.enums import ElementType, EventStatus, EventType, SceneStatus
from app.schemas.common import HexColor, InputModel, LocaleStr, Name, Vec3

SceneLabel = Annotated[
    str,
    BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v),
    StringConstraints(pattern=r"^[A-F]$"),
    Field(description="Option label A–F", examples=["A"]),
]
StartTime = Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$"), Field(examples=["18:30"])]
ShortText = Annotated[str, StringConstraints(max_length=200)]
LongText = Annotated[str, StringConstraints(max_length=5000)]
Tag = Annotated[str, BeforeValidator(lambda v: v.strip() if isinstance(v, str) else v),
                StringConstraints(min_length=1, max_length=40)]
AccessLevel = Literal["owner", "edit", "use", "view"]
Space = Literal["venue3d", "photo"]


# =============================================================================================
# shared summaries
# =============================================================================================
class ClientSummary(BaseModel):
    """Client of an event. ``phone``/``email`` are only filled for roles with ``client.read``."""

    id: str
    name: str
    partner_name: str | None = None
    erased: bool = False
    deleted: bool = False
    phone: str | None = None
    email: str | None = None


class VenueSummary(BaseModel):
    id: str
    name: str
    city: str | None = None
    venue_type: str | None = None
    dimensions: dict[str, Any] = Field(default_factory=dict)
    frame_source: str | None = None
    access_level: AccessLevel | None = Field(default=None, description="Your organization's access; null = none")
    deleted: bool = False


class EventBrief(BaseModel):
    id: str
    name: str
    event_type: str
    event_date: date
    start_time: str | None = None
    status: str
    guest_count: int
    venue_id: str
    client_id: str


# =============================================================================================
# clients
# =============================================================================================
class ClientCreate(InputModel):
    name: Name
    partner_name: ShortText | None = None
    phone: Annotated[str, StringConstraints(max_length=50)] | None = Field(
        default=None, description="Normalized to E.164 (Indonesian 08… → +628…)"
    )
    email: Annotated[str, StringConstraints(max_length=320)] | None = None
    notes: LongText | None = None
    locale: LocaleStr | None = None
    consent_pdp: bool | None = Field(default=None, description="Must be true: consent under UU PDP")


class ClientUpdate(InputModel):
    name: Name | None = None
    partner_name: ShortText | None = None
    phone: Annotated[str, StringConstraints(max_length=50)] | None = None
    email: Annotated[str, StringConstraints(max_length=320)] | None = None
    notes: LongText | None = None
    locale: LocaleStr | None = None


class ClientOut(BaseModel):
    id: str
    name: str
    partner_name: str | None = None
    phone: str | None = None
    email: str | None = None
    notes: str | None = None
    locale: str
    consent_pdp_at: datetime | None = None
    erased_at: datetime | None = None
    erased: bool = False
    event_count: int = 0
    created_at: datetime
    updated_at: datetime


class ClientDetailOut(ClientOut):
    events: list[EventBrief] = Field(default_factory=list)


class ClientEraseOut(BaseModel):
    client: ClientOut
    events: int = Field(description="Events of the client (kept)")
    voters_anonymized: int


class ExportClient(BaseModel):
    id: str
    name: str
    partner_name: str | None = None
    phone: str | None = None
    email: str | None = None
    notes: str | None = None
    locale: str
    consent_pdp_at: str | None = None
    erased_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class ExportEvent(BaseModel):
    id: str
    name: str
    event_type: str
    event_date: str
    start_time: str | None = None
    guest_count: int
    status: str
    venue_id: str
    venue_name: str | None = None
    notes: str | None = None
    deleted: bool = False
    created_at: str | None = None


class ExportVote(BaseModel):
    event_id: str
    scene_id: str
    scene_label: str | None = None
    voter_name: str | None = None
    voter_role: str | None = None
    preferred: bool
    rating: int | None = None
    created_at: str | None = None


class ExportComment(BaseModel):
    id: str
    event_id: str
    scene_id: str | None = None
    scene_label: str | None = None
    parent_id: str | None = None
    author_type: str
    author_name: str | None = None
    body: str
    is_change_request: bool
    status: str
    created_at: str | None = None


class ClientExportOut(BaseModel):
    """Data-subject export (UU PDP) of one client."""

    exported_at: str
    client: ExportClient
    events: list[ExportEvent]
    votes: list[ExportVote]
    comments: list[ExportComment]


# =============================================================================================
# events
# =============================================================================================
class LayoutTable(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    seats: int = Field(default=10, ge=0, le=100)
    position: Vec3 | None = None


class EventLayout(BaseModel):
    """§4.12 PRD 2 layout import (optional)."""

    model_config = ConfigDict(extra="allow")

    source: Annotated[str, StringConstraints(max_length=32)] = "prd2"
    table_count: int | None = Field(default=None, ge=0, le=10000)
    tables: list[LayoutTable] = Field(default_factory=list, max_length=5000)
    stage: dict[str, Any] | None = None


class EventCreate(InputModel):
    client_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    venue_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    name: Name
    event_type: EventType = EventType.wedding
    event_date: date
    start_time: StartTime | None = None
    guest_count: int = Field(ge=1, le=10000)
    seats_per_table: int | None = Field(default=None, ge=1, le=30, description="Default: organization setting")
    table_count_override: int | None = Field(default=None, ge=1, le=10000)
    layout: EventLayout | None = None
    status: Literal["lead", "concept"] = "lead"
    locale: LocaleStr | None = None
    notes: LongText | None = None


class EventUpdate(InputModel):
    """Partial update. ``null`` clears the optional fields (start_time, table_count_override, layout, notes)."""

    client_id: Annotated[str, StringConstraints(min_length=1, max_length=64)] | None = None
    venue_id: Annotated[str, StringConstraints(min_length=1, max_length=64)] | None = None
    name: Name | None = None
    event_type: EventType | None = None
    event_date: date | None = None
    start_time: StartTime | None = None
    guest_count: int | None = Field(default=None, ge=1, le=10000)
    seats_per_table: int | None = Field(default=None, ge=1, le=30)
    table_count_override: int | None = Field(default=None, ge=1, le=10000)
    layout: EventLayout | None = None
    status: EventStatus | None = None
    locale: LocaleStr | None = None
    notes: LongText | None = None


class EventCounts(BaseModel):
    scenes: int = 0
    open_comments: int = 0
    votes: int = 0
    voters: int = 0


class SceneSummary(BaseModel):
    id: str
    label: str
    name: str
    status: str
    revision: int
    theme_id: str | None = None
    theme_name: str | None = None
    thumbnail_url: str | None = None
    item_count: int = 0
    vote_count: int = 0
    preferred_count: int = 0
    open_comment_count: int = 0
    is_approved: bool = False
    current_version_number: int = 0
    updated_at: datetime


class EventListItem(BaseModel):
    id: str
    name: str
    event_type: str
    event_date: date
    start_time: str | None = None
    status: str
    guest_count: int
    approved_scene_id: str | None = None
    client: ClientSummary
    venue: VenueSummary
    scene_count: int = 0
    created_at: datetime
    updated_at: datetime


class EventOut(BaseModel):
    id: str
    name: str
    event_type: str
    event_date: date
    start_time: str | None = None
    guest_count: int
    seats_per_table: int
    table_count_override: int | None = None
    table_count: int = Field(description="override ?? layout.table_count ?? ceil(guest_count / seats_per_table)")
    layout: dict[str, Any] | None = None
    status: str
    next_statuses: list[str] = Field(default_factory=list, description="Statuses this event may move to")
    approved_scene_id: str | None = None
    locale: str
    notes: str | None = None
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime
    client: ClientSummary
    venue: VenueSummary
    scenes: list[SceneSummary] = Field(default_factory=list)
    counts: EventCounts = Field(default_factory=EventCounts)


class EventStateOut(BaseModel):
    id: str
    status: str
    approved_scene_id: str | None = None


# =============================================================================================
# calendar & search
# =============================================================================================
class CalendarEvent(BaseModel):
    id: str
    name: str
    event_type: str
    status: str
    start_time: str | None = None
    guest_count: int
    venue: VenueSummary
    client: ClientSummary


class CalendarDay(BaseModel):
    date: date
    events: list[CalendarEvent]


class CalendarOut(BaseModel):
    date_from: date
    date_to: date
    venue_id: str | None = None
    total: int
    days: list[CalendarDay]


class SearchVenue(BaseModel):
    id: str
    name: str
    city: str | None = None
    venue_type: str | None = None
    access_level: AccessLevel | None = None


class SearchClient(BaseModel):
    id: str
    name: str
    partner_name: str | None = None
    erased: bool = False


class SearchEvent(BaseModel):
    id: str
    name: str
    event_date: date
    status: str
    venue_id: str
    venue_name: str | None = None
    client_id: str
    client_name: str | None = None


class SearchOut(BaseModel):
    q: str
    venues: list[SearchVenue]
    clients: list[SearchClient]
    events: list[SearchEvent]
    clients_included: bool = Field(description="False when your role cannot read clients (no client.read)")


# =============================================================================================
# placed items
# =============================================================================================
class PlacedItemOut(BaseModel):
    """A placed item (venue frame §5.1 or photo placement §5.3) with catalog details."""

    id: str
    scene_id: str
    catalog_item_id: str
    variant_id: str | None = None
    space: Space
    photo_id: str | None = None
    zone_id: str | None = None
    position: list[float]
    rotation: list[float]
    scale: list[float]
    anchor: str | None = None
    quantity: int
    locked: bool
    notes: str | None = None
    sort_order: int
    updated_by: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    name: str = ""
    category: str | None = None
    is_concept: bool = False
    item_status: Literal["active", "archived", "deleted"] = "active"
    variant_name: str | None = None
    color_hex: str | None = None
    dimensions: dict[str, float | None] = Field(default_factory=dict)
    image_url: str | None = None
    cutout_url: str | None = None


_Num = float
_Rotation = list[_Num] | _Num
_Scale = list[_Num] | _Num


class PlacedItemFields(InputModel):
    """Fields of a new placed item. venue3d: position [x,y,z] m, rotation quaternion [x,y,z,w], scale [sx,sy,sz];
    photo: position [u,v], rotation [deg] (or a number), scale [s,s,s] (or a number)."""

    id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")] | None = Field(
        default=None, description="Optional client-chosen id (32 lower-case hex chars)"
    )
    catalog_item_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    variant_id: str | None = None
    space: Space = "venue3d"
    photo_id: str | None = None
    zone_id: str | None = None
    position: list[_Num] | None = None
    rotation: _Rotation | None = None
    scale: _Scale | None = None
    anchor: str | None = None
    quantity: int = 1
    locked: bool = False
    notes: str | None = None
    sort_order: int | None = None


class PlacedItemCreate(PlacedItemFields):
    base_revision: int = Field(ge=0, description="The scene revision the client edited")


class PlacedItemPatch(InputModel):
    """Only the given fields change. A locked item refuses position/rotation/scale changes unless ``locked=false``."""

    base_revision: int = Field(ge=0)
    catalog_item_id: str | None = None
    variant_id: str | None = None
    space: Space | None = None
    photo_id: str | None = None
    zone_id: str | None = None
    position: list[_Num] | None = None
    rotation: _Rotation | None = None
    scale: _Scale | None = None
    anchor: str | None = None
    quantity: int | None = None
    locked: bool | None = None
    notes: str | None = None
    sort_order: int | None = None


class ItemOpIn(InputModel):
    op: Literal["item.add", "item.update", "item.remove"]
    item: dict[str, Any] | None = Field(default=None, description="item.add: the new item (PlacedItemFields)")
    item_id: str | None = Field(default=None, description="item.update / item.remove")
    patch: dict[str, Any] | None = Field(default=None, description="item.update: fields to change")


class ItemBatchIn(InputModel):
    base_revision: int = Field(ge=0)
    ops: list[ItemOpIn] = Field(default_factory=list, max_length=200)


class ItemOpOut(BaseModel):
    op: str
    item: PlacedItemOut | None = None
    item_id: str
    revision: int


class ItemBatchOut(BaseModel):
    results: list[ItemOpOut]
    revision: int


class PlacedItemListOut(BaseModel):
    items: list[PlacedItemOut]
    total: int
    revision: int


# =============================================================================================
# scenes (options)
# =============================================================================================
class ElementIn(InputModel):
    element: ElementType
    params: dict[str, Any] = Field(default_factory=dict)
    catalog_item_ids: list[Annotated[str, StringConstraints(max_length=64)]] = Field(
        default_factory=list, max_length=50
    )
    notes: Annotated[str, StringConstraints(max_length=1000)] = ""


class RecolorIn(InputModel):
    zone_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    hex: HexColor
    strength: float = Field(default=1.0, ge=0.0, le=1.0)


class AreaPreviewIn(InputModel):
    image_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    set_at: str | None = Field(default=None, description="Ignored (server-filled)")
    set_by: str | None = Field(default=None, description="Ignored (server-filled)")


class MeasurementsIn(InputModel):
    aisle_length_m: float | None = Field(default=None, ge=0, le=1000)
    ceiling_area_m2: float | None = Field(default=None, ge=0, le=100000)
    density: Literal["low", "medium", "high"] | None = None


class SceneDataPatch(InputModel):
    """Deep merge into Scene.data (§4.13): ``elements``/``recolors``/``area_previews`` merge per key (``null``
    removes the key), ``measurements`` per field; ``palette``, ``lighting_preset``, ``notes`` are replaced.
    ``area_previews`` values may be an image id or ``{image_id}``."""

    palette: list[HexColor] | None = Field(default=None, max_length=12)
    elements: dict[str, list[ElementIn] | None] | None = None
    lighting_preset: Literal["day", "evening"] | None = None
    recolors: dict[str, list[RecolorIn] | None] | None = None
    area_previews: dict[str, AreaPreviewIn | Annotated[str, StringConstraints(max_length=64)] | None] | None = None
    measurements: MeasurementsIn | None = None
    notes: LongText | None = None


class SceneCreate(InputModel):
    """``from``: blank | theme (``theme_id``) | template (``template_id``) | duplicate (``duplicate_of``).
    When omitted it is inferred from the id given (else blank)."""

    model_config = ConfigDict(extra="forbid", validate_by_name=True, validate_by_alias=True)

    source: Literal["blank", "theme", "template", "duplicate"] | None = Field(default=None, alias="from")
    name: Annotated[str, BeforeValidator(lambda v: v.strip() if isinstance(v, str) else v),
                    StringConstraints(min_length=1, max_length=200)] | None = None
    theme_id: str | None = None
    template_id: str | None = None
    duplicate_of: str | None = None
    label: SceneLabel | None = None


class SceneDuplicateIn(InputModel):
    name: Annotated[str, BeforeValidator(lambda v: v.strip() if isinstance(v, str) else v),
                    StringConstraints(min_length=1, max_length=200)] | None = None
    label: SceneLabel | None = None


class SceneUpdate(InputModel):
    base_revision: int = Field(ge=0)
    name: Annotated[str, BeforeValidator(lambda v: v.strip() if isinstance(v, str) else v),
                    StringConstraints(min_length=1, max_length=200)] | None = None
    theme_id: str | None = None
    brief_id: str | None = None
    data: SceneDataPatch | None = None


class SceneStatusIn(InputModel):
    status: SceneStatus
    base_revision: int | None = Field(default=None, ge=0, description="Optional optimistic-concurrency check")


class ApproveIn(InputModel):
    scene_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]


class ElementOut(BaseModel):
    element: str
    params: dict[str, Any] = Field(default_factory=dict)
    catalog_item_ids: list[str] = Field(default_factory=list)
    notes: str = ""


class RecolorOut(BaseModel):
    zone_id: str
    hex: str
    strength: float = 1.0


class AreaPreviewRef(BaseModel):
    image_id: str
    set_at: str | None = None
    set_by: str | None = None


class MeasurementsOut(BaseModel):
    aisle_length_m: float | None = None
    ceiling_area_m2: float | None = None
    density: str = "medium"


class SceneDataOut(BaseModel):
    palette: list[str] = Field(default_factory=list)
    elements: dict[str, list[ElementOut]] = Field(default_factory=dict)
    lighting_preset: str = "evening"
    recolors: dict[str, list[RecolorOut]] = Field(default_factory=dict)
    area_previews: dict[str, AreaPreviewRef] = Field(default_factory=dict)
    measurements: MeasurementsOut = Field(default_factory=MeasurementsOut)
    notes: str = ""


class AreaPreviewOut(BaseModel):
    """A selected area preview resolved to URLs, with the original photo of the area."""

    photo_id: str
    image_id: str
    available: bool = Field(description="False when the image or the photo was deleted")
    kind: str | None = None
    image_url: str | None = None
    thumb_url: str | None = None
    width: int | None = None
    height: int | None = None
    set_at: str | None = None
    set_by: str | None = None
    shot_type: str | None = None
    area_label: str | None = None
    photo_url: str | None = None
    photo_thumb_url: str | None = None


class ThemeBrief(BaseModel):
    id: str
    key: str
    name: str


class BriefSummary(BaseModel):
    id: str
    title: str | None = None
    source: str
    locale: str
    theme_key: str | None = None
    palette: list[str] = Field(default_factory=list)
    updated_at: datetime


class VersionOut(BaseModel):
    id: str
    number: int
    message: str | None = None
    source: str
    comment_id: str | None = None
    created_by_user_id: str | None = None
    created_by_voter_id: str | None = None
    created_by_name: str | None = None
    items_count: int = 0
    created_at: datetime


class VersionDetailOut(VersionOut):
    snapshot: dict[str, Any]


class VersionInfo(BaseModel):
    current_number: int
    count: int
    latest: VersionOut | None = None


class SceneOut(BaseModel):
    id: str
    event_id: str
    label: str
    name: str
    status: str
    revision: int
    is_approved: bool = False
    theme_id: str | None = None
    theme: ThemeBrief | None = None
    brief_id: str | None = None
    brief: BriefSummary | None = None
    data: SceneDataOut
    items: list[PlacedItemOut]
    area_previews: list[AreaPreviewOut]
    version: VersionInfo
    next_statuses: list[str] = Field(default_factory=list)
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime


class FitSkipped(BaseModel):
    catalog_item_id: str | None = None
    reason: str
    message: str = ""
    space: str | None = None
    shot_type: str | None = None


class FitWarning(BaseModel):
    code: str
    message: str
    catalog_item_id: str | None = None
    count: int | None = None


class FitScale(BaseModel):
    sx: float | None = None
    sz: float | None = None


class FitReport(BaseModel):
    placed: int
    skipped: list[FitSkipped] = Field(default_factory=list)
    scale: FitScale = Field(default_factory=FitScale)
    warnings: list[FitWarning] = Field(default_factory=list)


class SceneCreateOut(SceneOut):
    """The created option; ``fit_report`` is filled when it was created from a template."""

    fit_report: FitReport | None = None


class SceneStatusOut(BaseModel):
    scene: SceneOut
    event: EventStateOut
    version: VersionOut | None = Field(default=None, description="Auto version created by this change")
    demoted_scene_ids: list[str] = Field(
        default_factory=list, description="Previously approved options moved back to client_visible"
    )


class VersionCreate(InputModel):
    message: Annotated[str, StringConstraints(max_length=500)] | None = None


class VersionRestoreIn(InputModel):
    base_revision: int | None = Field(default=None, ge=0)


class VersionRestoreOut(BaseModel):
    version: VersionOut
    scene: SceneOut
    skipped_items: list[str] = Field(default_factory=list)


# =============================================================================================
# compare
# =============================================================================================
class CompareSceneOut(BaseModel):
    id: str
    label: str
    name: str
    status: str
    is_approved: bool = False
    theme_id: str | None = None
    theme_name: str | None = None
    palette: list[str] = Field(default_factory=list)
    lighting_preset: str | None = None
    item_count: int = 0
    total_quantity: int = 0
    venue3d_item_count: int = 0
    photo_item_count: int = 0


class CompareCellOut(BaseModel):
    scene_id: str
    source: Literal["selected", "latest", "original"]
    is_original: bool
    image_id: str | None = None
    kind: str | None = None
    image_url: str | None = None
    thumb_url: str | None = None
    width: int | None = None
    height: int | None = None


class CompareAreaOut(BaseModel):
    photo_id: str
    shot_type: str
    shot_label: str
    area_label: str | None = None
    photo_url: str | None = None
    photo_thumb_url: str | None = None
    width: int
    height: int
    cells: list[CompareCellOut] = Field(description="One cell per scene, in the order of scene_ids")


class CompareOut(BaseModel):
    event_id: str
    scenes: list[CompareSceneOut]
    areas: list[CompareAreaOut]


# =============================================================================================
# templates
# =============================================================================================
class TemplateCreateIn(InputModel):
    name: Name
    description: Annotated[str, StringConstraints(max_length=2000)] | None = None
    tags: list[Tag] = Field(default_factory=list, max_length=20)


class TemplateUpdate(InputModel):
    name: Name | None = None
    description: Annotated[str, StringConstraints(max_length=2000)] | None = None
    tags: list[Tag] | None = Field(default=None, max_length=20)


class TemplateSourceVenue(BaseModel):
    id: str | None = None
    name: str | None = None
    dimensions: dict[str, Any] = Field(default_factory=dict)


class TemplateOut(BaseModel):
    id: str
    name: str
    description: str | None = None
    tags: list[str] = Field(default_factory=list)
    thumbnail_url: str | None = None
    source_scene_id: str | None = None
    source_venue_id: str | None = None
    source_venue: TemplateSourceVenue | None = None
    item_count: int = 0
    venue3d_item_count: int = 0
    photo_item_count: int = 0
    palette: list[str] = Field(default_factory=list)
    lighting_preset: str | None = None
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime


class TemplateDetailOut(TemplateOut):
    data: dict[str, Any] = Field(description="Template.data (§4.15)")


class TemplateApplyIn(InputModel):
    event_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    label: SceneLabel | None = None
    name: Annotated[str, BeforeValidator(lambda v: v.strip() if isinstance(v, str) else v),
                    StringConstraints(min_length=1, max_length=200)] | None = None


class TemplateApplyOut(BaseModel):
    scene: SceneOut
    fit_report: FitReport


__all__ = [
    "ApproveIn",
    "AreaPreviewIn",
    "AreaPreviewOut",
    "AreaPreviewRef",
    "BriefSummary",
    "CalendarDay",
    "CalendarEvent",
    "CalendarOut",
    "ClientCreate",
    "ClientDetailOut",
    "ClientEraseOut",
    "ClientExportOut",
    "ClientOut",
    "ClientSummary",
    "ClientUpdate",
    "CompareAreaOut",
    "CompareCellOut",
    "CompareOut",
    "CompareSceneOut",
    "ElementIn",
    "ElementOut",
    "EventBrief",
    "EventCounts",
    "EventCreate",
    "EventLayout",
    "EventListItem",
    "EventOut",
    "EventStateOut",
    "EventUpdate",
    "FitReport",
    "FitScale",
    "FitSkipped",
    "FitWarning",
    "ItemBatchIn",
    "ItemBatchOut",
    "ItemOpIn",
    "ItemOpOut",
    "MeasurementsIn",
    "MeasurementsOut",
    "PlacedItemCreate",
    "PlacedItemFields",
    "PlacedItemListOut",
    "PlacedItemOut",
    "PlacedItemPatch",
    "RecolorIn",
    "RecolorOut",
    "SceneCreate",
    "SceneCreateOut",
    "SceneDataOut",
    "SceneDataPatch",
    "SceneDuplicateIn",
    "SceneOut",
    "SceneStatusIn",
    "SceneStatusOut",
    "SceneSummary",
    "SceneUpdate",
    "SearchClient",
    "SearchEvent",
    "SearchOut",
    "SearchVenue",
    "TemplateApplyIn",
    "TemplateApplyOut",
    "TemplateCreateIn",
    "TemplateDetailOut",
    "TemplateOut",
    "TemplateSourceVenue",
    "TemplateUpdate",
    "ThemeBrief",
    "VenueSummary",
    "VersionCreate",
    "VersionDetailOut",
    "VersionInfo",
    "VersionOut",
    "VersionRestoreIn",
    "VersionRestoreOut",
]
