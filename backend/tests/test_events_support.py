"""Shared helpers of the B6 test-suite (ORM factories for rows owned by other packages) and the check that every
error code raised by package B6 is registered in English and Indonesian with the same placeholders."""

from __future__ import annotations

import ast
import uuid
from pathlib import Path
from string import Formatter
from typing import Any

from conftest import API, orm_event, orm_item, orm_photo, orm_scene, orm_venue

BACKEND_DIR = Path(__file__).resolve().parents[1]
B6_SOURCES = [
    BACKEND_DIR / "app" / "api" / "routers" / "events.py",
    *sorted((BACKEND_DIR / "app" / "services" / "events").glob("*.py")),
]
_ERROR_CLASSES = {
    "AppError", "BadRequest", "Unauthorized", "Forbidden", "NotFound", "Conflict", "Gone", "ValidationFailed",
    "PayloadTooLarge", "UnsupportedMedia", "RateLimited", "ProviderUnavailable",
}

DIMS = {"width_m": 30.0, "length_m": 40.0, "ceiling_height_m": 8.0}
WEDDING_SHOTS = ("aisle", "entrance", "pelaminan", "ceiling")


# ---------------------------------------------------------------------------------------------
# ORM factories (rows of other packages, created directly)
# ---------------------------------------------------------------------------------------------
def make_venue(db: Any, org_id: str, *, dims: dict[str, Any] | None = DIMS, shots: tuple[str, ...] = WEDDING_SHOTS,
               **fields: Any) -> tuple[Any, list[Any]]:
    """A venue of *org_id* with one photo per shot type (``sort_order`` = position in *shots*)."""
    venue = orm_venue(db, org_id, dimensions=dict(dims or {}), **fields)
    photos = [orm_photo(db, venue, org_id, shot_type=shot, sort_order=index) for index, shot in enumerate(shots)]
    return venue, photos


def make_zone(db: Any, photo: Any, label: str = "aisle") -> Any:
    from app.db.models import Zone

    zone = Zone(photo_id=photo.id, label=label, mask_key=f"orgs/x/zones/{uuid.uuid4().hex}.png")
    db.add(zone)
    db.flush()
    return zone


def make_image(db: Any, org_id: str, photo: Any, scene: Any | None, *, kind: str = "preview",
               status: str = "succeeded", generation: bool = True, deleted: bool = False,
               variation_index: int = 0, gen: Any | None = None, with_file: bytes | None = None) -> Any:
    """A GeneratedImage (B5 table) for *photo* / *scene* (with a Generation of *status*)."""
    from app.core.timeutil import utcnow
    from app.db.models import GeneratedImage, Generation

    if generation and gen is None:
        gen = Generation(org_id=org_id, photo_id=photo.id, scene_id=scene.id if scene else None, mode="catalog",
                         status=status)
        db.add(gen)
        db.flush()
    image_id = uuid.uuid4().hex
    image = GeneratedImage(
        id=image_id,
        generation_id=gen.id if gen is not None else None,
        org_id=org_id,
        photo_id=photo.id,
        scene_id=scene.id if scene else None,
        variation_index=variation_index,
        kind=kind,
        image_key=f"orgs/{org_id}/previews/{image_id}/image.jpg",
        clean_key=f"orgs/{org_id}/previews/{image_id}/clean.jpg",
        thumb_key=f"orgs/{org_id}/previews/{image_id}/thumb.jpg",
        width=1024,
        height=768,
        deleted_at=utcnow() if deleted else None,
    )
    db.add(image)
    db.flush()
    if with_file is not None:
        from app.storage import get_storage

        get_storage().put(image.thumb_key, with_file, "image/jpeg")
        get_storage().put(image.image_key, with_file, "image/jpeg")
    return image


def make_theme(db: Any, org_id: str | None = None, **fields: Any) -> Any:
    from app.db.models import Theme

    theme = Theme(
        org_id=org_id,
        key=fields.pop("key", f"test-theme-{uuid.uuid4().hex[:8]}"),
        name=fields.pop("name", {"en": "Red Romance", "id": "Romansa Merah"}),
        palette=fields.pop("palette", [{"hex": "#b3001b", "role": "primary", "name": "Merah"},
                                       {"hex": "#FFFFFF", "role": "neutral", "name": "Putih"}]),
        elements=fields.pop("elements", {"pelaminan": [{"element": "flowers", "params": {"density": "high"},
                                                         "catalog_item_ids": [], "notes": ""}]}),
        mood=fields.pop("mood", "day"),
        **fields,
    )
    db.add(theme)
    db.flush()
    return theme


def make_brief(db: Any, org_id: str, **fields: Any) -> Any:
    from app.db.models import DesignBrief

    brief = DesignBrief(
        org_id=org_id,
        source_text=fields.pop("source_text", "tema merah"),
        locale="id",
        structured=fields.pop("structured", {"version": 1, "title": "Red Romance", "theme_key": "red_romance",
                                             "palette": [{"hex": "#B3001B", "role": "primary", "name": "Merah"}]}),
        source=fields.pop("source", "rules"),
        **fields,
    )
    db.add(brief)
    db.flush()
    return brief


