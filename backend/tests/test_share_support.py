"""Shared helpers for the B7 share tests (imported by the other ``test_share*`` modules).

``build_world(db, org_id)`` creates – directly through the ORM, independent of other packages' endpoints –
an event with a venue, three venue photos and five options in every relevant status, each option with
labeled area previews (``Scene.data.area_previews``) plus an unchosen variation that must never leak:

====== ================= ======================================================
label  status            area previews
====== ================= ======================================================
A      client_visible    all photos (catalog mode)
B      draft             all photos (must never be exposed)
C      approved          photo 0 only (inspiration mode)
D      internal_review   all photos (must never be exposed)
E      client_selected   none
====== ================= ======================================================
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from conftest import API, orm_event, orm_photo, orm_scene

from app.db.models import Client, Event, GeneratedImage, Generation, Scene, Venue, VenuePhoto, default_scene_data

DEFAULT_STATUSES = {
    "A": "client_visible",
    "B": "draft",
    "C": "approved",
    "D": "internal_review",
    "E": "client_selected",
}
SHOTS = [("pelaminan", "Pelaminan utama"), ("aisle", "Aisle"), ("entrance", "Pintu masuk")]
CLIENT_PHONE = "+62 812-0000-7777"
CLIENT_EMAIL = "ayu.private@example.com"


@dataclass
class World:
    org_id: str
    event: Event
    venue: Venue
    client: Client
    photos: list[VenuePhoto]
    scenes: dict[str, Scene]
    #: (label, photo index) → area preview image
    images: dict[tuple[str, int], GeneratedImage] = field(default_factory=dict)
    #: images that exist but are not an area preview (other variations)
    hidden_images: list[GeneratedImage] = field(default_factory=list)

    def scene(self, label: str) -> Scene:
        return self.scenes[label]

    def image(self, label: str, index: int = 0) -> GeneratedImage:
        return self.images[(label, index)]


def add_image(db: Any, org_id: str, photo: VenuePhoto, scene: Scene | None, *, mode: str = "catalog",
              kind: str = "preview", variation: int = 0) -> GeneratedImage:
    generation = Generation(org_id=org_id, photo_id=photo.id, scene_id=scene.id if scene else None, mode=mode,
                            status="succeeded", provider="cpu", model="test")
    db.add(generation)
    db.flush()
    image_id = uuid.uuid4().hex
    image = GeneratedImage(
        id=image_id,
        generation_id=generation.id,
        org_id=org_id,
        photo_id=photo.id,
        scene_id=scene.id if scene else None,
        variation_index=variation,
        seed=1234 + variation,
        kind=kind,
        image_key=f"orgs/{org_id}/previews/{image_id}/labeled.png",
        clean_key=f"orgs/{org_id}/previews/{image_id}/clean-secret.png",
        thumb_key=f"orgs/{org_id}/previews/{image_id}/thumb.jpg",
        width=1024,
        height=768,
        label_applied=True,
    )
    db.add(image)
    db.flush()
    return image


def set_area_previews(scene: Scene, previews: dict[str, str]) -> None:
    data = dict(scene.data or default_scene_data())
    data["area_previews"] = {pid: {"image_id": iid, "set_at": "2026-10-01T10:00:00Z", "set_by": None}
                             for pid, iid in previews.items()}
    scene.data = data


def build_world(
    db: Any,
    org_id: str,
    *,
    venue: Venue | None = None,
    statuses: dict[str, str] | None = None,
    n_photos: int = 3,
    name: str = "Wedding Ayu & Budi",
) -> World:
    """Create the event world described in the module docs (committed)."""
    event = orm_event(db, org_id, venue=venue, name=name)
    client = db.get(Client, event.client_id)
    client.phone = CLIENT_PHONE
    client.email = CLIENT_EMAIL
    client.notes = "very private note"
    event.notes = "internal event note"
    venue = db.get(Venue, event.venue_id)
    venue.city = venue.city or "Jakarta"
    photos = []
    for i in range(n_photos):
        shot, label = SHOTS[i % len(SHOTS)]
        photo_id = uuid.uuid4().hex
        photos.append(
            orm_photo(
                db, venue, org_id, id=photo_id, shot_type=shot, area_label=label, sort_order=i,
                image_key=f"orgs/{org_id}/venues/{venue.id}/photos/{photo_id}/image.jpg",
                thumb_key=f"orgs/{org_id}/venues/{venue.id}/photos/{photo_id}/thumb.jpg",
            )
        )
    world = World(org_id=org_id, event=event, venue=venue, client=client, photos=photos, scenes={})
    for label, status in (statuses or DEFAULT_STATUSES).items():
        scene = orm_scene(db, event, label=label, name=f"Option {label}", status=status)
        world.scenes[label] = scene
        previews: dict[str, str] = {}
        if label == "E":
            pass
        elif label == "C":
            image = add_image(db, org_id, photos[0], scene, mode="inspiration")
            world.images[(label, 0)] = image
            previews[photos[0].id] = image.id
        else:
            for i, photo in enumerate(photos):
                image = add_image(db, org_id, photo, scene)
                world.images[(label, i)] = image
                previews[photo.id] = image.id
            if label == "A":  # an unchosen variation of the same area: never exposed
                world.hidden_images.append(add_image(db, org_id, photos[0], scene, variation=1))
        set_area_previews(scene, previews)
        data = dict(scene.data)
        data["palette"] = ["#b3001b", "#FFFFFF"] if label == "A" else []
        scene.data = data
    db.commit()
    return world


def share_url(token: str, suffix: str = "") -> str:
    return f"{API}/public/share/{token}{suffix}"


def create_link(client: Any, actor: Any, event_id: str, **body: Any) -> dict[str, Any]:
    """``POST /events/{id}/share-links`` (asserts 201)."""
    response = client.post(f"{API}/events/{event_id}/share-links", json=body, headers=actor.headers)
    assert response.status_code == 201, response.text
    return response.json()


def join(client: Any, token: str, name: str = "Ayu", role: str = "couple",
         headers: dict[str, str] | None = None) -> tuple[dict[str, Any], str]:
    """Register a voter through the public API; returns ``(voter, voter_token)``."""
    response = client.post(share_url(token, "/voters"), json={"name": name, "role": role}, headers=headers or {})
    assert response.status_code == 201, response.text
    body = response.json()
    return body["voter"], body["voter_token"]


def voter_headers(voter_token: str, **extra: str) -> dict[str, str]:
    return {"X-Voter-Token": voter_token, **extra}


# ---------------------------------------------------------------------------------------------
# self-test of the world builder
# ---------------------------------------------------------------------------------------------
def test_world_builder_shape(db, owner):
    world = build_world(db, owner.org_id)
    assert set(world.scenes) == {"A", "B", "C", "D", "E"}
    assert len(world.photos) == 3
    assert world.scene("A").data["area_previews"][world.photos[0].id]["image_id"] == world.image("A", 0).id
    assert world.scene("E").data["area_previews"] == {}
    assert world.image("C", 0).generation_id is not None
    assert world.hidden_images and world.hidden_images[0].id not in {
        e["image_id"] for e in world.scene("A").data["area_previews"].values()
    }
