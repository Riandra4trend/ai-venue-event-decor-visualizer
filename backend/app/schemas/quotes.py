"""B8 API schemas: bill of materials, availability, quotes, proposals, setup guide & checklist.

All money fields are integer IDR. Quantities are floats with at most 2 decimals. Responses expose signed
URLs (``*_url``), never storage keys.
"""

from __future__ import annotations

import math
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.core.enums import ChecklistStatus, PricingMode, Unit
from app.schemas.common import I18nText, InputModel, JobOut, LocaleStr

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
MAX_MONEY = 1_000_000_000_000_000  # 1e15 IDR — far above any event; guards BigInteger overflow
MAX_QUANTITY = 1_000_000.0


def _finite(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError("must be a finite number")
    return value


# ---------------------------------------------------------------------------------------------
# bill of materials
# ---------------------------------------------------------------------------------------------
class BomCreate(InputModel):
    """``POST /events/{id}/bom``. Without ``scene_id`` the event's approved option is used."""

    scene_id: str | None = Field(default=None, max_length=64)


class BomLineUpdate(InputModel):
    """Override a line quantity; the reason is required (audited, kept for the ±10 % accuracy review)."""

    quantity: float = Field(ge=0, le=MAX_QUANTITY)
    override_reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]

    @field_validator("quantity")
    @classmethod
    def _finite_quantity(cls, value: float) -> float:
        return _finite(value)


class BomManualLineCreate(InputModel):
    """A line that is not computed from the design (transport, labour, an item outside the catalog …)."""

    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    unit: Unit = Unit.pcs
    quantity: float = Field(gt=0, le=MAX_QUANTITY)
    unit_price: int = Field(ge=0, le=MAX_MONEY)
    area_label: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None = None
    pricing_mode: PricingMode | None = None

    @field_validator("quantity")
    @classmethod
    def _finite_quantity(cls, value: float) -> float:
        return _finite(value)


class BomInputs(BaseModel):
    """§5.4 inputs with the source of every value."""

    model_config = ConfigDict(extra="allow")

    guest_count: int = 0
    seats_per_table: int = 10
    tables: int = 0
    tables_source: Literal["override", "layout", "guests"] = "guests"
    chair_buffer_pct: float = 0
    chairs: int = 0
    aisle_length_m: float = 0
    aisle_length_source: Literal["scene", "zone", "default"] = "default"
    aisle_length_confidence: float | None = None
    ceiling_area_m2: float = 0
    ceiling_area_source: Literal["scene", "zone", "venue", "guests", "default"] = "default"
    ceiling_area_confidence: float | None = None
    density: Literal["low", "medium", "high"] = "medium"
    density_source: Literal["scene", "brief", "default"] = "default"
    scene_revision: int = 0
    brief_id: str | None = None
    theme_id: str | None = None
    computed_at: str | None = None


class BomWarningOut(BaseModel):
    code: str
    message: str = Field(description="Localized message (request locale)")
    params: dict[str, Any] = Field(default_factory=dict)
    item_id: str | None = None


class BomBasisOut(BaseModel):
    """How a quantity was computed (``inputs`` + bilingual ``formula``)."""

    model_config = ConfigDict(extra="allow")

    source: str | None = None
    rule: str | None = None
    inputs: dict[str, Any] = Field(default_factory=dict)
    formula: I18nText = Field(default_factory=I18nText)
    placement_ids: list[str] = Field(default_factory=list)


class BomLineOut(BaseModel):
    id: str
    bom_id: str
    catalog_item_id: str | None = None
    variant_id: str | None = None
    description: str
    area_label: str | None = None
    area_name: str = Field(description="Localized area name")
    unit: str
    unit_name: str = Field(description="Localized unit")
    quantity: float
    computed_quantity: float
    is_overridden: bool
    quantity_rule: str | None = None
    basis: BomBasisOut
    formula: str = Field(description="Localized formula (request locale)")
    unit_price: int
    pricing_mode: str | None = None
    line_total: int
    override_reason: str | None = None
    is_manual: bool
    stock_qty_snapshot: int | None = None
    stock_warning: bool
    image_url: str | None = None
    sort_order: int


class BomAreaOut(BaseModel):
    area_label: str | None = None
    area_name: str
    line_ids: list[str]
    subtotal: int


