"""2× detail zoom (DV-FR-41): crop the *unlabeled* image, upscale ×2, burn in the label, cache per rect.

Upscalers: ``gpu_http`` (Real-ESRGAN) → ``dnn_superres`` (FSRCNN) → ``lanczos`` (+ unsharp mask); a failing
provider falls back to the next one. ``rect = [x, y, w, h]`` is normalized to the image; it must lie inside
it, the crop must be ≥ 32 px per side and the output ≤ 4096 px. Equal rects (rounded to 4 decimals) reuse the
stored ``DetailCrop``.
"""

from __future__ import annotations

import logging
import math
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.registry import list_providers, select_provider
from app.core.errors import NotFound, ProviderUnavailable, ValidationFailed
from app.core.ids import new_id
from app.db.models.preview import DetailCrop, GeneratedImage, Generation
from app.imaging.io import decode_image, encode_jpeg
from app.imaging.label import apply_label, embed_provenance
from app.services.previews.common import crop_key, label_for
from app.services.previews.storing import GENERATOR
from app.storage import get_storage

log = logging.getLogger(__name__)

__all__ = ["MAX_OUTPUT_PX", "MIN_CROP_PX", "ZOOM_SCALE", "normalize_rect", "upscale_with_fallback", "zoom_image"]

ZOOM_SCALE = 2
MIN_CROP_PX = 32
MAX_OUTPUT_PX = 4096
_EPS = 1e-6


def normalize_rect(rect: list[float]) -> list[float]:
    """Validate ``[x, y, w, h]`` (inside 0..1) and round it to 4 decimals (the cache key)."""
    if len(rect) != 4 or not all(isinstance(v, (int, float)) and math.isfinite(float(v)) for v in rect):
        raise ValidationFailed("previews.zoom_rect_invalid")
    x, y, w, h = (float(v) for v in rect)
    if x < -_EPS or y < -_EPS or w <= 0 or h <= 0 or x + w > 1 + _EPS or y + h > 1 + _EPS:
        raise ValidationFailed("previews.zoom_rect_invalid", details={"rect": [x, y, w, h]})
    x, y = max(0.0, x), max(0.0, y)
    w, h = min(w, 1.0 - x), min(h, 1.0 - y)
    return [round(x, 4), round(y, 4), round(w, 4), round(h, 4)]


def upscale_with_fallback(image: np.ndarray, scale: int) -> tuple[np.ndarray, str]:
    """Upscale with the selected provider, falling back through the available ones."""
    selection = select_provider("upscale")
    chain = [selection.provider] + [p for p in list_providers("upscale", available_only=True)
                                    if p.name != selection.provider.name]
    errors = []
    for provider in chain:
        try:
            out = provider.upscale(image, scale)
            if out.ndim == 3 and out.shape[0] == image.shape[0] * scale and out.shape[1] == image.shape[1] * scale:
                return np.ascontiguousarray(out[..., :3]), provider.name
            errors.append(f"{provider.name}: wrong size")
        except Exception as exc:  # noqa: BLE001 - try the next upscaler
            errors.append(f"{provider.name}: {type(exc).__name__}")
            log.warning("upscaler %s failed (%s)", provider.name, type(exc).__name__,
                        exc_info=log.isEnabledFor(logging.DEBUG))
    raise ProviderUnavailable("ai.provider_unavailable", params={"kind": "upscale"}, details={"errors": errors})


def zoom_image(db: Session, image: GeneratedImage, rect: list[float]) -> tuple[DetailCrop, bool]:
    """Return ``(crop, cached)`` for ``rect`` of ``image`` (creates and stores the crop when needed)."""
    key_rect = normalize_rect(rect)
    storage = get_storage()
    for existing in db.scalars(select(DetailCrop).where(DetailCrop.image_id == image.id,
                                                        DetailCrop.scale == ZOOM_SCALE)).all():
        if [round(float(v), 4) for v in (existing.rect or [])] == key_rect and storage.exists(existing.image_key):
            return existing, True
    source_key = image.clean_key or image.image_key
    try:
        src = decode_image(storage.get(source_key))
    except NotFound:
        raise NotFound("previews.image_not_found") from None
    h, w = src.shape[:2]
    x0 = int(round(key_rect[0] * w))
    y0 = int(round(key_rect[1] * h))
    x1 = min(w, int(round((key_rect[0] + key_rect[2]) * w)))
    y1 = min(h, int(round((key_rect[1] + key_rect[3]) * h)))
    cw, ch = x1 - x0, y1 - y0
    if cw < MIN_CROP_PX or ch < MIN_CROP_PX:
        raise ValidationFailed("previews.zoom_too_small", params={"min_px": MIN_CROP_PX},
                               details={"crop": [cw, ch]})
    if max(cw, ch) * ZOOM_SCALE > MAX_OUTPUT_PX:
        raise ValidationFailed("previews.zoom_too_large", params={"max_px": MAX_OUTPUT_PX},
                               details={"output": [cw * ZOOM_SCALE, ch * ZOOM_SCALE]})
    crop = np.ascontiguousarray(src[y0:y1, x0:x1])
    up, upscaler = upscale_with_fallback(crop, ZOOM_SCALE)
    generation = db.get(Generation, image.generation_id) if image.generation_id else None
    mode = "recolor" if image.kind == "recolor" else (generation.mode if generation else "catalog")
    labeled = apply_label(up, label_for(mode))
    meta: dict[str, Any] = {
        "generator": GENERATOR, "label": label_for(mode), "mode": mode, "image_id": image.id,
        "zoom_rect": key_rect, "zoom_scale": ZOOM_SCALE, "upscaler": upscaler,
        "provider": (image.provenance or {}).get("provider"), "model": (image.provenance or {}).get("model"),
    }
    data = embed_provenance(encode_jpeg(labeled, 90), "jpeg", meta)
    crop_id = new_id()
    key = crop_key(image.org_id, image.id, crop_id)
    storage.put(key, data, "image/jpeg")
    detail = DetailCrop(id=crop_id, image_id=image.id, rect=key_rect, scale=ZOOM_SCALE, image_key=key)
    db.add(detail)
    db.commit()
    db.refresh(detail)
    return detail, False


def crop_size(detail: DetailCrop, image: GeneratedImage) -> tuple[int, int]:
    """Pixel size of a stored crop (computed from the rect; avoids decoding the file)."""
    x, y, w, h = (float(v) for v in detail.rect)
    x0, y0 = int(round(x * image.width)), int(round(y * image.height))
    x1, y1 = min(image.width, int(round((x + w) * image.width))), min(image.height, int(round((y + h) * image.height)))
    return (x1 - x0) * detail.scale, (y1 - y0) * detail.scale
