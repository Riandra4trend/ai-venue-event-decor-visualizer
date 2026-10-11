"""Inspiration reference images (DV-FR-27, P1).

``POST /references``: ``load_upload`` → :func:`app.services.privacy.mask_people` (``ProviderUnavailable`` → the
image is never stored) → store the **masked** JPEG + thumbnail → ``extract_palette(k=6)`` on the pixels
outside detected people → cues by rules (hues → color names, brightness → mood, saturation → pastel/bold/muted,
greenery ratio, wood tones → rustic, metallic gold) and, when the organization allows Gemini with images, by
Gemini (palette roles, likely flowers, materials, style tags, elements).

Only palette and element cues are extracted – never a description of the design itself (PRD risk: no copying
another decorator's design). ``/briefs/parse`` merges them as style hints (``reference_image_id``).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.ai.gemini.client import LLMUnavailable, get_gemini
from app.core.config import get_settings
from app.core.deps import OrgContext
from app.core.enums import ElementType, FlowerType
from app.core.errors import PayloadTooLarge
from app.core.ids import new_id
from app.db.models.theme import ReferenceImage
from app.imaging.color import extract_palette, srgb_to_oklab
from app.imaging.io import encode_jpeg, load_upload, make_thumbnail
from app.schemas.themes import (
    ReferenceCuesOut,
    ReferenceImageOut,
    ReferencePaletteColorOut,
    ReferencePrivacyOut,
    ReferenceStatsOut,
)
from app.services import privacy
from app.services.themes.colors import distance, safe_hex
from app.services.themes.rules_parser import flower_from_text
from app.services.themes.vocab import PALETTE_ROLES, STYLE_TAGS, color_display_name, color_kind, to_slug
from app.storage import get_storage, join_key

log = logging.getLogger(__name__)

PALETTE_K = 6
ANALYSIS_SIDE = 512
REFERENCE_MAX_SIDE = 2048


# ---------------------------------------------------------------------------------------------
# analysis
# ---------------------------------------------------------------------------------------------
def _keep_mask(shape: tuple[int, int], report: Mapping[str, Any] | None) -> np.ndarray | None:
    """Pixels outside detected faces/persons (``None`` = use every pixel)."""
    height, width = shape
    keep = np.ones((height, width), dtype=bool)
    for det in (report or {}).get("detections", []) or []:
        try:
            x, y, w, h = (float(v) for v in det["box"])
        except (KeyError, TypeError, ValueError):
            continue
        x0, y0 = max(0, int(math.floor(x * width))), max(0, int(math.floor(y * height)))
        x1, y1 = min(width, int(math.ceil((x + w) * width))), min(height, int(math.ceil((y + h) * height)))
        keep[y0:y1, x0:x1] = False
    if keep.mean() < 0.2:
        return None
    return keep


def _stats(rgb: np.ndarray, keep: np.ndarray | None) -> dict[str, float]:
    pixels = rgb.reshape(-1, 3) if keep is None else rgb[keep]
    if pixels.size == 0:
        pixels = rgb.reshape(-1, 3)
    lab = srgb_to_oklab(pixels.astype(np.float32) / 255.0)
    lightness, a, b = lab[:, 0], lab[:, 1], lab[:, 2]
    chroma = np.sqrt(a * a + b * b)
    hue = (np.degrees(np.arctan2(b, a)) + 360.0) % 360.0
    colored = chroma > 0.03
    n = float(len(pixels))
    greenery = colored & (hue >= 95) & (hue <= 175)
    wood = (chroma > 0.03) & (chroma < 0.16) & (hue >= 35) & (hue <= 85) & (lightness > 0.28) & (lightness < 0.68)
    gold = (chroma > 0.07) & (chroma < 0.18) & (hue >= 72) & (hue <= 100) & (lightness > 0.58) & (lightness < 0.83)
    warm = colored & ((hue >= 330) | (hue <= 100))
    return {
        "brightness": round(float(lightness.mean()), 4),
        "saturation": round(float(chroma.mean()), 4),
        "greenery_ratio": round(float(greenery.sum() / n), 4),
        "wood_ratio": round(float(wood.sum() / n), 4),
        "gold_ratio": round(float(gold.sum() / n), 4),
        "warmth": round(float(warm.sum() / max(1.0, float(colored.sum()))), 4),
        "floral_ratio": round(float((colored & (chroma > 0.08) & ((hue >= 300) | (hue <= 40))).sum() / n), 4),
    }


def assign_roles(palette: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Palette entries (``{hex, fraction}``, by fraction) → ``{hex, fraction, role}``."""
    out: list[dict[str, Any]] = []
    primary_set = secondary_set = False
    for entry in palette:
        kind = color_kind(entry["hex"])
        if kind == "metallic":
            role = "metallic"
        elif kind == "neutral":
            role = "neutral"
        elif not primary_set and entry["fraction"] >= 0.05:
            role, primary_set = "primary", True
        elif not secondary_set:
            role, secondary_set = "secondary", True
        else:
            role = "accent"
        out.append({"hex": entry["hex"], "fraction": float(entry["fraction"]), "role": role})
    if out and not primary_set:
        out[0]["role"] = "primary"
    return out


