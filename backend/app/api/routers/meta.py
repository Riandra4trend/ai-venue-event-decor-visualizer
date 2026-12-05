"""Metadata endpoints: ``GET /meta/enums`` (public) and ``GET /ai/status`` (organization managers).

``/ai/status`` reports the AI provider registry (``app.ai.registry.providers_status()``) and the model
license register (``app.ai.licenses.MODEL_LICENSES``). Both are imported lazily; if the AI package is not
available the lists are empty (the endpoint never fails because of an AI module). It needs ``org.manage``:
provider rows carry reason codes only (``app.ai.registry.REASON_*``), the operator detail is in the log.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, is_dataclass
from typing import Annotated, Any

from fastapi import APIRouter, Depends

from app.core.config import get_settings
from app.core.deps import OrgContext, get_locale, require
from app.core.enums import ALL_ENUMS, ENUM_LABELS
from app.schemas.common import AIStatusOut, EnumsOut, EnumValueOut, I18nText, LicenseOut

log = logging.getLogger(__name__)

router = APIRouter(tags=["meta"])


@router.get("/meta/enums", response_model=EnumsOut)
def get_enums(locale: Annotated[str, Depends(get_locale)]) -> EnumsOut:
    """Every domain enum with English/Indonesian labels (``label`` is in the request locale)."""
    enums: dict[str, list[EnumValueOut]] = {}
    for name, enum_cls in ALL_ENUMS.items():
        labels = ENUM_LABELS.get(name, {})
        values = []
        for member in enum_cls:
            entry = labels.get(member.value) or {"en": member.value, "id": member.value}
            values.append(
                EnumValueOut(
                    value=member.value,
                    label=entry.get(locale) or entry.get("en") or member.value,
                    labels=I18nText(en=entry.get("en", member.value), id=entry.get("id", member.value)),
                )
            )
        enums[name] = values
    return EnumsOut(locale=locale, enums=enums)


def _license_rows() -> list[LicenseOut]:
    try:
        from app.ai.licenses import MODEL_LICENSES  # type: ignore[import-not-found]
    except Exception as exc:  # AI package not installed / broken: degrade gracefully
        log.warning("license register unavailable: %s", type(exc).__name__)
        return []
    rows: list[LicenseOut] = []
    try:
        for model_id, entry in dict(MODEL_LICENSES).items():
            if is_dataclass(entry) and not isinstance(entry, type):
                data = asdict(entry)
            elif isinstance(entry, dict):
                data = dict(entry)
            elif hasattr(entry, "_asdict"):
                data = entry._asdict()
            else:
                data = {k: getattr(entry, k, None) for k in ("license", "commercial_ok", "notes")}
            rows.append(
                LicenseOut(
                    model_id=str(model_id),
                    license=None if data.get("license") is None else str(data.get("license")),
                    commercial_ok=data.get("commercial_ok") if isinstance(data.get("commercial_ok"), bool) else None,
                    notes=None if data.get("notes") is None else str(data.get("notes")),
                )
            )
    except Exception:
        log.exception("failed to read the license register")
        return []
    return sorted(rows, key=lambda r: r.model_id.lower())


def _providers() -> list[dict[str, Any]]:
    try:
        from app.ai.registry import providers_status  # type: ignore[import-not-found]
    except Exception as exc:
        log.warning("AI provider registry unavailable: %s", type(exc).__name__)
        return []
    try:
        status = providers_status()
        return [dict(p) for p in status] if status else []
    except Exception:
        log.exception("providers_status() failed")
        return []


@router.get("/ai/status", response_model=AIStatusOut)
def get_ai_status(_ctx: Annotated[OrgContext, Depends(require("org.manage"))]) -> AIStatusOut:
    """AI providers (availability, chosen provider per kind), Gemini/GPU configuration and license register."""
    settings = get_settings()
    return AIStatusOut(
        env=settings.ENV,
        allow_noncommercial_models=settings.ALLOW_NONCOMMERCIAL_MODELS,
        providers=_providers(),
        licenses=_license_rows(),
        gemini={
            "configured": settings.gemini_configured,
            "tier": settings.GEMINI_TIER,
            "models": {"flash": settings.GEMINI_MODEL_FLASH, "lite": settings.GEMINI_MODEL_LITE},
            "timeout_sec": settings.GEMINI_TIMEOUT_SEC,
        },
        gpu={"configured": settings.gpu_configured, "timeout_sec": settings.GPU_TIMEOUT_SEC},
    )