class BomSummaryOut(BaseModel):
    id: str
    event_id: str
    scene_id: str
    scene_label: str | None = None
    scene_name: str | None = None
    scene_version_number: int
    status: Literal["draft", "final"]
    line_count: int
    subtotal: int
    stock_warning_count: int
    warning_count: int
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime


class BomOut(BomSummaryOut):
    inputs: BomInputs
    warnings: list[BomWarningOut]
    lines: list[BomLineOut]
    areas: list[BomAreaOut]


# ---------------------------------------------------------------------------------------------
# availability (DV-FR-64)
# ---------------------------------------------------------------------------------------------
class ReservationOut(BaseModel):
    event_id: str
    event_name: str
    event_date: date
    event_status: str
    bom_id: str
    bom_status: str
    variant_id: str | None = None
    quantity: float


class VariantAvailabilityOut(BaseModel):
    variant_id: str
    name: str
    stock_qty: int | None = None
    unlimited: bool
    reserved: float
    available: float | None = None
    conflict: bool
    reservations: list[ReservationOut]


class ItemAvailabilityOut(BaseModel):
    item_id: str
    item_name: str
    unit: str
    date: date
    stock_qty: int | None = Field(default=None, description="Item stock pool (variants without own stock share it)")
    unlimited: bool
    reserved: float
    available: float | None = None
    conflict: bool
    reservations: list[ReservationOut]
    variants: list[VariantAvailabilityOut]


class EventAvailabilityLineOut(BaseModel):
    catalog_item_id: str
    variant_id: str | None = Field(default=None, description="Set when the variant has its own stock")
    name: str
    unit: str
    required: float = Field(description="Quantity this event needs (all its BOM lines of this stock pool)")
    stock_qty: int | None = None
    unlimited: bool
    reserved: float = Field(description="Reserved by other approved/booked events on the same date")
    available: float | None = None
    shortfall: float
    conflict: bool
    bom_line_ids: list[str]
    reservations: list[ReservationOut]


class EventAvailabilityOut(BaseModel):
    event_id: str
    date: date
    has_bom: bool
    bom_id: str | None = None
    bom_status: str | None = None
    conflict_count: int
    lines: list[EventAvailabilityLineOut]


# ---------------------------------------------------------------------------------------------
# quotes
# ---------------------------------------------------------------------------------------------
class QuoteDiscountIn(InputModel):
    """``pct``: percent 0–100 of the running amount; ``fixed``: whole IDR."""

    label: Label
    type: Literal["pct", "fixed"]
    value: float = Field(ge=0)

    @model_validator(mode="after")
    def _check(self) -> QuoteDiscountIn:
        _finite(self.value)
        if self.type == "pct" and self.value > 100:
            raise ValueError("a percentage discount must be between 0 and 100")
        if self.type == "fixed":
            if self.value != int(self.value):
                raise ValueError("a fixed discount must be a whole IDR amount")
            if self.value > MAX_MONEY:
                raise ValueError("discount too large")
        return self


class QuoteFeeIn(InputModel):
    label: Label
    amount: int = Field(ge=0, le=MAX_MONEY)


class QuoteCreate(InputModel):
    bom_id: str = Field(min_length=1, max_length=64)
    package_id: str | None = Field(default=None, max_length=64)
    discounts: list[QuoteDiscountIn] = Field(default_factory=list, max_length=20)
    fees: list[QuoteFeeIn] = Field(default_factory=list, max_length=20)
    tax_rate_bp: int | None = Field(default=None, ge=0, le=10000, description="Default: organization tax rate")
    deposit_pct: float | None = Field(default=None, ge=0, le=100, description="Default: organization setting")
    valid_days: int | None = Field(default=None, ge=1, le=365, description="Default: organization setting")
    notes: Annotated[str, StringConstraints(max_length=5000)] | None = None


class QuoteUpdate(InputModel):
    """Draft quotes only; every amount is recomputed. ``package_id: null`` removes the package."""

    bom_id: str | None = Field(default=None, min_length=1, max_length=64)
    package_id: str | None = Field(default=None, max_length=64)
    discounts: list[QuoteDiscountIn] | None = Field(default=None, max_length=20)
    fees: list[QuoteFeeIn] | None = Field(default=None, max_length=20)
    tax_rate_bp: int | None = Field(default=None, ge=0, le=10000)
    deposit_pct: float | None = Field(default=None, ge=0, le=100)
    valid_days: int | None = Field(default=None, ge=1, le=365)
    notes: Annotated[str, StringConstraints(max_length=5000)] | None = None


