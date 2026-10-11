"""Theme studio API (package B3): themes CRUD & presets, briefs GET/PATCH, reference images (DV-FR-20/22/27)."""

from __future__ import annotations

import io
import json

import numpy as np
import pytest
from conftest import API, orm_event, orm_item, orm_scene
from PIL import Image
from sqlalchemy import func, select

from app.core.config import reset_settings
from app.core.errors import ProviderUnavailable
from app.db.models import AuditLog, DesignBrief, ReferenceImage, Theme
from app.imaging.io import decode_image
from app.services.themes.presets import ADAT_PRESET_KEYS, PRESET_KEYS
from app.storage import get_storage


# ---------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------
def _themes(client, actor, **params):
    response = client.get(f"{API}/themes", params={"limit": 200, **params}, headers=actor.headers)
    assert response.status_code == 200, response.text
    return response.json()


def _preset_id(client, actor, key: str) -> str:
    return next(t["id"] for t in _themes(client, actor, scope="presets")["items"] if t["key"] == key)


def _theme_body(**overrides):
    body = {
        "name": {"en": "Ballroom Blush", "id": "Ballroom Blush"},
        "description": {"en": "Soft blush with ivory", "id": "Blush lembut dengan gading"},
        "palette": [{"hex": "#f4c2c2", "role": "primary"}, {"hex": "fff", "role": "neutral", "name": "Ivory"}],
        "elements": {"pelaminan": [{"element": "backdrop", "params": {"style": "floral_wall", "color_hex": "#F4C2C2"}}],
                     "chairs": [{"element": "chair", "params": {"style": "Tiffany", "color_hex": "#d4af37"}}]},
        "mood": "evening",
        "flowers": [{"type": "rose", "color_hex": "#F4C2C2", "density": "high"}],
        "style_tags": ["Romantic", "garden party"],
        "materials": ["satin", "gold metal"],
    }
    body.update(overrides)
    return body


def _png(rgb: np.ndarray) -> bytes:
    buffer = io.BytesIO()
    Image.fromarray(rgb).save(buffer, format="PNG")
    return buffer.getvalue()


def _blocks(spec: list[tuple[str, float]], size: int = 240) -> np.ndarray:
    """Vertical color bands; ``spec`` = [(hex, fraction)]."""
    img = np.zeros((size, size, 3), dtype=np.uint8)
    x = 0
    for i, (hex_color, fraction) in enumerate(spec):
        width = size - x if i == len(spec) - 1 else int(round(size * fraction))
        rgb = tuple(int(hex_color[k: k + 2], 16) for k in (1, 3, 5))
        img[:, x: x + width] = rgb
        x += width
    return img


def _upload(client, actor, data: bytes, name: str = "ref.png", mime: str = "image/png"):
    return client.post(f"{API}/references", files={"file": (name, data, mime)}, headers=actor.headers)


def _no_keys(payload) -> None:
    """Storage keys only ever appear inside signed ``/files/…?exp=…&sig=…`` URLs."""
    text = json.dumps(payload)
    assert "image_key" not in text and "thumb_key" not in text

    def walk(value) -> None:
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str) and "orgs/" in value:
            assert value.startswith("/files/orgs/") and "sig=" in value and "exp=" in value, value

    walk(payload)


# ---------------------------------------------------------------------------------------------
# themes & presets
# ---------------------------------------------------------------------------------------------
def test_list_returns_all_presets_with_bilingual_content(client, owner) -> None:
    body = _themes(client, owner)
    keys = [t["key"] for t in body["items"]]
    assert set(PRESET_KEYS) <= set(keys) and body["total"] >= 15
    for theme in body["items"]:
        assert theme["is_preset"] and theme["org_id"] is None
        assert theme["name"]["en"] and theme["name"]["id"] and theme["description"]["id"]
        assert 2 <= len(theme["palette"]) <= 7
        assert all(c["name_i18n"]["en"] and c["name_i18n"]["id"] for c in theme["palette"])
        assert theme["review_status"] == ("needs_review" if theme["key"] in ADAT_PRESET_KEYS else "approved")
        _no_keys(theme)
    sort_orders = [t["sort_order"] for t in body["items"]]
    assert sort_orders == sorted(sort_orders)


