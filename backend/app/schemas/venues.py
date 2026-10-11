"""API schemas of package B1 – venues & capture (ARCHITECTURE §3 "B1", §4.2–4.5, §5.1).

Request bodies derive from :class:`~app.schemas.common.InputModel` (unknown fields → 422); responses from
:class:`~app.schemas.common.APIModel`. Responses expose signed file URLs, never storage keys.
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.core.enums import (
    EventType,
    FrameSource,
    MarkerKind,
    MarkerMount,
    ShotType,
    VenueSharePermission,
    VenueType,
)
from app.schemas.common import I18nText, InputModel, Name, OrgBrief, Quat, Vec3

AccessLevel = Literal["owner", "edit", "use", "view"]
Visibility = Literal["private", "shared"]
AnalysisStatus = Literal["pending", "running", "done", "failed"]
OwnerType = Literal["venue", "vendor", "other"]
RightsLicense = Literal["own", "permission", "unknown"]

#: Largest accepted ``frame_meta`` (serialized JSON).
MAX_FRAME_META_BYTES = 16 * 1024


def _blank_to_none(value: Any) -> Any:
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def _strip(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


# Optional trimmed text; blank strings become ``None``.
OptStr120 = Annotated[Annotated[str, StringConstraints(max_length=120)] | None, BeforeValidator(_blank_to_none)]
OptStr200 = Annotated[Annotated[str, StringConstraints(max_length=200)] | None, BeforeValidator(_blank_to_none)]
OptStr500 = Annotated[Annotated[str, StringConstraints(max_length=500)] | None, BeforeValidator(_blank_to_none)]
OptStr2000 = Annotated[Annotated[str, StringConstraints(max_length=2000)] | None, BeforeValidator(_blank_to_none)]


NoteText = Annotated[str, BeforeValidator(_strip), StringConstraints(max_length=4000)]
Label = Annotated[str, BeforeValidator(_strip), StringConstraints(min_length=1, max_length=120)]
Meters = Annotated[float, Field(ge=0, le=100_000, allow_inf_nan=False)]
CeilingMeters = Annotated[float, Field(ge=0, le=1_000, allow_inf_nan=False)]
SquareMeters = Annotated[float, Field(ge=0, le=10_000_000, allow_inf_nan=False)]


# =============================================================================================
# shot lists (DV-FR-01/03)
# =============================================================================================
class ShotOut(BaseModel):
    """One guided shot of a capture shot list."""

    shot_type: ShotType
    title: I18nText
    tips: I18nText = Field(description="Where to stand and how to hold the phone (en + id)")
    required: bool
    min_photos: int = Field(ge=1)


class ShotListOut(BaseModel):
    """Ordered capture guide for one event type."""

    event_type: EventType
    guidance: I18nText = Field(description="General capture guidance (empty venue, people are blurred)")
    shots: list[ShotOut]


# =============================================================================================
# venues
# =============================================================================================
class VenueDimensions(BaseModel):
    """§4.2 ``{width_m, length_m, ceiling_height_m, floor_area_m2}`` (meters / m², all optional)."""

    model_config = ConfigDict(extra="forbid")

    width_m: Meters | None = None
    length_m: Meters | None = None
    ceiling_height_m: CeilingMeters | None = None
    floor_area_m2: SquareMeters | None = Field(
        default=None, description="Defaults to width_m × length_m when missing"
    )


class VenueNotes(BaseModel):
    """Venue notes (DV-FR-90): load-in rules, ceiling hooks, power points, other."""

    load_in: str = ""
    ceiling_hooks: str = ""
    power_points: str = ""
    other: str = ""


class VenueNotesPatch(InputModel):
    """Partial notes update (only provided keys change; ``null`` clears)."""

    load_in: NoteText | None = None
    ceiling_hooks: NoteText | None = None
    power_points: NoteText | None = None
    other: NoteText | None = None


class VenueCreate(InputModel):
    """``POST /venues`` – the venue is owned by the caller's organization."""

    name: Name
    address: OptStr500 = None
    city: OptStr120 = None
    venue_type: VenueType = VenueType.other
    capacity: int | None = Field(default=None, ge=0, le=1_000_000)
    dimensions: VenueDimensions | None = None
    notes: VenueNotesPatch | None = None
    visibility: Visibility = "private"
    is_official: bool = Field(default=False, description="Only organizations of kind venue_owner (DV-FR-95)")