class QuoteStatusIn(InputModel):
    """``draft → sent → accepted | rejected`` (``expired`` is derived from ``valid_until``)."""

    status: Literal["sent", "accepted", "rejected"]


class QuoteDiscountOut(BaseModel):
    label: str
    type: Literal["pct", "fixed"]
    value: float
    amount: int


class QuoteFeeOut(BaseModel):
    label: str
    amount: int


class QuotePackageOut(BaseModel):
    id: str
    name: str
    price: int | None = None
    discount_pct: float | None = None
    matched_total: int
    matched_line_ids: list[str]


class QuoteLineOut(BaseModel):
    bom_line_id: str
    catalog_item_id: str | None = None
    variant_id: str | None = None
    description: str
    area_label: str | None = None
    area_name: str
    unit: str
    unit_name: str
    quantity: float
    unit_price: int
    line_total: int
    pricing_mode: str | None = None
    is_manual: bool
    in_package: bool


class QuoteSummaryOut(BaseModel):
    id: str
    event_id: str
    bom_id: str
    number: str
    status: Literal["draft", "sent", "accepted", "rejected", "expired"] = Field(
        description="Effective status (a sent quote past valid_until is expired)"
    )
    stored_status: Literal["draft", "sent", "accepted", "rejected", "expired"]
    is_expired: bool
    currency: str
    package_id: str | None = None
    subtotal: int
    package_discount: int
    discount_total: int
    fees_total: int
    taxable_base: int
    tax_rate_bp: int
    tax_amount: int
    total: int
    deposit_pct: float
    deposit_amount: int
    valid_until: date | None = None
    share_with_client: bool
    proposal_status: Literal["none", "queued", "ready", "failed"]
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime


class QuoteOut(QuoteSummaryOut):
    discounts: list[QuoteDiscountOut]
    fees: list[QuoteFeeOut]
    notes: str | None = None
    package: QuotePackageOut | None = None
    bom_status: Literal["draft", "final"]
    event_status: str
    lines: list[QuoteLineOut]


# ---------------------------------------------------------------------------------------------
# proposal (DV-FR-61)
# ---------------------------------------------------------------------------------------------
class ProposalRequest(InputModel):
    """``POST /quotes/{id}/proposal`` → job ``quote.proposal``."""

    locale: LocaleStr | None = Field(default=None, description="Proposal language (default: request locale)")
    scene_ids: list[Annotated[str, StringConstraints(min_length=1, max_length=64)]] | None = Field(
        default=None, max_length=6, description="Options to show (default: the approved option)"
    )
    share_with_client: bool = False


class ProposalText(BaseModel):
    intro: str = ""
    concept: str = ""
    closing: str = ""


class ProposalOut(BaseModel):
    quote_id: str
    status: Literal["none", "queued", "ready", "failed"]
    locale: str | None = None
    text: ProposalText | None = None
    source: Literal["gemini", "template", "mixed"] | None = None
    model: str | None = None
    pdf_url: str | None = None
    pdf_download_url: str | None = None
    generated_at: datetime | None = None
    job_id: str | None = None
    scene_ids: list[str] = Field(default_factory=list)
    share_with_client: bool
    error: dict[str, Any] | None = None


class ProposalJobOut(BaseModel):
    job: JobOut
    proposal: ProposalOut


# ---------------------------------------------------------------------------------------------
# setup guide & checklist (DV-FR-63)
# ---------------------------------------------------------------------------------------------
class SetupGuideCreate(InputModel):
    scene_id: str | None = Field(default=None, max_length=64)


class ChecklistUpdate(InputModel):
    status: ChecklistStatus | None = None
    quantity_actual: float | None = Field(default=None, ge=0, le=MAX_QUANTITY)
    notes: Annotated[str, StringConstraints(max_length=2000)] | None = None

    @field_validator("quantity_actual")
    @classmethod
    def _finite_actual(cls, value: float | None) -> float | None:
        return _finite(value) if value is not None else None


class ChecklistProgressOut(BaseModel):
    done: int
    issue: int
    todo: int
    total: int
    percent: int


