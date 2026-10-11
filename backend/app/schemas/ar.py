"""API schemas of package B9 (AR packages, assist, offline manifests, captures, pilot metrics).

The AR package follows ARCHITECTURE §4.17 (fields beyond the contract are additions: ``options[].status``,
``markers[].target_size_m``/``mount``, ``alignment_points[].description``, ``items[].anchor``/``quantity``,
``real_size.source``, ``lighting_preset``). The live-sync WebSocket messages are documented in
``app/services/ar/live.py`` (ARCHITECTURE §5.9).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import APIModel, InputModel, LocaleStr


# ---------------------------------------------------------------------------------------------
# AR package (§4.17)
# ---------------------------------------------------------------------------------------------
class ArSceneOut(BaseModel):
    id: str
    label: str
    name: str
    status: str
    revision: int
    event_id: str


class ArOptionOut(BaseModel):
    """Another option of the event the caller may switch to (DV-FR-105)."""

    id: str
    label: str
    name: str
    status: str


class ArVenueOut(BaseModel):
    id: str
    name: str
    frame_source: str
    dimensions: dict[str, Any] = Field(default_factory=dict)
    frame_meta: dict[str, Any] = Field(default_factory=dict)


class ArTwinOut(BaseModel):
    glb_url: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class ArMarkerOut(BaseModel):
    id: str
    code: int
    kind: str
    dictionary: str
    size_m: float = Field(description="Printed marker size (m)")
    target_size_m: float = Field(description="Tracked image target (poster incl. border) = 1.6 × size_m")
    position: list[float]
    rotation: list[float]
    mount: str
    label: str | None = None
    is_primary: bool
    image_url: str | None = Field(default=None, description="Signed URL of the printable poster image")


class ArAlignmentPointOut(BaseModel):
    id: str
    label: str
    position: list[float]
    description: str | None = None


class RealSizeOut(BaseModel):
    width_m: float
    height_m: float
    depth_m: float
    source: Literal["asset", "item", "default"] = "default"


class ArItemOut(BaseModel):
    """A placed item in venue coordinates (base centre, quaternion, scale × real size)."""

    id: str
    catalog_item_id: str
    variant_id: str | None = None
    name: str
    category: str
    position: list[float]
    rotation: list[float]
    scale: list[float]
    real_size: RealSizeOut
    glb_url: str | None = None
    usdz_url: str | None = None
    cutout_url: str | None = None
    color_hex: str | None = None
    locked: bool = False
    anchor: str | None = None
    quantity: int = 1


class LightingPresetOut(BaseModel):
    ambient: float
    sun: float
    color: str
    uplight_hex: str | None = None


class ArLightingPresetsOut(BaseModel):
    day: LightingPresetOut
    evening: LightingPresetOut


class ArPackageOut(BaseModel):
    """Everything an AR / 3D viewer needs for one scene (ARCHITECTURE §4.17)."""

    scene: ArSceneOut
    options: list[ArOptionOut]
    venue: ArVenueOut
    twin: ArTwinOut | None = None
    markers: list[ArMarkerOut]
    alignment_points: list[ArAlignmentPointOut]
    items: list[ArItemOut]
    lighting_presets: ArLightingPresetsOut
    lighting_preset: Literal["day", "evening"] = "evening"
    can_edit: bool
    ws_path: str


# ---------------------------------------------------------------------------------------------
# placement assist
# ---------------------------------------------------------------------------------------------
class AssistIn(InputModel):
    """``POST /scenes/{id}/assist``: a typed or transcribed request."""

    text: str = Field(min_length=1, max_length=500, examples=["two flower stands at the start of the aisle"])
    locale: LocaleStr | None = Field(default=None, description="Language of the explanation (default: user's)")

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text must not be blank")
        return value.strip()


class ProposedItemOut(BaseModel):
    """Validated placement of an ``item.add`` proposal (send it as the op's ``item``)."""

    id: str = Field(description="Pre-generated item id: applying the same proposal twice is rejected")
    catalog_item_id: str
    variant_id: str | None = None
    space: Literal["venue3d"] = "venue3d"
    position: list[float]
    rotation: list[float]
    scale: list[float]
    anchor: str | None = None
    quantity: int = 1
    locked: bool = False
    notes: str | None = None


class ProposedPatchOut(BaseModel):
    position: list[float] | None = None
    rotation: list[float] | None = None


class ProposedOpOut(BaseModel):
    """A proposed (not applied) change. ``item.*`` ops can be sent unchanged over the live-sync socket;
    ``lighting.set`` switches the viewer's lighting preset."""

    op: Literal["item.add", "item.update", "item.remove", "lighting.set"]
    op_id: str
    item: ProposedItemOut | None = None
    item_id: str | None = None
    patch: ProposedPatchOut | None = None
    preset: Literal["day", "evening"] | None = None
    name: str | None = Field(default=None, description="Catalog item name (display)")
    category: str | None = None
    summary: str = Field(description="Localized description of the change")


class AssistWarningOut(BaseModel):
    code: str
    message: str


class AssistOut(BaseModel):
    scene_id: str
    revision: int = Field(description="Scene revision the proposals were computed against")
    ops: list[ProposedOpOut]
    explanation: str
    source: Literal["gemini", "rules"]
    model: str | None = None
    warnings: list[AssistWarningOut] = Field(default_factory=list)


# ---------------------------------------------------------------------------------------------
# offline manifest
# ---------------------------------------------------------------------------------------------
class ManifestUrlOut(BaseModel):
    url: str
    kind: Literal["ar_package", "glb", "usdz", "cutout", "marker_image", "twin"]
    bytes: int | None = None
    scene_id: str | None = None


class OfflineManifestOut(BaseModel):
    scene_id: str
    revision: int
    generated_at: datetime
    expires_at: datetime = Field(description="Earliest expiry of the signed URLs (≈ 24 h)")
    urls: list[ManifestUrlOut]
    total_bytes: int


# ---------------------------------------------------------------------------------------------
# captures
# ---------------------------------------------------------------------------------------------
class CapturePrivacyOut(BaseModel):
    faces: int
    persons: int


class CaptureOut(APIModel):
    id: str
    scene_id: str
    kind: Literal["ar_screenshot", "3d_screenshot"]
    url: str
    created_at: datetime
    created_by: str | None = None
    privacy: CapturePrivacyOut | None = Field(
        default=None, description="People masked in this upload (only in the upload response)"
    )


# ---------------------------------------------------------------------------------------------
# pilot metrics
# ---------------------------------------------------------------------------------------------
class MetricTargetOut(BaseModel):
    label: str = Field(description="PRD target, e.g. ≤20 s")
    comparison: Literal["<=", ">=", "change<=", "change>=", "within"]
    value: float
    unit: str


class PreviewSpeedOut(BaseModel):
    p50_s: float | None = None
    p90_s: float | None = None
    count: int
    target: MetricTargetOut
    met: bool | None = None


class RatingRateOut(BaseModel):
    rate_pct: float | None = None
    positive: int
    rated: int
    target: MetricTargetOut
    met: bool | None = None


class RevisionsOut(BaseModel):
    booked_events: int
    change_request_rounds: int
    total_versions: int
    rounds_per_booked_event: float | None = None
    versions_per_booked_event: float | None = None
    previous_rounds_per_booked_event: float | None = None
    change_pct: float | None = None
    target: MetricTargetOut
    met: bool | None = None


class ProposalTimeOut(BaseModel):
    median_hours: float | None = None
    count: int
    target: MetricTargetOut
    met: bool | None = None


class ConversionOut(BaseModel):
    events_with_sent_quote: int
    converted: int
    rate_pct: float | None = None
    previous_rate_pct: float | None = None
    change_pct: float | None = None
    target: MetricTargetOut
    met: bool | None = None


class BomAccuracyOut(BaseModel):
    lines: int
    within_tolerance: int
    rate_pct: float | None = None
    mean_abs_deviation_pct: float | None = None
    tolerance_pct: float
    target: MetricTargetOut
    met: bool | None = None


class PilotCountsOut(BaseModel):
    events: int
    previews: int
    share_views: int
    votes: int
    comments: int


class MetricsPeriodOut(BaseModel):
    from_: date | None = Field(default=None, alias="from", serialization_alias="from")
    to: date | None = None
    previous_from: date | None = None
    previous_to: date | None = None

    model_config = {"populate_by_name": True}


class PilotMetricsOut(BaseModel):
    """PRD goal metrics of the organization with their targets."""

    period: MetricsPeriodOut
    generated_at: datetime
    preview_speed: PreviewSpeedOut
    venue_fidelity: RatingRateOut
    buildable: RatingRateOut
    revisions: RevisionsOut
    time_to_first_proposal: ProposalTimeOut
    conversion: ConversionOut
    bom_accuracy: BomAccuracyOut
    counts: PilotCountsOut


__all__ = [
    "ArAlignmentPointOut",
    "ArItemOut",
    "ArLightingPresetsOut",
    "ArMarkerOut",
    "ArOptionOut",
    "ArPackageOut",
    "ArSceneOut",
    "ArTwinOut",
    "ArVenueOut",
    "AssistIn",
    "AssistOut",
    "AssistWarningOut",
    "BomAccuracyOut",
    "CaptureOut",
    "CapturePrivacyOut",
    "ConversionOut",
    "LightingPresetOut",
    "ManifestUrlOut",
    "MetricTargetOut",
    "MetricsPeriodOut",
    "OfflineManifestOut",
    "PilotCountsOut",
    "PilotMetricsOut",
    "PreviewSpeedOut",
    "ProposalTimeOut",
    "ProposedItemOut",
    "ProposedOpOut",
    "ProposedPatchOut",
    "RatingRateOut",
    "RealSizeOut",
    "RevisionsOut",
]