def test_list_filters_adat_query_scope_and_pagination(client, owner) -> None:
    jawa = _themes(client, owner, adat="Jawa")
    assert [t["key"] for t in jawa["items"]] == ["adat_jawa"] and jawa["items"][0]["adat"] == "jawa"
    assert "adat_jawa" in [t["key"] for t in _themes(client, owner, q="gebyok")["items"]]
    assert [t["key"] for t in _themes(client, owner, q="songket marawa")["items"]] == ["adat_minang"]
    assert _themes(client, owner, scope="org")["total"] == 0
    page = client.get(f"{API}/themes", params={"limit": 5, "offset": 5}, headers=owner.headers).json()
    assert page["limit"] == 5 and page["offset"] == 5 and len(page["items"]) == 5 and page["total"] >= 15
    assert client.get(f"{API}/themes", params={"scope": "nope"}, headers=owner.headers).status_code == 422


def test_theme_names_and_notes_follow_the_request_locale(client, owner) -> None:
    jawa_id = _preset_id(client, owner, "adat_jawa")
    en = client.get(f"{API}/themes/{jawa_id}", headers={**owner.headers, "Accept-Language": "en"}).json()
    id_ = client.get(f"{API}/themes/{jawa_id}", headers={**owner.headers, "Accept-Language": "id"}).json()
    assert en["palette"][0]["name"] == "Sogan brown" and id_["palette"][0]["name"] == "Cokelat sogan"
    backdrop_en = en["elements"]["pelaminan"][0]
    backdrop_id = id_["elements"]["pelaminan"][0]
    assert backdrop_en["params"]["style"] == "carved_gebyok"
    assert "gebyok" in backdrop_en["notes"].lower() and backdrop_en["notes"] != backdrop_id["notes"]
    assert backdrop_id["notes_i18n"]["id"] == backdrop_id["notes"]


def test_presets_are_read_only(client, owner) -> None:
    preset_id = _preset_id(client, owner, "red_romance")
    response = client.patch(f"{API}/themes/{preset_id}", json={"mood": "day"}, headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "themes.preset_read_only"
    response = client.delete(f"{API}/themes/{preset_id}", headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "themes.preset_read_only"


def test_theme_crud_clone_and_audit(client, owner, db) -> None:
    created = client.post(f"{API}/themes", json=_theme_body(), headers=owner.headers)
    assert created.status_code == 201, created.text
    theme = created.json()
    assert theme["key"] == "ballroom_blush" and theme["org_id"] == owner.org_id and not theme["is_preset"]
    assert [c["hex"] for c in theme["palette"]] == ["#F4C2C2", "#FFFFFF"]
    assert theme["style_tags"] == ["romantic", "garden_party"] and theme["review_status"] == "approved"
    assert theme["elements"]["chair"][0]["params"] == {"style": "tiffany", "color_hex": "#D4AF37"}
    # duplicate explicit key → 409, generated keys get a suffix
    dup = client.post(f"{API}/themes", json=_theme_body(key="ballroom_blush"), headers=owner.headers)
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "themes.key_taken"
    again = client.post(f"{API}/themes", json=_theme_body(), headers=owner.headers).json()
    assert again["key"] == "ballroom_blush_2"
    # clone a preset and override a few fields
    jawa_id = _preset_id(client, owner, "adat_jawa")
    clone = client.post(f"{API}/themes", json={"source_theme_id": jawa_id, "name": {"id": "Jawa Kami"}},
                        headers=owner.headers)
    assert clone.status_code == 201, clone.text
    cloned = clone.json()
    assert cloned["name"] == {"en": "Jawa Kami", "id": "Jawa Kami"} and cloned["adat"] == "jawa"
    assert cloned["elements"]["pelaminan"][0]["params"]["style"] == "carved_gebyok"
    assert cloned["review_status"] == "approved" and not cloned["is_preset"]
    # update + clear adat
    patched = client.patch(f"{API}/themes/{cloned['id']}", json={"adat": None, "mood": "day",
                                                                  "name": {"en": "Our Java", "id": "Jawa Kami"}},
                           headers=owner.headers)
    assert patched.status_code == 200, patched.text
    assert patched.json()["adat"] is None and patched.json()["mood"] == "day"
    assert patched.json()["name"]["en"] == "Our Java"
    # org themes listed first
    listed = _themes(client, owner)["items"]
    assert [t["is_preset"] for t in listed[:3]] == [False, False, False]
    assert _themes(client, owner, scope="org")["total"] == 3
    # delete (audited)
    deleted = client.delete(f"{API}/themes/{theme['id']}", headers=owner.headers)
    assert deleted.status_code == 200 and deleted.json() == {"ok": True}
    assert client.get(f"{API}/themes/{theme['id']}", headers=owner.headers).status_code == 404
    db.expire_all()
    assert db.scalar(select(func.count(AuditLog.id)).where(AuditLog.action == "theme.delete",
                                                           AuditLog.entity_id == theme["id"])) == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"palette": [{"hex": "#FFFFFF", "role": "primary"}]},
        {"palette": [{"hex": f"#{i}{i}{i}{i}{i}{i}", "role": "accent"} for i in range(8)]},
        {"palette": [{"hex": "#GGGGGG", "role": "primary"}, {"hex": "#FFFFFF", "role": "neutral"}]},
        {"palette": [{"hex": "#B3001B", "role": "hero"}, {"hex": "#FFFFFF", "role": "neutral"}]},
        {"elements": {"pelaminan": [{"element": "fountain", "params": {}}]}},
        {"elements": {"pelaminan": [{"element": "backdrop", "params": {"style": "volcano"}}]}},
        {"elements": {"pelaminan": [{"element": "backdrop", "params": {"sparkle": True}}]}},
        {"elements": {"rooftop": [{"element": "backdrop", "params": {}}]}},
        {"elements": {"aisle": [{"element": "aisle_runner", "params": {"width_m": 9}}]}},
        {"flowers": [{"type": "cactus"}]},
        {"mood": "midnight"},
        {"name": {"en": "", "id": ""}},
        {"unexpected": 1},
    ],
)
def test_theme_validation_errors(client, owner, overrides) -> None:
    response = client.post(f"{API}/themes", json=_theme_body(**overrides), headers=owner.headers)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "validation_error"