class VenueUpdate(InputModel):
    """``PATCH /venues/{id}``. ``dimensions`` and ``notes`` are merged key by key (``null`` clears a key);
    ``visibility`` and ``is_official`` need the owner organization."""

    name: Name | None = None
    address: OptStr500 = None
    city: OptStr120 = None
    venue_type: VenueType | None = None
    capacity: int | None = Field(default=None, ge=0, le=1_000_000)
    dimensions: VenueDimensions | None = None
    notes: VenueNotesPatch | None = None
    visibility: Visibility | None = None
    is_official: bool | None = None


class PhotoRightsIn(InputModel):
    """``PATCH /venues/{id}/rights`` (§4.3, DV-FR-74). Provided fields are merged into the stored record;
    ``recorded_by_user_id`` / ``recorded_at`` are set by the server."""

    owner_name: OptStr200 = None
    owner_type: OwnerType | None = None
    license: RightsLicense | None = None
    reuse_allowed: bool | None = None
    permission_note: OptStr2000 = None


class PhotoRightsOut(BaseModel):
    """Photo ownership and reuse permission. ``permission_note``, ``permission_doc_url`` and
    ``recorded_by_user_id`` are only returned to the owner organization."""

    recorded: bool = Field(description="False until the rights were recorded once")
    owner_name: str | None = None
    owner_type: OwnerType | None = None
    license: RightsLicense | None = None
    reuse_allowed: bool = False
    permission_note: str | None = None
    has_document: bool = False
    permission_doc_url: str | None = None
    permission_doc_type: str | None = None
    recorded_by_user_id: str | None = None
    recorded_at: datetime | None = None


class VenueShareIn(InputModel):
    """Grant (or update) access: exactly one of ``org_id`` / ``org_slug``."""

    org_id: Annotated[str, StringConstraints(min_length=1, max_length=32)] | None = None
    org_slug: Annotated[str, StringConstraints(min_length=1, max_length=80)] | None = None
    permission: VenueSharePermission = VenueSharePermission.view

    @model_validator(mode="after")
    def _one_target(self) -> VenueShareIn:
        if bool(self.org_id) == bool(self.org_slug):
            raise ValueError("provide exactly one of org_id or org_slug")
        return self


class VenueShareOut(BaseModel):
    """A grant of a venue to another organization. Active while ``revoked_at`` is null."""

    id: str
    venue_id: str
    org: OrgBrief
    permission: VenueSharePermission
    active: bool
    granted_by: str | None = None
    granted_by_name: str | None = None
    created_at: datetime
    updated_at: datetime
    revoked_at: datetime | None = None


class SharedAccessOut(BaseModel):
    """How the caller's organization reaches a venue it does not own."""

    share_id: str
    permission: VenueSharePermission
    granted_at: datetime


class VenueSummaryOut(BaseModel):
    """Venue row of the library list."""

    id: str
    name: str
    address: str | None = None
    city: str | None = None
    venue_type: VenueType
    capacity: int | None = None
    dimensions: VenueDimensions
    is_official: bool
    visibility: Visibility
    frame_source: FrameSource
    owner_org: OrgBrief
    owner_org_name: str
    access_level: AccessLevel
    share: SharedAccessOut | None = Field(default=None, description="Set when the venue is shared with you")
    photo_count: int
    cover_thumb_url: str | None = None
    markers_count: int
    has_twin: bool
    created_at: datetime
    updated_at: datetime


class VenueOut(VenueSummaryOut):
    """Venue detail."""

    notes: VenueNotes
    frame_meta: dict[str, Any] = Field(default_factory=dict)
    photo_counts: dict[str, int] = Field(description="Visible photos per shot type")
    primary_marker_id: str | None = None
    alignment_points_count: int
    photo_rights: PhotoRightsOut
    shares: list[VenueShareOut] | None = Field(
        default=None, description="Active shares (owner organization only)"
    )
    created_by: str | None = None


# =============================================================================================
# photos (DV-FR-01/03)
# =============================================================================================
class PrivacySummary(BaseModel):
    """People masking result (§4.4) – people were blurred before the photo was stored."""

    faces: int = 0
    persons: int = 0
    masked: bool = False
    method: str | None = None


