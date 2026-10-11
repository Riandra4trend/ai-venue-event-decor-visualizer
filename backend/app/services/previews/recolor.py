"""Instant recolor (DV-FR-25): synchronous, < 1 s for a 2048-px photo.

The canonical formula of :mod:`app.imaging.recolor` (shared with the frontend live recolor) is applied to the
stored (privacy-masked) photo with 2-px feathered zone masks; the result is stored as a labeled
``GeneratedImage(kind="recolor")`` of a succeeded ``Generation(mode="recolor")``.
"""

from __future__ import annotations

import time
from typing import Any

import numpy as np
from sqlalchemy.orm import Session

from app.core.deps import OrgContext
from app.core.enums import JobStatus
from app.core.errors import Forbidden, NotFound, ValidationFailed
from app.core.ids import new_id
from app.db.models.preview import GeneratedImage, Generation
from app.imaging.io import decode_image
from app.imaging.masks import feather, load_mask
from app.imaging.recolor import recolor_many
from app.schemas.previews import RecolorIn
from app.services.access import get_photo_or_404
from app.services.previews.briefs import photo_zones
from app.services.previews.create import check_scene_for_photo
from app.services.previews.storing import provenance_record, store_preview_files
from app.storage import get_storage

__all__ = ["RECOLOR_MODEL", "recolor_photo"]

RECOLOR_MODEL = "oklab-recolor-v1"
FEATHER_PX = 2.0


def recolor_photo(db: Session, ctx: OrgContext, photo_id: str, body: RecolorIn) -> tuple[Generation, GeneratedImage, float]:
    """Recolor zones of a photo → ``(generation, image, elapsed_ms)``."""
    started = time.perf_counter()
    if not (ctx.can("ai.generate") or ctx.can("scene.write")):
        raise Forbidden("auth.forbidden", details={"missing": ["ai.generate", "scene.write"]})
    photo = get_photo_or_404(db, ctx, photo_id, need="use")
    scene = check_scene_for_photo(db, ctx, body.scene_id, photo) if body.scene_id else None
    zones = {z.id: z for z in photo_zones(db, photo)}
    for item in body.recolors:
        if item.zone_id not in zones:
            raise ValidationFailed("previews.zone_not_in_photo", params={"zone_id": item.zone_id},
                                   details={"zone_id": item.zone_id})
    storage = get_storage()
    try:
        rgb = decode_image(storage.get(photo.image_key))
    except NotFound:
        raise NotFound("previews.photo_file_missing") from None
    h, w = rgb.shape[:2]
    alphas: dict[str, np.ndarray] = {}
    layers: list[tuple[np.ndarray, str, float]] = []
    for item in body.recolors:
        if item.zone_id not in alphas:
            try:
                mask = load_mask(storage.get(zones[item.zone_id].mask_key), (w, h))
            except NotFound:
                raise ValidationFailed("previews.zone_mask_missing", params={"zone_id": item.zone_id}) from None
            alphas[item.zone_id] = feather(mask, FEATHER_PX)
        layers.append((alphas[item.zone_id], item.hex, float(item.strength)))
    out = recolor_many(rgb, layers)
    gen_id = new_id()
    image_id = new_id()
    record = provenance_record(mode="recolor", provider="recolor", model=RECOLOR_MODEL, generation_id=gen_id,
                               image_id=image_id, extra={"recolors": [r.model_dump(mode="json") for r in body.recolors]})
    files = store_preview_files(ctx.org.id, image_id, out, record)
    elapsed = (time.perf_counter() - started) * 1000.0
    request: dict[str, Any] = {
        "photo_id": photo.id, "scene_id": scene.id if scene else None, "mode": "recolor", "variations": 1,
        "zone_ids": list(dict.fromkeys(r.zone_id for r in body.recolors)),
        "recolors": [r.model_dump(mode="json") for r in body.recolors],
    }
    gen = Generation(id=gen_id, org_id=ctx.org.id, photo_id=photo.id, scene_id=scene.id if scene else None,
                     mode="recolor", request=request, provider="recolor", model=RECOLOR_MODEL,
                     status=JobStatus.succeeded.value, timing={"queued_ms": 0.0, "run_ms": round(elapsed, 1),
                                                               "per_variation_ms": [round(elapsed, 1)]},
                     created_by=ctx.user.id)
    image = GeneratedImage(id=image_id, generation_id=gen_id, org_id=ctx.org.id, photo_id=photo.id,
                           scene_id=scene.id if scene else None, variation_index=0, seed=0, kind="recolor",
                           image_key=files["image_key"], clean_key=files["clean_key"], thumb_key=files["thumb_key"],
                           width=files["width"], height=files["height"],
                           structure={"passed": True, "attempts": 1, "pasted_back": False,
                                      "note": "instant recolor changes only the selected zones"},
                           fidelity={}, provenance=record, label_applied=True)
    db.add(gen)
    db.flush()
    db.add(image)
    db.commit()
    db.refresh(gen)
    db.refresh(image)
    return gen, image, round((time.perf_counter() - started) * 1000.0, 1)