def test_theme_requires_name_and_palette_without_source(client, owner) -> None:
    response = client.post(f"{API}/themes", json={"name": {"en": "Only name"}}, headers=owner.headers)
    assert response.status_code == 422
    response = client.post(f"{API}/themes", json={"palette": _theme_body()["palette"]}, headers=owner.headers)
    assert response.status_code == 422


def test_theme_permissions_and_cross_org(client, owner, other_org, make_member) -> None:
    crew, sales, designer = make_member("crew"), make_member("sales"), make_member("designer")
    for actor in (crew, sales):
        response = client.post(f"{API}/themes", json=_theme_body(), headers=actor.headers)
        assert response.status_code == 403 and response.json()["error"]["code"] == "auth.forbidden"
    assert client.get(f"{API}/themes", headers=crew.headers).status_code == 200
    created = client.post(f"{API}/themes", json=_theme_body(), headers=designer.headers)
    assert created.status_code == 201
    theme_id = created.json()["id"]
    assert client.delete(f"{API}/themes/{theme_id}", headers=crew.headers).status_code == 403
    # another organization never sees it (404, not 403) but sees the presets
    for method in ("get", "patch", "delete"):
        kwargs = {"json": {"mood": "day"}} if method == "patch" else {}
        response = getattr(client, method)(f"{API}/themes/{theme_id}", headers=other_org.headers, **kwargs)
        assert response.status_code == 404 and response.json()["error"]["code"] == "themes.not_found"
    assert theme_id not in [t["id"] for t in _themes(client, other_org)["items"]]
    assert client.get(f"{API}/themes/{_preset_id(client, owner, 'boho')}", headers=other_org.headers).status_code == 200
    assert client.get(f"{API}/themes/unknown", headers=owner.headers).status_code == 404
    assert client.get(f"{API}/themes", headers={}).status_code == 401


def test_theme_catalog_ids_of_other_orgs_are_dropped(client, owner, other_org, db) -> None:
    mine = orm_item(db, owner.org_id, name="Pink Rose Wall", category="backdrop")
    foreign = orm_item(db, other_org.org_id, name="Foreign Arch")
    db.commit()
    body = _theme_body(elements={"pelaminan": [{"element": "backdrop", "params": {"style": "floral_wall"},
                                                "catalog_item_ids": [mine.id, foreign.id, "missing"]}]})
    response = client.post(f"{API}/themes", json=body, headers=owner.headers)
    assert response.status_code == 201, response.text
    assert response.json()["elements"]["pelaminan"][0]["catalog_item_ids"] == [mine.id]