class CameraOut(BaseModel):
    """§4.5 single-view camera model of the photo."""

    model_config = ConfigDict(extra="allow")

    f35_mm: float
    horizon_v: float
    camera_height_m: float
    roll_deg: float
    calibrated: bool
    source: str


class PhotoOut(BaseModel):
    """A privacy-masked venue photo."""

    id: str
    venue_id: str
    org_id: str = Field(description="Uploader organization")
    uploaded_by: str | None = None
    own: bool = Field(description="Uploaded by your organization")
    shot_type: ShotType
    area_label: str | None = None
    width: int
    height: int
    image_url: str
    thumb_url: str | None = None
    camera: CameraOut
    privacy: PrivacySummary
    analysis_status: AnalysisStatus
    analysis_error: str | None = None
    sort_order: int
    zones_count: int
    created_at: datetime
    updated_at: datetime


class PhotoUploadOut(PhotoOut):
    """Upload response: the photo plus the ``photo.analyze`` job."""

    job_id: str | None = None


class PhotoUpdate(InputModel):
    shot_type: ShotType | None = None
    area_label: OptStr120 = None
    sort_order: int | None = Field(default=None, ge=0, le=1_000_000)


# =============================================================================================
# markers (DV-FR-100/102)
# =============================================================================================
class MarkerCreate(InputModel):
    """``POST /venues/{id}/markers``. Without ``position``/``rotation`` the default pose of ``mount`` is used
    (wall/stand: ``[0, height_m, 0]`` identity; floor: ``[0, 0, 0]`` rotated −90° about X)."""

    code: int | None = Field(default=None, ge=0, le=999, description="Auto-assigned (next free) when omitted")
    kind: MarkerKind = MarkerKind.qr
    size_m: float = Field(default=0.20, ge=0.08, le=1.0, description="Printed code edge length (m)")
    position: Vec3 | None = None
    rotation: Quat | None = None
    mount: MarkerMount = MarkerMount.wall
    height_m: float | None = Field(default=None, ge=0, le=20, description="Centre height for the default pose")
    label: OptStr120 = None
    is_primary: bool | None = Field(default=None, description="The first marker of a venue is always primary")


class MarkerUpdate(InputModel):
    code: int | None = Field(default=None, ge=0, le=999)
    kind: MarkerKind | None = None
    size_m: float | None = Field(default=None, ge=0.08, le=1.0)
    position: Vec3 | None = None
    rotation: Quat | None = None
    mount: MarkerMount | None = None
    height_m: float | None = Field(default=None, ge=0, le=20)
    label: OptStr120 = None
    is_primary: bool | None = None


class MarkerOut(BaseModel):
    """Marker pose in the venue frame (§5.1) and its printable poster."""

    id: str
    venue_id: str
    code: int
    kind: MarkerKind
    dictionary: str
    size_m: float = Field(description="Edge length of the printed code (QR symbol / ArUco square)")
    target_size_m: float = Field(description="Edge length of the whole poster (1.6 × size_m), the image target")
    position: list[float]
    rotation: list[float] = Field(description="Unit quaternion [x, y, z, w]")
    mount: MarkerMount
    label: str | None = None
    is_primary: bool
    poster_url: str | None = Field(default=None, description="Signed URL of the square poster PNG")
    pdf_filename: str = Field(description="Suggested file name for GET …/print")
    ar_url: str = Field(description="URL encoded in the QR code")
    created_at: datetime
    updated_at: datetime


# =============================================================================================
# alignment points & frame (DV-FR-100/102)
# =============================================================================================
class AlignmentPointIn(InputModel):
    label: Label
    position: Vec3
    description: OptStr2000 = None


class AlignmentPointUpdate(InputModel):
    label: Label | None = None
    position: Vec3 | None = None
    description: OptStr2000 = None


class WarningOut(BaseModel):
    code: str
    message: str
    params: dict[str, Any] = Field(default_factory=dict)


