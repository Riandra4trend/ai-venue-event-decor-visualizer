"""Documented constants and defaults of the B8 algorithms (ARCHITECTURE §5.4, DV-FR-60/62).

Defaults are only used when a measurement is missing; every BOM that relies on one carries a warning that
says which default was used, so the ±10 % accuracy goal can be audited.
"""

from __future__ import annotations

from typing import Final

#: per_arrangement_stems: stems per arrangement by ``quantity_params.size``.
STEMS_PER_ARRANGEMENT: Final[dict[str, int]] = {"S": 15, "M": 30, "L": 60}
DEFAULT_ARRANGEMENT_SIZE: Final = "M"
#: per_arrangement_stems: density multiplier (brief / scene measurements).
DENSITY_MULTIPLIER: Final[dict[str, str]] = {"low": "0.7", "medium": "1.0", "high": "1.4"}
DEFAULT_DENSITY: Final = "medium"
DENSITY_ORDER: Final[tuple[str, ...]] = ("low", "medium", "high")

#: per_meter_aisle: ``ceil_to_0.5(aisle_length_m + allowance_m)``.
DEFAULT_AISLE_ALLOWANCE_M: Final = "1.0"
#: per_m2_ceiling: meters of fabric per m² of ceiling, rounded up to 0.5 m.
DEFAULT_CEILING_FACTOR_M_PER_M2: Final = "1.6"
#: Step used to round fabric / runner lengths up.
LENGTH_STEP_M: Final = "0.5"

#: Used when no aisle measurement exists (scene measurement, aisle zone of a venue photo).
DEFAULT_AISLE_LENGTH_M: Final = 12.0
#: Ceiling area estimate per guest when neither the scene, a ceiling zone nor the venue gives one
#: (banquet seating needs ≈ 1.5 m² of floor per guest).
CEILING_M2_PER_GUEST: Final = 1.5
#: Last-resort ceiling area (no guests, no measurements).
DEFAULT_CEILING_AREA_M2: Final = 100.0

#: Zone measurements below this confidence are flagged in the BOM warnings.
LOW_CONFIDENCE: Final = 0.35

#: Units counted in whole pieces (computed quantities are rounded up).
DISCRETE_UNITS: Final[frozenset[str]] = frozenset({"pcs", "set", "stem"})

#: Event statuses whose BOMs reserve inventory (DV-FR-64).
RESERVING_EVENT_STATUSES: Final[tuple[str, ...]] = ("approved", "booked")

#: Forward pipeline of event statuses (quote "sent" → proposal_sent, "accepted" → booked).
EVENT_PIPELINE: Final[tuple[str, ...]] = ("lead", "concept", "proposal_sent", "approved", "booked", "completed")
CLOSED_EVENT_STATUSES: Final[tuple[str, ...]] = ("cancelled", "lost")

#: Quote status transitions (``expired`` is derived from ``valid_until`` for sent quotes).
QUOTE_TRANSITIONS: Final[dict[str, tuple[str, ...]]] = {
    "draft": ("sent",),
    "sent": ("accepted", "rejected"),
    "accepted": (),
    "rejected": (),
}

MAX_DISCOUNTS: Final = 20
MAX_FEES: Final = 20

#: Proposal text limits (characters per section).
PROPOSAL_SECTION_LIMITS: Final[dict[str, int]] = {"intro": 700, "concept": 1600, "closing": 700}
#: Images embedded in PDFs are downscaled to this long side (keeps the PDF small).
PDF_IMAGE_MAX_SIDE: Final = 1400
PDF_THUMB_MAX_SIDE: Final = 640

#: Checklist confirmation photos are stored at most this large.
CHECKLIST_PHOTO_MAX_SIDE: Final = 1600

__all__ = [
    "CEILING_M2_PER_GUEST",
    "CHECKLIST_PHOTO_MAX_SIDE",
    "CLOSED_EVENT_STATUSES",
    "DEFAULT_AISLE_ALLOWANCE_M",
    "DEFAULT_AISLE_LENGTH_M",
    "DEFAULT_ARRANGEMENT_SIZE",
    "DEFAULT_CEILING_AREA_M2",
    "DEFAULT_CEILING_FACTOR_M_PER_M2",
    "DEFAULT_DENSITY",
    "DENSITY_MULTIPLIER",
    "DENSITY_ORDER",
    "DISCRETE_UNITS",
    "EVENT_PIPELINE",
    "LENGTH_STEP_M",
    "LOW_CONFIDENCE",
    "MAX_DISCOUNTS",
    "MAX_FEES",
    "PDF_IMAGE_MAX_SIDE",
    "PDF_THUMB_MAX_SIDE",
    "PROPOSAL_SECTION_LIMITS",
    "QUOTE_TRANSITIONS",
    "RESERVING_EVENT_STATUSES",
    "STEMS_PER_ARRANGEMENT",
]