def test_theme_reference_images_become_cover(client, owner, other_org) -> None:
    ref = _upload(client, owner, _png(_blocks([("#B3001B", 0.6), ("#FFFFFF", 0.4)]))).json()
    response = client.post(f"{API}/themes", json=_theme_body(reference_image_ids=[ref["id"]]), headers=owner.headers)
    assert response.status_code == 201, response.text
    theme = response.json()
    assert theme["cover_url"].startswith("/files/") and len(theme["reference_image_urls"]) == 1
    _no_keys(theme)
    foreign = client.post(f"{API}/themes", json=_theme_body(reference_image_ids=[ref["id"]]), headers=other_org.headers)
    assert foreign.status_code == 404 and foreign.json()["error"]["code"] == "themes.reference_not_found"


# ---------------------------------------------------------------------------------------------
# briefs: from-theme, GET, PATCH
# ---------------------------------------------------------------------------------------------
def _from_theme(client, actor, key: str, **extra):
    theme_id = _preset_id(client, actor, key)
    response = client.post(f"{API}/briefs/from-theme", json={"theme_id": theme_id, **extra}, headers=actor.headers)
    assert response.status_code == 201, response.text
    return response.json()


def test_brief_from_theme_and_get(client, owner, other_org, make_member, db) -> None:
    brief = _from_theme(client, owner, "white_gold_classic")
    assert brief["source"] == "preset" and brief["model"] is None and brief["theme_id"]
    structured = brief["structured"]
    assert structured["theme_key"] == "white_gold_classic" and structured["source"] == "preset"
    assert structured["locale"] == "id" and structured["title"] == "Klasik Putih & Emas"
    assert structured["palette"][0] == {"hex": "#FFFFFF", "role": "primary", "name": "Putih bersih"}
    assert structured["lighting"]["chandeliers"] is True and structured["mood"] == "evening"
    crew = make_member("crew")
    got = client.get(f"{API}/briefs/{brief['id']}", headers=crew.headers)
    assert got.status_code == 200 and got.json()["structured"] == structured
    foreign = client.get(f"{API}/briefs/{brief['id']}", headers=other_org.headers)
    assert foreign.status_code == 404 and foreign.json()["error"]["code"] == "themes.brief_not_found"
    sales = make_member("sales")
    theme_id = _preset_id(client, owner, "boho")
    denied = client.post(f"{API}/briefs/from-theme", json={"theme_id": theme_id}, headers=sales.headers)
    assert denied.status_code == 403
    english = client.post(f"{API}/briefs/from-theme", json={"theme_id": theme_id, "locale": "en"},
                          headers=owner.headers).json()
    assert english["locale"] == "en" and english["structured"]["title"] == "Boho"
    assert english["structured"]["palette"][0]["name"] == "Terracotta"


def test_corporate_brand_uses_org_brand_colors(client, owner) -> None:
    neutral = _from_theme(client, owner, "corporate_brand")["structured"]
    assert neutral["palette"][0]["hex"] == "#1F2A44"
    assert any("warna brand" in w for w in neutral["warnings"])
    response = client.patch(f"{API}/org", json={"brand_colors": ["#E30613", "#003DA5"]}, headers=owner.headers)
    assert response.status_code == 200, response.text
    branded = _from_theme(client, owner, "corporate_brand")["structured"]
    assert [p["hex"] for p in branded["palette"][:2]] == ["#E30613", "#003DA5"]
    assert branded["palette"][0]["role"] == "primary" and branded["warnings"] == []
    stage = {e["element"]: e["params"] for e in branded["zones"]["stage"]["elements"]}
    assert stage["backdrop"]["color_hex"] == "#E30613" and stage["lighting"]["uplight_hex"] == "#003DA5"


