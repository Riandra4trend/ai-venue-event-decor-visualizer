"""Write a preview's files: labeled JPEG (+ XMP provenance), unlabeled clean copy (internal) and thumbnail.

Every stored public image carries the burned-in badge (``AI preview`` / ``AI preview · Inspiration``) and an
XMP packet with IPTC ``DigitalSourceType = trainedAlgorithmicMedia`` (DV-FR-70/73, §5.8).
"""

from __future__ import annotations

from typing import Any

import numpy as np

from app.core.config import get_settings
from app.core.timeutil import to_iso, utcnow
from app.imaging.io import encode_jpeg, make_thumbnail
from app.imaging.label import DIGITAL_SOURCE_TYPE_AI, apply_label, embed_provenance
from app.services.previews.common import image_keys, label_for
from app.storage import get_storage

__all__ = ["GENERATOR", "provenance_record", "store_preview_files"]

GENERATOR = "Decor Visualizer"
_JPEG_QUALITY = 90
_CLEAN_QUALITY = 94
_THUMB_SIDE = 384


def provenance_record(*, mode: str, provider: str | None, model: str | None, generation_id: str | None,
                      image_id: str, variation: int = 0, seed: int | None = None, degraded: bool = False,
                      extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """Provenance stored on the image row and written (minus nested data) into the XMP packet."""
    settings = get_settings()
    record: dict[str, Any] = {
        "label": label_for(mode),
        "digital_source_type": DIGITAL_SOURCE_TYPE_AI,
        "generator": GENERATOR,
        "mode": mode,
        "provider": provider,
        "model": model,
        "generation_id": generation_id,
        "image_id": image_id,
        "variation": int(variation),
        "seed": int(seed) if seed is not None else None,
        "created": to_iso(utcnow()),
        "degraded": bool(degraded),
        "xmp": True,
        "c2pa_on_export": bool(settings.C2PA_CERT_PATH and settings.C2PA_KEY_PATH),
    }
    if extra:
        record.update(extra)
    return record


def _xmp_meta(record: dict[str, Any]) -> dict[str, Any]:
    keys = ("label", "generator", "mode", "provider", "model", "generation_id", "image_id", "variation", "seed",
            "created", "degraded")
    return {k: record[k] for k in keys if record.get(k) is not None} | {"digital_source_type": record["digital_source_type"]}


def store_preview_files(org_id: str, image_id: str, rgb: np.ndarray, record: dict[str, Any]) -> dict[str, Any]:
    """Label, encode and store the three files. Returns ``{image_key, clean_key, thumb_key, width, height}``."""
    storage = get_storage()
    keys = image_keys(org_id, image_id)
    clean = np.ascontiguousarray(np.asarray(rgb)[..., :3])
    labeled = apply_label(clean, record.get("label") or label_for(record.get("mode")))
    meta = _xmp_meta(record)
    storage.put(keys["image"], embed_provenance(encode_jpeg(labeled, _JPEG_QUALITY), "jpeg", meta), "image/jpeg")
    storage.put(keys["clean"], encode_jpeg(clean, _CLEAN_QUALITY), "image/jpeg")
    # label the thumbnail itself so its badge stays legible (min 18 px) instead of shrinking the big one
    thumb = apply_label(make_thumbnail(clean, _THUMB_SIDE), record.get("label") or label_for(record.get("mode")))
    storage.put(keys["thumb"], embed_provenance(encode_jpeg(thumb, 85), "jpeg", meta), "image/jpeg")
    h, w = clean.shape[:2]
    return {"image_key": keys["image"], "clean_key": keys["clean"], "thumb_key": keys["thumb"], "width": w, "height": h}
