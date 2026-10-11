"""Preview pipeline API models (B5, ARCHITECTURE §3 "B5 Previews").

Images are exposed through signed URLs only — the unlabeled ``clean_key`` of a ``GeneratedImage`` is never
part of any response.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.core.enums import ElementType, JobStatus
from app.schemas.common import HexColor, InputModel, JobOut

__all__ = [
    "DetailCropOut",
    "ElementIn",
    "FidelityItemOut",
    "FidelityOut",
    "GeneratedImageOut",
    "GenerationErrorOut",
    "GenerationOut",
    "MAX_REGION_MASK_BYTES",
    "PreviewCreate",
    "PreviewCreateOut",
    "PreviewRatingOut",
    "PromptsOut",
    "RatingIn",
    "RatingSummaryOut",
    "RecolorIn",
    "RecolorItemIn",
    "RecolorOut",
    "ReferenceOut",
    "RegionIn",
    "RegionOut",
    "StructureOut",
    "ZoomIn",
]

#: Decoded size limit of a brushed region mask (4 MB).
MAX_REGION_MASK_BYTES = 4 * 1024 * 1024
_MAX_MASK_B64_CHARS = MAX_REGION_MASK_BYTES * 4 // 3 + 4096  # base64 overhead + optional data: URL prefix

Id = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")]
GenerationModeIn = Literal["catalog", "inspiration", "region_edit"]


# ---------------------------------------------------------------------------------------------
# requests
# ---------------------------------------------------------------------------------------------
class ElementIn(BaseModel):
    """One decor element (§4.8): ``{element, params, catalog_item_ids, notes}``."""

    model_config = ConfigDict(extra="forbid")

    element: ElementType
    params: dict[str, Any] = Field(default_factory=dict)
    catalog_item_ids: list[Id] = Field(default_factory=list, max_length=20)
    notes: str = Field(default="", max_length=1000)


class RegionIn(InputModel):
    """Brushed region (binary PNG, white = selected, photo size) **or** a zone, plus the instruction."""

    mask_png_b64: str | None = Field(
        default=None,
        max_length=_MAX_MASK_B64_CHARS,
        description="Grayscale PNG (white = region) at the photo's size (same aspect accepted), base64, ≤ 4 MB.",
    )
    zone_id: Id | None = None
    instruction: str = Field(min_length=1, max_length=500, description='e.g. "add a red rose arch here"')

    @field_validator("instruction")
    @classmethod
    def _instruction(cls, value: str) -> str:
        text = " ".join(value.split())
        if not text:
            raise ValueError("instruction must not be empty")
        return text

    @model_validator(mode="after")
    def _one_source(self) -> RegionIn:
        if bool(self.mask_png_b64) == bool(self.zone_id):
            raise ValueError("give exactly one of mask_png_b64 or zone_id")
        return self


class PreviewCreate(InputModel):
    """``POST /previews``. ``mode`` defaults to ``region_edit`` when a region is given, else to the
    organization's ``preview_default_mode``."""

    photo_id: Id
    scene_id: Id | None = None
    brief_id: Id | None = None
    mode: GenerationModeIn | None = None
    zone_ids: list[Id] | None = Field(default=None, max_length=64)
    elements: dict[str, list[ElementIn]] | None = Field(
        default=None, description="Per-zone element overrides {zone_key: [Element]} (replace the brief's)."
    )
    palette: list[HexColor] | None = Field(default=None, min_length=1, max_length=7)
    region: RegionIn | None = None
    variations: int = Field(default=1, ge=1, le=4)
    seed: int | None = Field(default=None, ge=0, le=2_147_483_647)
    quality: Literal["draft", "final"] = "draft"

    @field_validator("elements")
    @classmethod
    def _elements(cls, value: dict[str, list[ElementIn]] | None) -> dict[str, list[ElementIn]] | None:
        if value is None:
            return value
        if len(value) > 30:
            raise ValueError("at most 30 zones")
        for key, items in value.items():
            if not key.strip() or len(key) > 60:
                raise ValueError("zone keys must be 1-60 characters")
            if len(items) > 30:
                raise ValueError("at most 30 elements per zone")
        return value

    @field_validator("zone_ids")
    @classmethod
    def _zone_ids(cls, value: list[str] | None) -> list[str] | None:
        return list(dict.fromkeys(value)) if value is not None else value


class RecolorItemIn(InputModel):
    zone_id: Id
    hex: HexColor
    strength: float = Field(default=1.0, ge=0.0, le=1.0)


class RecolorIn(InputModel):
    """``POST /photos/{id}/recolor`` (instant recolor, synchronous)."""

    recolors: list[RecolorItemIn] = Field(min_length=1, max_length=20)
    scene_id: Id | None = None