def share_venue(db: Any, venue: Any, org_id: str, permission: str) -> Any:
    from app.db.models import VenueShare

    share = VenueShare(venue_id=venue.id, org_id=org_id, permission=permission)
    db.add(share)
    db.flush()
    return share


def make_voter(db: Any, event: Any, name: str, *, link: Any | None = None) -> tuple[Any, Any]:
    from app.core.ids import new_token
    from app.core.security import hash_token
    from app.db.models import ShareLink, Voter

    if link is None:
        link = ShareLink(event_id=event.id, org_id=event.org_id, token=new_token(32))
        db.add(link)
        db.flush()
    voter = Voter(share_link_id=link.id, event_id=event.id, name=name, role="parent",
                  token_hash=hash_token(new_token(32)))
    db.add(voter)
    db.flush()
    return link, voter


def place(db: Any, scene: Any, item: Any, **fields: Any) -> Any:
    from app.db.models import PlacedItem

    placed = PlacedItem(scene_id=scene.id, catalog_item_id=item.id, **fields)
    db.add(placed)
    db.flush()
    return placed


# ---------------------------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------------------------
def api_client(client: Any, actor: Any, **fields: Any) -> dict[str, Any]:
    payload = {"name": "Ayu Lestari", "partner_name": "Budi Santoso", "phone": "0812-3456-7890",
               "email": "ayu@example.com", "consent_pdp": True}
    payload.update(fields)
    response = client.post(f"{API}/clients", json=payload, headers=actor.headers)
    assert response.status_code == 201, response.text
    return response.json()


def api_event(client: Any, actor: Any, *, client_id: str, venue_id: str, **fields: Any) -> dict[str, Any]:
    payload = {"client_id": client_id, "venue_id": venue_id, "name": "Wedding Ayu & Budi",
               "event_type": "wedding", "event_date": "2027-05-01", "guest_count": 300}
    payload.update(fields)
    response = client.post(f"{API}/events", json=payload, headers=actor.headers)
    assert response.status_code == 201, response.text
    return response.json()


def api_scene(client: Any, actor: Any, event_id: str, **fields: Any) -> dict[str, Any]:
    response = client.post(f"{API}/events/{event_id}/scenes", json=fields, headers=actor.headers)
    assert response.status_code == 201, response.text
    return response.json()


def scene_world(db: Any, org_id: str, **venue_kwargs: Any) -> dict[str, Any]:
    """Venue (30 × 40 m, wedding photos) + client + event + catalog item, committed."""
    venue, photos = make_venue(db, org_id, **venue_kwargs)
    event = orm_event(db, org_id, venue)
    item = orm_item(db, org_id)
    db.commit()
    return {"venue": venue, "photos": photos, "event": event, "item": item}


# ---------------------------------------------------------------------------------------------
# bilingual error codes of package B6
# ---------------------------------------------------------------------------------------------
def _raised_codes(source: str) -> set[str]:
    codes: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
        if name not in _ERROR_CLASSES:
            continue
        if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            codes.add(node.args[0].value)
    return codes


def test_every_b6_error_code_is_bilingual() -> None:
    from app.core.i18n import load_message_modules, messages_snapshot

    load_message_modules()
    catalogue = messages_snapshot()
    codes: set[str] = set()
    for path in B6_SOURCES:
        codes |= _raised_codes(path.read_text(encoding="utf-8"))
    assert len(codes) > 25
    missing = sorted(code for code in codes if code not in catalogue)
    assert not missing, f"unregistered error codes: {missing}"
    for code in codes:
        assert catalogue[code].get("en") and catalogue[code].get("id"), code


def test_b6_messages_have_matching_placeholders() -> None:
    from app.i18n.events import MESSAGES

    for key, translations in MESSAGES.items():
        assert set(translations) == {"en", "id"}, key
        names = {loc: sorted({f for _, f, _, _ in Formatter().parse(text) if f}) for loc, text in translations.items()}
        assert names["en"] == names["id"], key


def test_fit_report_reason_messages_exist() -> None:
    from app.core.i18n import has_message

    for reason in ("no_matching_photo", "item_unavailable", "item_archived", "invalid_placement", "variant_unavailable",
                   "target_dimensions_missing", "source_dimensions_missing", "clamped", "theme_unavailable",
                   "venue_not_accessible"):
        assert has_message(f"events.fit.{reason}"), reason


__all__ = [
    "DIMS",
    "api_client",
    "api_event",
    "api_scene",
    "make_brief",
    "make_image",
    "make_theme",
    "make_venue",
    "make_voter",
    "make_zone",
    "orm_scene",
    "place",
    "scene_world",
    "share_venue",
]