def test_patch_brief_validates_and_propagates_palette(client, owner, make_member) -> None:
    brief = _from_theme(client, owner, "white_gold_classic")
    structured = brief["structured"]
    structured["palette"][0]["hex"] = "#f4c2c2"  # white → blush
    structured["palette"][0]["name"] = ""
    response = client.patch(f"{API}/briefs/{brief['id']}", json={"structured": structured, "source_text": "blush"},
                            headers=owner.headers)
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["source"] == "manual" and updated["structured"]["source"] == "manual"
    assert updated["source_text"] == "blush"
    palette = updated["structured"]["palette"]
    assert palette[0]["hex"] == "#F4C2C2" and palette[0]["name"] == "Merah muda lembut"
    pelaminan = updated["structured"]["zones"]["pelaminan"]["elements"]
    assert pelaminan[0]["params"]["color_hex"] == "#F4C2C2"  # backdrop followed the palette
    assert all(f["color_hex"] != "#FFFFFF" for f in updated["structured"]["flowers"])
    # without propagation only the palette changes
    again = updated["structured"]
    again["palette"][0]["hex"] = "#B3001B"
    response = client.patch(f"{API}/briefs/{brief['id']}", json={"structured": again, "propagate_palette": False},
                            headers=owner.headers)
    assert response.json()["structured"]["zones"]["pelaminan"]["elements"][0]["params"]["color_hex"] == "#F4C2C2"
    sales = make_member("sales")
    assert client.patch(f"{API}/briefs/{brief['id']}", json={"structured": again},
                        headers=sales.headers).status_code == 403


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s.update(palette=s["palette"][:1]),
        lambda s: s.update(palette=s["palette"] * 3),
        lambda s: s["palette"][0].update(hex="nope"),
        lambda s: s["palette"][0].update(role="hero"),
        lambda s: s["flowers"].append({"type": "cactus"}),
        lambda s: s.update(mood="midnight"),
        lambda s: s["zones"].update(rooftop={"elements": []}),
        lambda s: s["zones"]["pelaminan"]["elements"][0]["params"].update(style="volcano"),
        lambda s: s["zones"]["pelaminan"]["elements"][0]["params"].update(glitter=True),
        lambda s: s["lighting"].update(intensity="blinding"),
        lambda s: s.update(version=2),
        lambda s: s.update(extra_field=1),
        lambda s: s["catalog_matches"].append({"item_id": "x", "quantity_hint": 0}),
    ],
)
def test_patch_brief_rejects_invalid_structures(client, owner, mutate) -> None:
    brief = _from_theme(client, owner, "white_gold_classic")
    structured = brief["structured"]
    mutate(structured)
    response = client.patch(f"{API}/briefs/{brief['id']}", json={"structured": structured}, headers=owner.headers)
    assert response.status_code == 422, response.text


def test_patch_brief_drops_foreign_catalog_ids_and_normalizes(client, owner, other_org, db) -> None:
    mine = orm_item(db, owner.org_id, name="Gold Tiffany Chair", category="chair")
    foreign = orm_item(db, other_org.org_id, name="Foreign Arch")
    concept = orm_item(db, owner.org_id, name="Concept Arch", is_concept=True)
    db.commit()
    brief = _from_theme(client, owner, "white_gold_classic")
    structured = brief["structured"]
    structured["catalog_matches"] = [
        {"item_id": mine.id, "variant_id": None, "reason": "chairs", "zone": "chairs", "quantity_hint": 10},
        {"item_id": foreign.id, "reason": "foreign"},
        {"item_id": concept.id, "reason": "concept"},
    ]
    structured["zones"]["Chairs"] = {"elements": [{"element": "chair", "params": {"style": "tiffany"},
                                                   "catalog_item_ids": [mine.id, foreign.id]}]}
    response = client.patch(f"{API}/briefs/{brief['id']}", json={"structured": structured}, headers=owner.headers)
    assert response.status_code == 200, response.text
    result = response.json()["structured"]
    assert [m["item_id"] for m in result["catalog_matches"]] == [mine.id]
    assert result["catalog_matches"][0]["zone"] == "chair"
    assert result["zones"]["chair"]["elements"][-1]["catalog_item_ids"] == [mine.id]
    assert sum(1 for w in result["warnings"] if foreign.id in w or concept.id in w) == 2


