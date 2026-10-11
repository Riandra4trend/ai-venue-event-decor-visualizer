"""Helpers shared by the preview (B5) tests: photos with zones, briefs and catalog items with cut-outs, created
directly through the ORM + storage (no dependency on other packages' endpoints). Contains no tests."""

from __future__ import annotations

import base64
import io
import uuid
from typing import Any

import numpy as np
from PIL import Image

from conftest import orm_event, orm_item, orm_photo, orm_scene, orm_venue

PRIVACY_OK = {"faces": 0, "persons": 0, "masked": True, "method": "haar", "version": 1, "checked_at": None,
              "provider": "haar", "degraded": False, "persons_blurred": False, "detections": []}

RED_BRIEF: dict[str, Any] = {
    "version": 1,
    "title": "Red Romance",
    "palette": [{"hex": "#B3001B", "role": "primary", "name": "Merah mawar"}, {"hex": "#D4AF37", "role": "metallic"},
                {"hex": "#FFFFFF", "role": "neutral"}],
    "flowers": [{"type": "rose", "color_hex": "#B3001B", "density": "high"}],
    "mood": "evening",
    "lighting": {"temperature": "warm", "uplight_hex": "#FF7A59", "chandeliers": True, "fairy_lights": True},
    "zones": {
        "aisle": {"elements": [{"element": "aisle_runner", "params": {"color_hex": "#FFFFFF"}}, {"element": "flowers"}]},
        "tables": {"elements": [{"element": "table_linen"}, {"element": "centerpiece"}]},
    },
    "catalog_matches": [],
}


def storage():
    from app.storage import get_storage

    return get_storage()


def synth(width: int = 640, height: int = 480, seed: int = 0, variant: str = "ballroom"):
    import synth as synth_module

    return synth_module.synth_venue(width, height, seed=seed, variant=variant, return_camera=True)


def store_photo(db: Any, org_id: str, venue: Any, rgb: np.ndarray, *, privacy: dict | None = None,
                camera: dict | None = None) -> Any:
    from app.imaging.io import encode_jpeg

    h, w = rgb.shape[:2]
    photo = orm_photo(db, venue, org_id, width=w, height=h, privacy=privacy or dict(PRIVACY_OK), camera=camera or {})
    storage().put(photo.image_key, encode_jpeg(rgb, 95), "image/jpeg")
    return photo


def add_zones(db: Any, photo: Any, masks: dict[str, np.ndarray], labels: list[str] | None = None) -> dict[str, Any]:
    """One Zone per label (mask stored as PNG). Returns ``{label: Zone}``."""
    from app.db.models.venue import Zone
    from app.imaging.masks import bbox_norm, coverage, encode_mask

    out = {}
    for label in labels or list(masks):
        if label not in masks:
            continue
        mask = masks[label]
        zone_id = uuid.uuid4().hex
        key = f"orgs/{photo.org_id}/zones/{zone_id}.png"  # short: Windows MAX_PATH inside pytest tmp dirs
        storage().put(key, encode_mask(mask), "image/png")
        zone = Zone(id=zone_id, photo_id=photo.id, label=label, display_name=label.title(), mask_key=key,
                    bbox=bbox_norm(mask), area_px=int((mask > 0).sum()), coverage=coverage(mask), source="auto",
                    confidence=0.9, is_protected=label in ("wall", "ceiling", "window", "door", "pillar"))
        db.add(zone)
        out[label] = zone
    db.flush()
    return out


def venue_photo(db: Any, org_id: str, *, width: int = 640, height: int = 480, seed: int = 0,
                labels: list[str] | None = None, privacy: dict | None = None, venue: Any = None,
                variant: str = "ballroom") -> dict[str, Any]:
    rgb, masks, info = synth(width, height, seed, variant)
    venue = venue or orm_venue(db, org_id)
    photo = store_photo(db, org_id, venue, rgb, privacy=privacy, camera=info["camera"].to_dict())
    zones = add_zones(db, photo, masks, labels)
    return {"venue": venue, "photo": photo, "zones": zones, "rgb": rgb, "masks": masks, "info": info}


def make_brief(db: Any, org_id: str, structured: dict[str, Any] | None = None) -> Any:
    from app.db.models.theme import DesignBrief

    brief = DesignBrief(org_id=org_id, source_text="tema merah", locale="id", structured=structured or RED_BRIEF,
                        source="manual")
    db.add(brief)
    db.flush()
    return brief


def make_scene(db: Any, org_id: str, venue: Any, *, brief: Any = None, data: dict | None = None) -> Any:
    event = orm_event(db, org_id, venue)
    scene = orm_scene(db, event, brief_id=brief.id if brief is not None else None)
    if data is not None:
        scene.data = data
    db.flush()
    return scene


def make_cutout_item(db: Any, org_id: str, kind: str = "arch", *, seed: int = 0, concept: bool = False,
                     name: str | None = None) -> Any:
    """Catalog item + design asset with a stored RGBA cut-out of a synthetic decor item."""
    import synth as synth_module

    from app.db.models.catalog import DesignAsset
    from app.imaging.io import encode_png

    rgb, alpha, info = synth_module.synth_item(kind, 384, seed=seed, return_info=True)
    category = synth_module.ITEM_CATEGORY[kind]
    item = orm_item(db, org_id, name=name or f"Synthetic {kind}", category=category, is_concept=concept,
                    dimensions={k: info["real_size"][k] for k in ("width_m", "height_m", "depth_m")})
    asset = DesignAsset(org_id=org_id, item_id=item.id, kind="concept" if concept else "item",
                        cutout_status="ready", real_size=info["real_size"])
    db.add(asset)
    db.flush()
    key = f"orgs/{org_id}/assets/{asset.id}/cutout.png"
    storage().put(key, encode_png(np.dstack([rgb, alpha])), "image/png")
    asset.cutout_key = key
    item.asset_id = asset.id
    db.flush()
    return item


def mask_b64(mask: np.ndarray) -> str:
    buf = io.BytesIO()
    Image.fromarray(np.where(mask > 0, 255, 0).astype(np.uint8), "L").save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def read_storage_image(key: str) -> np.ndarray:
    from app.imaging.io import decode_image

    return decode_image(storage().get(key))


def stored_photo(photo: Any) -> np.ndarray:
    """The photo as the pipeline sees it (decoded from storage)."""
    return read_storage_image(photo.image_key)


def jpeg_roundtrip(rgb: np.ndarray, quality: int = 94) -> np.ndarray:
    """What an unchanged image looks like after the pipeline's JPEG encoding (to calibrate pixel checks)."""
    from app.imaging.io import decode_image, encode_jpeg

    return decode_image(encode_jpeg(rgb, quality))


def fetch_file(client: Any, url: str) -> bytes:
    response = client.get(url)
    assert response.status_code == 200, response.text
    return response.content