class AlignmentPointOut(BaseModel):
    id: str
    venue_id: str
    label: str
    position: list[float]
    description: str | None = None
    warnings: list[WarningOut] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class FrameIn(InputModel):
    """``PUT /venues/{id}/frame``."""

    frame_source: FrameSource
    frame_meta: dict[str, Any] = Field(default_factory=dict)

    @field_validator("frame_meta")
    @classmethod
    def _meta_size(cls, value: dict[str, Any]) -> dict[str, Any]:
        try:
            encoded = json.dumps(value, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError("frame_meta must be JSON") from exc
        if len(encoded.encode("utf-8")) > MAX_FRAME_META_BYTES:
            raise ValueError(f"frame_meta is larger than {MAX_FRAME_META_BYTES} bytes")
        return value


class FrameOut(BaseModel):
    venue_id: str
    frame_source: FrameSource
    frame_meta: dict[str, Any]
    primary_marker_id: str | None = None
    twin_id: str | None = None


# =============================================================================================
# twin (DV-FR-04/95)
# =============================================================================================
IDENTITY_4X4: tuple[float, ...] = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)


class TwinMetadataIn(BaseModel):
    """Metadata JSON sent with the GLB (multipart field ``metadata``).

    ``to_venue`` (row-major 4×4) maps the twin – after unit scaling to meters and up-axis conversion to +Y up –
    into the venue frame (§5.1).
    """

    model_config = ConfigDict(extra="forbid")

    units: Literal["m", "cm", "mm"] = "m"
    up_axis: Literal["Y", "Z"] = "Y"
    to_venue: list[float] = Field(default_factory=lambda: list(IDENTITY_4X4), min_length=16, max_length=16)
    source: Literal["prd2_import", "upload"] = "upload"

    @field_validator("to_venue")
    @classmethod
    def _affine(cls, value: list[float]) -> list[float]:
        if any(not math.isfinite(float(v)) for v in value):
            raise ValueError("to_venue must contain finite numbers")
        m = [float(v) for v in value]
        if any(abs(a - b) > 1e-6 for a, b in zip(m[12:], (0.0, 0.0, 0.0, 1.0), strict=True)):
            raise ValueError("to_venue must be an affine transform (last row 0, 0, 0, 1)")
        det = (
            m[0] * (m[5] * m[10] - m[6] * m[9])
            - m[1] * (m[4] * m[10] - m[6] * m[8])
            + m[2] * (m[4] * m[9] - m[5] * m[8])
        )
        if abs(det) < 1e-9:
            raise ValueError("to_venue must be invertible")
        return m


class TwinBounds(BaseModel):
    min: list[float]
    max: list[float]
    size: list[float]


class TwinMetadataOut(BaseModel):
    units: Literal["m", "cm", "mm"]
    up_axis: Literal["Y", "Z"]
    to_venue: list[float]
    bounds: TwinBounds | None = Field(default=None, description="Axis-aligned bounds in the venue frame (m)")
    model_bounds: TwinBounds | None = Field(default=None, description="Bounds in the file's own units")


class TwinOut(BaseModel):
    id: str
    venue_id: str
    glb_url: str
    metadata: TwinMetadataOut
    source: Literal["prd2_import", "upload"]
    status: Literal["ready", "processing", "failed"]
    size_bytes: int | None = None
    read_only: bool = Field(description="True for organizations that do not own the venue")
    created_at: datetime
    updated_at: datetime


__all__ = [
    "IDENTITY_4X4",
    "MAX_FRAME_META_BYTES",
    "AccessLevel",
    "AlignmentPointIn",
    "AlignmentPointOut",
    "AlignmentPointUpdate",
    "CameraOut",
    "FrameIn",
    "FrameOut",
    "MarkerCreate",
    "MarkerOut",
    "MarkerUpdate",
    "PhotoOut",
    "PhotoRightsIn",
    "PhotoRightsOut",
    "PhotoUpdate",
    "PhotoUploadOut",
    "PrivacySummary",
    "SharedAccessOut",
    "ShotListOut",
    "ShotOut",
    "TwinBounds",
    "TwinMetadataIn",
    "TwinMetadataOut",
    "TwinOut",
    "VenueCreate",
    "VenueDimensions",
    "VenueNotes",
    "VenueNotesPatch",
    "VenueOut",
    "VenueShareIn",
    "VenueShareOut",
    "VenueSummaryOut",
    "VenueUpdate",
    "WarningOut",
]