def test_brief_linked_scene_revision_and_conflict(client, owner, other_org, db) -> None:
    event = orm_event(db, owner.org_id)
    scene = orm_scene(db, event)
    db.commit()
    brief = _from_theme(client, owner, "rustic_greenery", scene_id=scene.id, base_revision=0)
    assert brief["scene_id"] == scene.id and brief["event_id"] == event.id and brief["scene_revision"] == 1
    db.expire_all()
    assert scene.brief_id == brief["id"] and scene.revision == 1 and scene.theme_id == brief["theme_id"]
    stale = client.post(f"{API}/briefs/from-theme", json={"theme_id": brief["theme_id"], "scene_id": scene.id,
                                                          "base_revision": 0}, headers=owner.headers)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "scene.revision_conflict"
    assert stale.json()["error"]["details"]["scene"]["revision"] == 1
    patched = client.patch(f"{API}/briefs/{brief['id']}", json={"structured": brief["structured"], "base_revision": 1},
                           headers=owner.headers)
    assert patched.status_code == 200 and patched.json()["scene_revision"] == 2
    conflict = client.patch(f"{API}/briefs/{brief['id']}", json={"structured": brief["structured"],
                                                                 "base_revision": 1}, headers=owner.headers)
    assert conflict.status_code == 409
    # scene / event of another organization → 404; mismatching event → 422
    other_event = orm_event(db, other_org.org_id)
    other_scene = orm_scene(db, other_event)
    db.commit()
    for payload, code in (({"scene_id": other_scene.id}, "scene.not_found"),
                          ({"event_id": other_event.id}, "event.not_found")):
        response = client.post(f"{API}/briefs/from-theme", json={"theme_id": brief["theme_id"], **payload},
                               headers=owner.headers)
        assert response.status_code == 404 and response.json()["error"]["code"] == code
    second_event = orm_event(db, owner.org_id)
    db.commit()
    mismatch = client.post(f"{API}/briefs/from-theme", json={"theme_id": brief["theme_id"], "scene_id": scene.id,
                                                             "event_id": second_event.id}, headers=owner.headers)
    assert mismatch.status_code == 422 and mismatch.json()["error"]["code"] == "themes.scene_event_mismatch"


def test_deleted_scene_is_not_linkable(client, owner, db) -> None:
    from app.core.timeutil import utcnow

    event = orm_event(db, owner.org_id)
    scene = orm_scene(db, event, deleted_at=utcnow())
    db.commit()
    theme_id = _preset_id(client, owner, "boho")
    response = client.post(f"{API}/briefs/from-theme", json={"theme_id": theme_id, "scene_id": scene.id},
                           headers=owner.headers)
    assert response.status_code == 404 and response.json()["error"]["code"] == "scene.not_found"


# ---------------------------------------------------------------------------------------------
# reference images (DV-FR-27)
# ---------------------------------------------------------------------------------------------
def test_reference_upload_extracts_palette_and_cues(client, owner, other_org, make_member, db) -> None:
    rgb = _blocks([("#B3001B", 0.5), ("#D4AF37", 0.3), ("#FFFFFF", 0.2)])
    response = _upload(client, owner, _png(rgb))
    assert response.status_code == 201, response.text
    ref = response.json()
    _no_keys(ref)
    assert ref["image_url"].startswith("/files/") and ref["thumb_url"].startswith("/files/")
    assert ref["width"] == 240 and ref["height"] == 240 and ref["source"] == "upload"
    hexes = {c["hex"]: c for c in ref["palette"]}
    assert 1 <= len(ref["palette"]) <= 6
    red = min(ref["palette"], key=lambda c: abs(int(c["hex"][1:3], 16) - 0xB3) + int(c["hex"][3:5], 16))
    assert red["role"] == "primary" and red["fraction"] == pytest.approx(0.5, abs=0.05)
    assert any(c["role"] == "metallic" for c in hexes.values()) and any(c["role"] == "neutral" for c in hexes.values())
    assert all(c["name_i18n"]["en"] and c["name_i18n"]["id"] for c in ref["palette"])
    assert ref["privacy"] == {"faces": 0, "persons": 0, "masked": True, "method": ref["privacy"]["method"]}
    assert ref["cues"]["source"] == "rules" and "luxury" in ref["cues"]["style_tags"]
    assert "gold metal" in ref["cues"]["materials"]
    # read back: same org (any role) ok, other org 404
    crew = make_member("crew")
    got = client.get(f"{API}/references/{ref['id']}", headers=crew.headers)
    assert got.status_code == 200 and got.json()["palette"] == ref["palette"]
    foreign = client.get(f"{API}/references/{ref['id']}", headers=other_org.headers)
    assert foreign.status_code == 404 and foreign.json()["error"]["code"] == "themes.reference_not_found"
    assert _upload(client, crew, _png(rgb)).status_code == 403
    db.expire_all()
    row = db.get(ReferenceImage, ref["id"])
    assert row.org_id == owner.org_id and row.created_by == owner.user_id
    assert get_storage().exists(row.image_key) and get_storage().exists(row.thumb_key)


