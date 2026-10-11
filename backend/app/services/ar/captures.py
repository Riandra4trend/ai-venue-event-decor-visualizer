"""AR / 3D screenshots watermarked "AR preview" (DV-FR-111, ARCHITECTURE §5.8, §5.10).

Pipeline of :func:`store_capture`: size limit (``MAX_UPLOAD_MB``) → ``load_upload`` (format/bomb checks,
EXIF stripped, resized to ``MAX_IMAGE_SIDE``) → ``mask_people`` (faces/persons anonymized **before**
anything is stored; ``ProviderUnavailable`` → nothing is stored) → ``apply_label("AR preview")`` → JPEG with
XMP provenance (composite of camera + rendered decor) → storage → ``SceneCapture`` row.

Storage key: ``orgs/{org_id}/events/{event_id}/captures/{capture_id}.jpg``.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import PayloadTooLarge, UnsupportedMedia, ValidationFailed
from app.core.ids import new_id
from app.core.timeutil import utcnow
from app.db.models.event import Event, Scene, SceneCapture
from app.imaging.io import encode_jpeg, load_upload
from app.imaging.label import AR_PREVIEW, apply_label, embed_provenance
from app.services.privacy import mask_people
from app.storage import get_storage, join_key

log = logging.getLogger(__name__)

CAPTURE_KINDS: tuple[str, ...] = ("ar_screenshot", "3d_screenshot")
#: IPTC digital source type: camera frame composited with rendered (partly AI-made) decor models.
CAPTURE_SOURCE_TYPE = "compositeSynthetic"


def capture_key(org_id: str, event_id: str, capture_id: str) -> str:
    return join_key("orgs", org_id, "events", event_id, "captures", f"{capture_id}.jpg")


def store_capture(
    db: Session,
    *,
    scene: Scene,
    event: Event,
    org_id: str,
    user_id: str | None,
    data: bytes,
    kind: str = "ar_screenshot",
) -> tuple[SceneCapture, dict[str, Any]]:
    """Validate, mask, label and store a capture; returns ``(capture, privacy_report)``. Commits."""
    settings = get_settings()
    if kind not in CAPTURE_KINDS:
        raise ValidationFailed("ar.capture_kind_invalid", params={"kinds": ", ".join(CAPTURE_KINDS)})
    if not data:
        raise UnsupportedMedia("image.empty")
    if len(data) > settings.max_upload_bytes:
        raise PayloadTooLarge("payload_too_large", params={"max_mb": settings.MAX_UPLOAD_MB},
                              details={"bytes": len(data), "max_bytes": settings.max_upload_bytes})
    loaded = load_upload(data, max_side=settings.MAX_IMAGE_SIDE)
    masked, report = mask_people(loaded.rgb)  # raises ProviderUnavailable → nothing is stored
    labeled = apply_label(masked, AR_PREVIEW)
    jpeg = encode_jpeg(labeled, quality=90)
    capture_id = new_id()
    try:
        jpeg = embed_provenance(
            jpeg,
            "jpeg",
            {
                "label": AR_PREVIEW,
                "digital_source_type": CAPTURE_SOURCE_TYPE,
                "generator": "Decor Visualizer AR",
                "mode": kind,
                "scene_id": scene.id,
                "capture_id": capture_id,
                "people_masked": True,
                "created": utcnow(),
            },
        )
    except ValueError:  # pragma: no cover - encode_jpeg always yields a valid JPEG
        log.warning("could not embed provenance into an AR capture", exc_info=True)

    key = capture_key(org_id, event.id, capture_id)
    storage = get_storage()
    storage.put(key, jpeg, "image/jpeg")
    capture = SceneCapture(id=capture_id, scene_id=scene.id, org_id=org_id, kind=kind, image_key=key,
                           created_by=user_id)
    db.add(capture)
    try:
        db.commit()
    except Exception:
        db.rollback()
        storage.delete(key)
        raise
    privacy = {"faces": int(report.get("faces", 0) or 0), "persons": int(report.get("persons", 0) or 0)}
    return capture, privacy


def delete_capture(db: Session, capture: SceneCapture) -> None:
    """Delete the row and its file (the caller checked permissions). Commits."""
    key = capture.image_key
    db.delete(capture)
    db.commit()
    try:
        get_storage().delete(key)
    except Exception:  # file already gone / storage hiccup: the row is what matters
        log.warning("could not delete the file of capture %s", capture.id, exc_info=True)


__all__ = ["CAPTURE_KINDS", "capture_key", "delete_capture", "store_capture"]