def rule_cues(stats: Mapping[str, float]) -> dict[str, Any]:
    brightness, saturation = stats["brightness"], stats["saturation"]
    if brightness >= 0.62:
        mood = "day"
    elif brightness <= 0.45:
        mood = "evening"
    else:
        mood = "evening" if stats["warmth"] > 0.6 and brightness < 0.55 else "day"
    if saturation < 0.035:
        tone = "dark" if brightness < 0.35 else "muted"
    elif brightness > 0.72 and saturation < 0.09:
        tone = "pastel"
    elif saturation > 0.12:
        tone = "bold"
    else:
        tone = "balanced"
    styles: list[str] = []
    materials: list[str] = []
    flowers: list[str] = []
    elements: list[str] = []
    if tone == "pastel":
        styles.append("pastel")
    elif tone == "bold":
        styles.append("bold")
    elif tone == "muted" and brightness > 0.7:
        styles += ["minimalist", "clean"]
    if stats["greenery_ratio"] > 0.15:
        styles += ["greenery", "natural"]
        flowers.append("mixed_greenery")
        elements.append("flowers")
    if stats["greenery_ratio"] > 0.3:
        styles.append("garden")
    if stats["wood_ratio"] > 0.18:
        styles.append("rustic")
        materials.append("wood")
    if stats["gold_ratio"] > 0.05:
        styles.append("luxury")
        materials.append("gold metal")
    if stats["floral_ratio"] > 0.1 and "flowers" not in elements:
        elements.append("flowers")
    if mood == "evening":
        elements.append("lighting")
    return {
        "mood": mood,
        "tone": tone,
        "flowers": list(dict.fromkeys(flowers)),
        "materials": list(dict.fromkeys(materials)),
        "style_tags": list(dict.fromkeys(styles)),
        "elements": list(dict.fromkeys(elements)),
    }


class ReferenceCuesDraft(BaseModel):
    """Gemini response schema for reference cues (lenient; coerced afterwards)."""

    model_config = ConfigDict(extra="ignore")

    palette_roles: list[dict[str, str]] = Field(default_factory=list, description="[{hex, role}] for the given hexes")
    flowers: list[str] = Field(default_factory=list, description="Likely flower types (FlowerType values)")
    materials: list[str] = Field(default_factory=list)
    style_tags: list[str] = Field(default_factory=list)
    elements: list[str] = Field(default_factory=list, description="ElementType values present in the image")
    mood: str | None = Field(default=None, description="day | evening")


_REFERENCE_SYSTEM = (
    "You assist an Indonesian event decorator. From a decor inspiration photo (people are masked), extract ONLY "
    "palette roles and element cues as JSON: roles (primary|secondary|accent|neutral|metallic) for the given hex "
    "colors, likely flower types ({flowers}), materials (short English words), style tags (short English words), "
    "element types present ({elements}) and the mood (day|evening). Never describe or reproduce the specific "
    "design, never mention people, brands or decorators."
)


def _gemini_cues(org: Any, masked: np.ndarray, report: Mapping[str, Any],
                 palette: list[dict[str, Any]]) -> tuple[dict[str, Any], str] | None:
    gemini = get_gemini()
    if not gemini.available(org, with_images=True):
        return None
    try:
        image = privacy.make_safe_image(masked, report)
        draft = gemini.generate_json(
            model="flash",
            system=_REFERENCE_SYSTEM.format(flowers="|".join(FlowerType.values()),
                                            elements="|".join(ElementType.values())),
            prompt="Palette hex colors (by area): " + ", ".join(p["hex"] for p in palette),
            images=[image],
            schema=ReferenceCuesDraft,
            org=org,
            temperature=0.2,
        )
    except (LLMUnavailable, ValueError, TypeError) as exc:  # UnmaskedImageError is a ValueError
        log.info("Gemini reference cues unavailable (%s); rules only", getattr(exc, "reason", type(exc).__name__))
        return None
    return draft.model_dump(mode="json"), get_settings().GEMINI_MODEL_FLASH