class ZoomIn(InputModel):
    """``POST /images/{id}/zoom``: ``rect = [x, y, w, h]`` normalized to the image (0..1)."""

    rect: list[float] = Field(min_length=4, max_length=4)


class RatingIn(InputModel):
    """Decorator rating ("this is our venue" / "we can build this"); upserted per user."""

    venue_fidelity: bool | None = None
    buildable: bool | None = None
    comment: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _something(self) -> RatingIn:
        if self.venue_fidelity is None and self.buildable is None and not (self.comment or "").strip():
            raise ValueError("give venue_fidelity, buildable or a comment")
        return self


# ---------------------------------------------------------------------------------------------
# responses
# ---------------------------------------------------------------------------------------------
class StructureOut(BaseModel):
    """§5.7 structure check result."""

    model_config = ConfigDict(extra="allow")

    ssim: float | None = None
    edge_f1: float | None = None
    passed: bool | None = None
    attempts: int | None = None
    pasted_back: bool | None = None
    protected_fraction: float | None = None
    note: str | None = None


class FidelityItemOut(BaseModel):
    item_id: str
    name: str | None = None
    category: str | None = None
    score: float


class FidelityOut(BaseModel):
    """Catalog fidelity: similarity of the output at each placement with the item's cut-out (0..1)."""

    items: list[FidelityItemOut] = Field(default_factory=list)
    mean: float | None = None
    method: str | None = None


class RatingSummaryOut(BaseModel):
    count: int = 0
    venue_fidelity_yes: int = 0
    venue_fidelity_no: int = 0
    buildable_yes: int = 0
    buildable_no: int = 0


class PreviewRatingOut(BaseModel):
    id: str
    image_id: str
    user_id: str
    venue_fidelity: bool | None = None
    buildable: bool | None = None
    comment: str | None = None
    created_at: datetime
    updated_at: datetime


class GeneratedImageOut(BaseModel):
    """A labeled preview image (``url`` and ``thumb_url`` are signed; the badge is burned in)."""

    id: str
    generation_id: str | None = None
    photo_id: str
    scene_id: str | None = None
    kind: str = Field(description="preview | recolor | region_edit")
    mode: str = Field(description="catalog | inspiration | region_edit | recolor")
    label: str = Field(description='Burned-in badge text ("AI preview" or "AI preview · Inspiration")')
    is_inspiration: bool = False
    variation_index: int = 0
    seed: int = 0
    url: str
    thumb_url: str | None = None
    width: int
    height: int
    structure: StructureOut = Field(default_factory=StructureOut)
    fidelity: FidelityOut = Field(default_factory=FidelityOut)
    provenance: dict[str, Any] = Field(default_factory=dict)
    label_applied: bool = True
    ratings: RatingSummaryOut = Field(default_factory=RatingSummaryOut)
    my_rating: PreviewRatingOut | None = None
    created_at: datetime


class RegionOut(BaseModel):
    zone_id: str | None = None
    has_mask: bool = False
    instruction: str = ""
    action: str | None = None


class ReferenceOut(BaseModel):
    item_id: str
    variant_id: str | None = None
    name: str = ""
    category: str = ""
    zone: str | None = None
    placed: bool = False
    has_cutout: bool = False


class PromptsOut(BaseModel):
    global_prompt: str = ""
    negative_prompt: str = ""
    zone_prompts: dict[str, str] = Field(default_factory=dict)
    source: str = "template"


class GenerationErrorOut(BaseModel):
    code: str
    message: str
    params: dict[str, Any] | None = None


class GenerationOut(BaseModel):
    """A preview request and its images (``status`` follows the job)."""

    id: str
    photo_id: str
    scene_id: str | None = None
    brief_id: str | None = None
    mode: str
    status: JobStatus
    quality: str = "draft"
    variations: int = 1
    seed: int | None = None
    zone_ids: list[str] = Field(default_factory=list)
    region: RegionOut | None = None
    references: list[ReferenceOut] = Field(default_factory=list)
    prompts: PromptsOut | None = None
    provider: str | None = None
    model: str | None = None
    degraded: bool = False
    timing: dict[str, Any] = Field(default_factory=dict)
    error: GenerationErrorOut | None = None
    job_id: str | None = None
    images: list[GeneratedImageOut] = Field(default_factory=list)
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime


class PreviewCreateOut(BaseModel):
    generation: GenerationOut
    job: JobOut


class RecolorOut(BaseModel):
    generation_id: str
    image: GeneratedImageOut
    elapsed_ms: float


class DetailCropOut(BaseModel):
    """2× upscaled, labeled detail crop."""

    id: str
    image_id: str
    rect: list[float]
    scale: int
    url: str
    width: int
    height: int
    cached: bool = False
    created_at: datetime
