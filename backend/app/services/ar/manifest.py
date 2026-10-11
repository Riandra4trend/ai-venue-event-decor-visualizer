"""Offline pre-cache manifest of a scene (DV-FR-110: venues often have weak signal).

``build_manifest(...)`` → ``{scene_id, revision, generated_at, expires_at, urls: [{url, kind, bytes?,
scene_id}], total_bytes}`` listing everything the AR viewer needs offline:

* ``ar_package`` – the AR package endpoint (vendor path, or the share-link path for clients);
* ``glb`` / ``usdz`` / ``cutout`` – files of every placed item (each storage object once);
* ``marker_image`` – printable marker posters; ``twin`` – the venue twin GLB (when ready).

File URLs are signed with the long offline TTL (24 h, expiry rounded up to the hour – see
:func:`app.services.ar.common.long_ttl`), the same URLs the AR package returns within that hour. With
``include_options`` the other visible options (A/B/C switcher) are included as well. ``bytes`` is
reported when the storage backend knows the object size; ``total_bytes`` sums the known sizes.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.core.timeutil import utcnow
from app.db.models.event import Event, Scene
from app.db.models.share import ShareLink
from app.services.ar.common import (
    ar_package_path,
    file_size,
    is_hidden_from_clients,
    item_files,
    load_bundle,
    long_ttl,
    signed_url,
    venue3d_items,
)
from app.services.ar.package import accessible_venue, latest_ready_twin, venue_markers, visible_options


def build_manifest(
    db: Session,
    scene: Scene,
    event: Event,
    *,
    org_id: str,
    public: bool,
    link: ShareLink | None = None,
    include_options: bool = False,
) -> dict[str, Any]:
    """Offline manifest of *scene* (see module docs)."""
    now = utcnow()
    ttl = long_ttl(int(now.timestamp()))
    share_token = link.token if public and link is not None else None
    entries: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    def add_file(key: str | None, kind: str, scene_id: str) -> None:
        if not key or key in seen_keys:
            return
        url = signed_url(key, ttl)
        if url is None:
            return
        seen_keys.add(key)
        entries.append({"url": url, "kind": kind, "bytes": file_size(key), "scene_id": scene_id})

    scenes = [scene]
    if include_options:
        scenes += visible_options(db, scene, public=public, link=link)
    for current in scenes:
        entries.append(
            {"url": ar_package_path(current.id, share_token=share_token), "kind": "ar_package", "bytes": None,
             "scene_id": current.id}
        )
        placed = venue3d_items(db, current.id)
        bundle = load_bundle(db, placed)
        for item in placed:
            if item.catalog_item_id not in bundle.items or (public and is_hidden_from_clients(item, bundle)):
                continue
            files = item_files(item, bundle)
            add_file(files.glb_key, "glb", current.id)
            add_file(files.usdz_key, "usdz", current.id)
            add_file(files.cutout_key, "cutout", current.id)

    venue, visible = accessible_venue(db, event, org_id)
    if venue is not None and visible:
        for marker in venue_markers(db, venue.id):
            add_file(marker.image_key, "marker_image", scene.id)
        twin = latest_ready_twin(db, venue.id)
        if twin is not None:
            add_file(twin.glb_key, "twin", scene.id)

    total = sum(int(e["bytes"]) for e in entries if e.get("bytes") is not None)
    return {
        "scene_id": scene.id,
        "revision": int(scene.revision or 0),
        "generated_at": now,
        "expires_at": now + timedelta(seconds=ttl),
        "urls": entries,
        "total_bytes": total,
    }


__all__ = ["build_manifest"]