def _merge_gemini(cues: dict[str, Any], palette: list[dict[str, Any]], draft: Mapping[str, Any]) -> None:
    for entry in draft.get("palette_roles") or []:
        hex_value = safe_hex(entry.get("hex")) if isinstance(entry, Mapping) else None
        role = entry.get("role") if isinstance(entry, Mapping) else None
        if hex_value is None or role not in PALETTE_ROLES:
            continue
        target = min(palette, key=lambda p: distance(p["hex"], hex_value), default=None)
        if target is not None and distance(target["hex"], hex_value) < 0.08:
            target["role"] = role
    if palette and not any(p["role"] == "primary" for p in palette):
        palette[0]["role"] = "primary"
    flowers = [f for f in (flower_from_text(v) for v in draft.get("flowers") or []) if f]
    elements = [to_slug(e) for e in draft.get("elements") or [] if isinstance(e, str) and ElementType.has(to_slug(e))]
    styles = [to_slug(s) for s in draft.get("style_tags") or [] if isinstance(s, str) and to_slug(s)]
    materials = [" ".join(m.split())[:60] for m in draft.get("materials") or [] if isinstance(m, str) and m.strip()]
    cues["flowers"] = list(dict.fromkeys(flowers + cues["flowers"]))[:10]
    cues["elements"] = list(dict.fromkeys(elements + cues["elements"]))
    cues["style_tags"] = list(dict.fromkeys(styles + cues["style_tags"]))[:12]
    cues["materials"] = list(dict.fromkeys(materials + cues["materials"]))[:20]
    if draft.get("mood") in ("day", "evening"):
        cues["mood"] = draft["mood"]


def analyze_reference(masked: np.ndarray, report: Mapping[str, Any], *, org: Any = None,
                      use_gemini: bool = True) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """``(palette [{hex, fraction, role}], cues)`` of a masked image."""
    small = make_thumbnail(masked, ANALYSIS_SIDE)
    keep = _keep_mask(small.shape[:2], report)
    raw = extract_palette(small, k=PALETTE_K, mask=None if keep is None else keep.astype(np.uint8) * 255)
    palette = assign_roles(raw)
    stats = _stats(small, keep)
    cues: dict[str, Any] = {**rule_cues(stats), "stats": stats, "source": "rules", "model": None}
    if use_gemini and org is not None:
        result = _gemini_cues(org, masked, report, palette)
        if result is not None:
            draft, model = result
            _merge_gemini(cues, palette, draft)
            cues["source"], cues["model"] = "gemini", model
    return palette, cues


# ---------------------------------------------------------------------------------------------
# persistence
# ---------------------------------------------------------------------------------------------
def create_reference(db: Session, ctx: OrgContext, data: bytes, *, source: str = "upload") -> ReferenceImage:
    """Mask, store and analyze an uploaded reference image (the caller commits)."""
    settings = get_settings()
    if len(data) > settings.max_upload_bytes:
        raise PayloadTooLarge("payload_too_large", params={"max_mb": settings.MAX_UPLOAD_MB})
    loaded = load_upload(data, max_side=min(settings.MAX_IMAGE_SIDE, REFERENCE_MAX_SIDE))
    masked, report = privacy.mask_people(loaded.rgb)  # ProviderUnavailable → 503, nothing stored
    palette, cues = analyze_reference(masked, report, org=ctx.org)
    height, width = masked.shape[:2]
    cues["image"] = {"width": int(width), "height": int(height)}
    cues["privacy"] = {k: report.get(k) for k in ("faces", "persons", "masked", "method", "version", "checked_at",
                                                   "provider", "degraded", "persons_blurred", "detections")}
    ref_id = new_id()
    image_key = join_key("orgs", ctx.org.id, "references", ref_id, "image.jpg")
    thumb_key = join_key("orgs", ctx.org.id, "references", ref_id, "thumb.jpg")
    storage = get_storage()
    storage.put(image_key, encode_jpeg(masked, 90), "image/jpeg")
    storage.put(thumb_key, encode_jpeg(make_thumbnail(masked, 384), 85), "image/jpeg")
    row = ReferenceImage(
        id=ref_id,
        org_id=ctx.org.id,
        image_key=image_key,
        thumb_key=thumb_key,
        palette=palette,
        cues=cues,
        source=source,
        created_by=ctx.user.id,
    )
    db.add(row)
    try:
        db.flush()
    except Exception:
        storage.delete(image_key)
        storage.delete(thumb_key)
        raise
    return row