class ChecklistItemOut(BaseModel):
    id: str
    guide_id: str
    kind: Literal["placement", "material", "task"]
    area_label: str | None = None
    area_name: str
    title: str
    description: str | None = None
    position: I18nText | None = None
    placed_item_id: str | None = None
    bom_line_id: str | None = None
    catalog_item_id: str | None = None
    quantity_planned: float
    quantity_actual: float | None = None
    unit: str
    unit_name: str
    status: ChecklistStatus
    photo_url: str | None = None
    checked_by_user_id: str | None = None
    checked_by_name: str | None = None
    checked_at: datetime | None = None
    notes: str | None = None
    sort_order: int
    updated_at: datetime


class ChecklistUpdateOut(BaseModel):
    item: ChecklistItemOut
    progress: ChecklistProgressOut


class SetupCoordsOut(BaseModel):
    """Venue-frame position (meters) and, with a primary marker, the offset from it."""

    frame: Literal["marker", "venue"]
    x: float
    y: float
    z: float
    right_m: float | None = None
    forward_m: float | None = None
    distance_m: float
    marker_code: int | None = None
    marker_label: str | None = None


class SetupPlacementOut(BaseModel):
    placed_item_id: str
    quantity: int
    space: str
    position: I18nText
    position_text: str
    coords: SetupCoordsOut | None = None
    uv: list[float] | None = None
    notes: str | None = None


class SetupItemOut(BaseModel):
    catalog_item_id: str
    variant_id: str | None = None
    name: str
    category: str | None = None
    quantity: int
    image_url: str | None = None
    placements: list[SetupPlacementOut]
    checklist_item_id: str | None = None


class SetupBomLineOut(BaseModel):
    """BOM line for the crew (no prices)."""

    id: str
    description: str
    quantity: float
    unit: str
    unit_name: str
    checklist_item_id: str | None = None


class SetupPhotoOut(BaseModel):
    photo_id: str
    shot_type: str
    original_url: str | None = None
    thumb_url: str | None = None
    preview_url: str | None = Field(default=None, description="Selected preview (labeled 'AI preview')")
    preview_image_id: str | None = None
    width: int
    height: int


class SetupAreaOut(BaseModel):
    key: str
    area_label: str | None = None
    name: str
    photo: SetupPhotoOut | None = None
    items: list[SetupItemOut]
    bom_lines: list[SetupBomLineOut]
    checklist: list[ChecklistItemOut]
    progress: ChecklistProgressOut


class SetupOriginOut(BaseModel):
    frame: Literal["marker", "twin", "venue"]
    marker_code: int | None = None
    marker_label: str | None = None
    description: I18nText
    description_text: str


class SetupAccuracyOut(BaseModel):
    """Planned vs actual quantities of material lines (PRD goal: within ±10 %)."""

    measured: int
    within_10pct: int
    mean_abs_pct_error: float | None = None


class SetupGuideOut(BaseModel):
    id: str
    event_id: str
    event_name: str
    event_date: date
    venue_name: str | None = None
    scene_id: str
    scene_label: str | None = None
    scene_name: str | None = None
    bom_id: str | None = None
    origin: SetupOriginOut
    areas: list[SetupAreaOut]
    progress: ChecklistProgressOut
    accuracy: SetupAccuracyOut
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime


__all__ = [
    "BomAreaOut",
    "BomBasisOut",
    "BomCreate",
    "BomInputs",
    "BomLineOut",
    "BomLineUpdate",
    "BomManualLineCreate",
    "BomOut",
    "BomSummaryOut",
    "BomWarningOut",
    "ChecklistItemOut",
    "ChecklistProgressOut",
    "ChecklistUpdate",
    "ChecklistUpdateOut",
    "EventAvailabilityLineOut",
    "EventAvailabilityOut",
    "ItemAvailabilityOut",
    "ProposalJobOut",
    "ProposalOut",
    "ProposalRequest",
    "ProposalText",
    "QuoteCreate",
    "QuoteDiscountIn",
    "QuoteDiscountOut",
    "QuoteFeeIn",
    "QuoteFeeOut",
    "QuoteLineOut",
    "QuoteOut",
    "QuotePackageOut",
    "QuoteStatusIn",
    "QuoteSummaryOut",
    "QuoteUpdate",
    "ReservationOut",
    "SetupAccuracyOut",
    "SetupAreaOut",
    "SetupBomLineOut",
    "SetupCoordsOut",
    "SetupGuideCreate",
    "SetupGuideOut",
    "SetupItemOut",
    "SetupOriginOut",
    "SetupPhotoOut",
    "SetupPlacementOut",
    "VariantAvailabilityOut",
]