def test_reference_faces_are_masked_before_storage(client, owner, db) -> None:
    from skimage import data

    original = data.astronaut()
    response = _upload(client, owner, _png(original))
    assert response.status_code == 201, response.text
    ref = response.json()
    assert ref["privacy"]["faces"] >= 1 and ref["privacy"]["masked"] is True
    db.expire_all()
    row = db.get(ReferenceImage, ref["id"])
    stored = decode_image(get_storage().get(row.image_key))
    assert stored.shape == original.shape
    face = next(d for d in row.cues["privacy"]["detections"] if d["kind"] == "face")
    x, y, w, h = (int(round(v * 512)) for v in face["box"])
    before = original[y: y + h, x: x + w].astype(float).std()
    after = stored[y: y + h, x: x + w].astype(float).std()
    assert after < before / 2


def test_reference_not_stored_when_privacy_is_unavailable(client, owner, db, monkeypatch) -> None:
    def unavailable(*args, **kwargs):
        raise ProviderUnavailable("privacy.unavailable")

    monkeypatch.setattr("app.services.privacy.mask_people", unavailable)
    response = _upload(client, owner, _png(_blocks([("#B3001B", 1.0)])))
    assert response.status_code == 503 and response.json()["error"]["code"] == "privacy.unavailable"
    db.expire_all()
    assert db.scalar(select(func.count(ReferenceImage.id))) == 0
    from app.core.config import get_settings

    root = get_settings().STORAGE_DIR
    assert not any(p.is_file() for p in root.rglob("*")) if root.exists() else True


def test_reference_rejects_wrong_type_empty_and_too_large(client, owner, monkeypatch) -> None:
    text = _upload(client, owner, b"this is not an image", "notes.txt", "text/plain")
    assert text.status_code == 415
    gif = io.BytesIO()
    Image.new("RGB", (64, 64), (200, 0, 0)).save(gif, format="GIF")
    assert _upload(client, owner, gif.getvalue(), "a.gif", "image/gif").status_code == 415
    assert _upload(client, owner, b"", "empty.png").status_code == 415
    missing = client.post(f"{API}/references", data={"source": "upload"}, headers=owner.headers)
    assert missing.status_code == 422
    monkeypatch.setenv("MAX_UPLOAD_MB", "1")
    reset_settings()
    noise = np.random.default_rng(0).integers(0, 255, (800, 800, 3), dtype=np.uint8)
    big = _upload(client, owner, _png(noise))
    assert big.status_code == 413 and big.json()["error"]["code"] == "payload_too_large"


def test_reference_greenery_and_wood_cues(client, owner) -> None:
    greenery = _upload(client, owner, _png(_blocks([("#2E7D32", 0.6), ("#9CAF88", 0.2), ("#FFFFFF", 0.2)]))).json()
    assert "greenery" in greenery["cues"]["style_tags"] and "mixed_greenery" in greenery["cues"]["flowers"]
    assert greenery["cues"]["stats"]["greenery_ratio"] > 0.5
    wood = _upload(client, owner, _png(_blocks([("#8B5A2B", 0.6), ("#F5F0E6", 0.4)]))).json()
    assert "rustic" in wood["cues"]["style_tags"] and "wood" in wood["cues"]["materials"]
    dark = _upload(client, owner, _png(_blocks([("#1A1A2E", 0.7), ("#FFB347", 0.3)]))).json()
    assert dark["cues"]["mood"] == "evening" and "lighting" in dark["cues"]["elements"]
    pastel = _upload(client, owner, _png(_blocks([("#F4C2C2", 0.5), ("#FFF5E1", 0.3), ("#C8A2C8", 0.2)]))).json()
    assert pastel["cues"]["mood"] == "day" and pastel["cues"]["tone"] == "pastel"


def test_brief_from_reference_only_contains_hints(client, owner, db) -> None:
    ref = _upload(client, owner, _png(_blocks([("#2E7D32", 0.6), ("#FFFFFF", 0.4)]))).json()
    response = client.post(f"{API}/briefs/parse", json={"text": "dekorasi untuk resepsi", "reference_image_id": ref["id"]},
                           headers=owner.headers)
    assert response.status_code == 201, response.text
    structured = response.json()["structured"]
    assert any(abs(int(p["hex"][3:5], 16) - 0x7D) < 30 and p["hex"][1:3] < "60" for p in structured["palette"])
    assert "greenery" in structured["style_tags"]
    db.expire_all()
    assert db.scalar(select(func.count(DesignBrief.id))) == 1
    assert db.scalar(select(func.count(Theme.id)).where(Theme.org_id.is_(None))) == 15