def reference_hints(ref: ReferenceImage | None, locale: str) -> dict[str, Any] | None:
    """Palette + cues of a reference as brief style hints (``{"palette": [...], "cues": {...}}``)."""
    if ref is None:
        return None
    palette = []
    for entry in ref.palette or []:
        hex_value = safe_hex(entry.get("hex")) if isinstance(entry, Mapping) else None
        if hex_value is None:
            continue
        palette.append({"hex": hex_value, "role": entry.get("role") if entry.get("role") in PALETTE_ROLES else "accent",
                        "name": color_display_name(hex_value, locale)})
    cues = dict(ref.cues or {})
    return {
        "palette": palette,
        "cues": {
            "mood": cues.get("mood"),
            "flowers": [f for f in cues.get("flowers") or [] if FlowerType.has(f)],
            "materials": [m for m in cues.get("materials") or [] if isinstance(m, str)],
            "style_tags": [s for s in cues.get("style_tags") or [] if isinstance(s, str)],
            "elements": [e for e in cues.get("elements") or [] if ElementType.has(e)],
        },
    }


def reference_out(ref: ReferenceImage, locale: str) -> ReferenceImageOut:
    storage = get_storage()
    cues = dict(ref.cues or {})
    stats = dict(cues.get("stats") or {})
    palette = []
    for entry in ref.palette or []:
        hex_value = safe_hex(entry.get("hex")) if isinstance(entry, Mapping) else None
        if hex_value is None:
            continue
        palette.append(ReferencePaletteColorOut(
            hex=hex_value,
            fraction=float(entry.get("fraction") or 0.0),
            role=entry.get("role") if entry.get("role") in PALETTE_ROLES else "accent",
            name=color_display_name(hex_value, locale),
            name_i18n={"en": color_display_name(hex_value, "en"), "id": color_display_name(hex_value, "id")},
        ))
    privacy_info = dict(cues.get("privacy") or {})
    image = dict(cues.get("image") or {})
    return ReferenceImageOut(
        id=ref.id,
        image_url=storage.url(ref.image_key),
        thumb_url=storage.url(ref.thumb_key) if ref.thumb_key else None,
        width=image.get("width"),
        height=image.get("height"),
        palette=palette,
        cues=ReferenceCuesOut(
            mood=cues.get("mood") if cues.get("mood") in ("day", "evening") else None,
            tone=cues.get("tone") if cues.get("tone") in ("pastel", "bold", "muted", "dark", "balanced") else None,
            flowers=[f for f in cues.get("flowers") or [] if FlowerType.has(f)],
            materials=[m for m in cues.get("materials") or [] if isinstance(m, str)],
            style_tags=[s for s in cues.get("style_tags") or [] if isinstance(s, str) and (s in STYLE_TAGS or s)],
            elements=[e for e in cues.get("elements") or [] if ElementType.has(e)],
            stats=ReferenceStatsOut(**{k: float(stats.get(k) or 0.0) for k in (
                "brightness", "saturation", "greenery_ratio", "wood_ratio", "gold_ratio", "warmth")}),
            source=cues.get("source") if cues.get("source") in ("rules", "gemini") else "rules",
            model=cues.get("model"),
        ),
        privacy=ReferencePrivacyOut(
            faces=int(privacy_info.get("faces") or 0),
            persons=int(privacy_info.get("persons") or 0),
            masked=bool(privacy_info.get("masked", True)),
            method=privacy_info.get("method"),
        ),
        source=ref.source,
        created_at=ref.created_at,
    )


__all__ = [
    "PALETTE_K",
    "ReferenceCuesDraft",
    "analyze_reference",
    "assign_roles",
    "create_reference",
    "reference_hints",
    "reference_out",
    "rule_cues",
]
