"""Theme presets (DV-FR-20): idempotent start-up seeding, validity and cultural content of all 15 presets."""

from __future__ import annotations

import pytest
from sqlalchemy import delete, func, select

from app.core.hooks import registered_hooks
from app.db.models import Theme
from app.schemas.themes import DesignBriefStructured, FlowerSpec, ThemeElementIn, ThemePaletteColorIn
from app.services.themes.builder import theme_to_structured
from app.services.themes.presets import ADAT_PRESET_KEYS, CORPORATE_KEY, PRESET_KEYS, PRESETS
from app.services.themes.seed import seed_theme_presets
from app.services.themes.themes import preset_theme
from app.services.themes.vocab import ADAT, MATERIALS, STYLE_TAGS, ZONE_BY_KEY

EXPECTED_KEYS = {
    "white_gold_classic", "red_romance", "rustic_greenery", "modern_minimalist", "boho", "garden_party",
    "adat_jawa", "adat_sunda", "adat_minang", "adat_batak", "adat_bali", "adat_betawi", "adat_bugis",
    "sangjit_red_gold", "corporate_brand",
}


def _global_count(db) -> int:
    return db.scalar(select(func.count(Theme.id)).where(Theme.org_id.is_(None))) or 0


def test_fifteen_presets_and_startup_hook_registered() -> None:
    assert set(PRESET_KEYS) == EXPECTED_KEYS and len(PRESET_KEYS) == 15
    assert "app.services.themes.seed.seed_theme_presets_on_startup" in registered_hooks()


def test_startup_seeded_the_presets(db) -> None:
    rows = db.scalars(select(Theme).where(Theme.org_id.is_(None))).all()
    assert {t.key for t in rows} == EXPECTED_KEYS
    assert all(t.is_preset for t in rows)
    assert {t.key for t in rows if t.review_status == "needs_review"} == set(ADAT_PRESET_KEYS)


def test_seed_is_idempotent_over_two_runs(db) -> None:
    db.execute(delete(Theme).where(Theme.org_id.is_(None)))
    db.commit()
    first = seed_theme_presets(db)
    db.commit()
    assert first == {"inserted": 15, "updated": 0, "unchanged": 0}
    stamps = {t.key: t.updated_at for t in db.scalars(select(Theme).where(Theme.org_id.is_(None))).all()}
    second = seed_theme_presets(db)
    db.commit()
    assert second == {"inserted": 0, "updated": 0, "unchanged": 15}
    assert _global_count(db) == 15
    db.expire_all()
    assert {t.key: t.updated_at for t in db.scalars(select(Theme).where(Theme.org_id.is_(None))).all()} == stamps


def test_seed_restores_content_but_keeps_an_approval(db) -> None:
    row = db.scalar(select(Theme).where(Theme.org_id.is_(None), Theme.key == "adat_bali"))
    row.palette = [{"hex": "#000000", "role": "primary", "name": "x"}]
    row.review_status = "approved"  # reviewed by the pilot decorators
    row.style_tags = ["broken"]
    db.commit()
    counts = seed_theme_presets(db)
    db.commit()
    assert counts["updated"] == 1 and counts["unchanged"] == 14
    db.expire_all()
    row = db.scalar(select(Theme).where(Theme.org_id.is_(None), Theme.key == "adat_bali"))
    assert row.palette == PRESETS["adat_bali"].palette and row.style_tags == PRESETS["adat_bali"].style_tags
    assert row.review_status == "approved"


def test_preset_theme_falls_back_to_the_definition(db) -> None:
    assert isinstance(preset_theme(db, "boho"), Theme)
    db.execute(delete(Theme).where(Theme.org_id.is_(None), Theme.key == "boho"))
    db.commit()
    assert preset_theme(db, "boho") is PRESETS["boho"]
    assert preset_theme(db, "nope") is None


@pytest.mark.parametrize("key", sorted(EXPECTED_KEYS))
def test_every_preset_is_valid(key: str) -> None:
    preset = PRESETS[key]
    assert preset.name["en"] and preset.name["id"] and len(preset.description["en"]) > 40
    assert len(preset.description["id"]) > 40
    assert 2 <= len(preset.palette) <= 7
    assert sum(1 for c in preset.palette if c["role"] == "primary") == 1
    for color in preset.palette:
        ThemePaletteColorIn.model_validate(color)
        assert color["name_i18n"]["en"] and color["name_i18n"]["id"]
    assert preset.mood in ("day", "evening")
    assert all(m in MATERIALS for m in preset.materials) and preset.materials
    assert all(s in STYLE_TAGS for s in preset.style_tags) and preset.style_tags
    for flower in preset.flowers:
        FlowerSpec.model_validate(flower)
    zones = set(preset.elements)
    assert zones <= set(ZONE_BY_KEY)
    assert zones & {"pelaminan", "stage"} and "entrance" in zones and "tables" in zones and "chair" in zones
    for items in preset.elements.values():
        for element in items:
            ThemeElementIn.model_validate(element)
            if element.get("notes"):
                assert element["notes_i18n"]["en"] == element["notes"] and element["notes_i18n"]["id"]
    if key in ADAT_PRESET_KEYS:
        assert preset.adat in ADAT and preset.review_status == "needs_review"
        assert ADAT[preset.adat].preset_key == key and ADAT[preset.adat].style_tag in preset.style_tags
    else:
        assert preset.adat is None and preset.review_status == "approved"
    for locale in ("id", "en"):
        brief, _ = theme_to_structured(preset, locale=locale)
        structured = DesignBriefStructured.model_validate(brief)
        assert structured.theme_key == key and structured.title == preset.name[locale]


def _notes(key: str) -> str:
    return " ".join(
        f"{e.get('notes', '')} {e.get('notes_i18n', {}).get('id', '')}"
        for items in PRESETS[key].elements.values() for e in items
    ).lower() + " " + PRESETS[key].description["en"].lower() + " " + PRESETS[key].description["id"].lower()


def _styles(key: str, element: str) -> set[str]:
    return {e["params"].get("style") for items in PRESETS[key].elements.values() for e in items
            if e["element"] == element}


def _flowers(key: str) -> set[str]:
    return {f["type"] for f in PRESETS[key].flowers}


def _hexes(key: str) -> set[str]:
    return {c["hex"] for c in PRESETS[key].palette}


def test_jawa_preset_content() -> None:
    notes = _notes("adat_jawa")
    assert "carved_gebyok" in _styles("adat_jawa", "backdrop") and "janur" in _styles("adat_jawa", "entrance_gate")
    for word in ("gebyok", "janur kuning", "melati", "roncean", "kembar mayang", "parang", "kawung", "tuwuhan"):
        assert word in notes, word
    assert "jasmine" in _flowers("adat_jawa") and "batik" in PRESETS["adat_jawa"].materials
    names = {c["name_i18n"]["en"] for c in PRESETS["adat_jawa"].palette}
    assert {"Sogan brown", "Prada gold", "Cream", "Janur green"} <= names


def test_sunda_preset_content() -> None:
    notes = _notes("adat_sunda")
    assert "siger_panel" in _styles("adat_sunda", "backdrop") and "siger" in notes
    assert {"bamboo", "rattan"} <= set(PRESETS["adat_sunda"].materials)
    assert "#FFFFFF" in _hexes("adat_sunda") and "pastel" in PRESETS["adat_sunda"].style_tags


def test_minang_preset_content() -> None:
    notes = _notes("adat_minang")
    assert "songket_tiered" in _styles("adat_minang", "backdrop") and "gonjong" in _styles("adat_minang", "entrance_gate")
    for word in ("songket", "marawa", "langit-langit", "carano"):
        assert word in notes, word
    roles = {c["name_i18n"]["en"] for c in PRESETS["adat_minang"].palette}
    assert {"Minang red", "Black", "Gold"} <= roles
    assert "canopy" in _styles("adat_minang", "ceiling_drapery")


def test_batak_preset_content() -> None:
    notes = _notes("adat_batak")
    assert "ulos_drape" in _styles("adat_batak", "backdrop") and "rumah_bolon" in _styles("adat_batak", "entrance_gate")
    for word in ("ulos ragi hotang", "gorga", "rumah bolon"):
        assert word in notes, word
    assert {"Gorga red", "Black", "White"} <= {c["name_i18n"]["en"] for c in PRESETS["adat_batak"].palette}


def test_bali_preset_content() -> None:
    notes = _notes("adat_bali")
    assert "candi_bentar" in _styles("adat_bali", "entrance_gate") and "bali_carved_prada" in _styles("adat_bali", "backdrop")
    for word in ("penjor", "janur", "kain poleng", "prada", "tedung", "candi bentar"):
        assert word in notes, word
    assert "frangipani" in _flowers("adat_bali") and "kain poleng" in PRESETS["adat_bali"].materials


def test_betawi_preset_content() -> None:
    notes = _notes("adat_betawi")
    assert "gigi_balang" in _styles("adat_betawi", "entrance_gate")
    for word in ("gigi balang", "kembang kelapa", "ondel-ondel"):
        assert word in notes, word
    assert {"Betawi red", "Betawi green", "Gold"} <= {c["name_i18n"]["en"] for c in PRESETS["adat_betawi"].palette}


def test_bugis_preset_content() -> None:
    notes = _notes("adat_bugis")
    assert "walasuji" in _styles("adat_bugis", "entrance_gate") and "lamming" in _styles("adat_bugis", "backdrop")
    for word in ("walasuji", "lamming", "sutra", "bosara"):
        assert word in notes, word
    names = {c["name_i18n"]["en"] for c in PRESETS["adat_bugis"].palette}
    assert {"Silk purple", "Silk red", "Silk green", "Gold"} <= names


def test_sangjit_preset_content() -> None:
    notes = _notes("sangjit_red_gold")
    assert "moon_gate" in _styles("sangjit_red_gold", "backdrop")
    for word in ("double-happiness", "seserahan", "lampion", "peony"):
        assert word in notes, word
    assert "peony" in _flowers("sangjit_red_gold") and PRESETS["sangjit_red_gold"].adat == "tionghoa"
    assert {"Lucky red", "Gold"} <= {c["name_i18n"]["en"] for c in PRESETS["sangjit_red_gold"].palette}


def test_corporate_preset_is_brand_driven() -> None:
    preset = PRESETS[CORPORATE_KEY]
    assert "stage" in preset.elements and "step_and_repeat" in _styles(CORPORATE_KEY, "photo_booth")
    brief, warnings = theme_to_structured(preset, locale="en", brand_colors=[])
    assert warnings and "brand colors" in warnings[0]
    brief, warnings = theme_to_structured(preset, locale="en", brand_colors=["#E30613"])
    assert not warnings and brief["palette"][0] == {"hex": "#E30613", "role": "primary", "name": "Crimson"}
    assert brief["zones"]["stage"]["elements"][0]["params"]["color_hex"] == "#E30613"


def test_generic_presets_fit_their_names() -> None:
    assert "#FFFFFF" in _hexes("white_gold_classic") and any(
        c["role"] == "metallic" for c in PRESETS["white_gold_classic"].palette)
    assert PRESETS["red_romance"].palette[0]["hex"] == "#B3001B" and "rose" in _flowers("red_romance")
    assert {"eucalyptus", "mixed_greenery"} <= _flowers("rustic_greenery") and "wood" in PRESETS["rustic_greenery"].materials
    assert "ghost" in _styles("modern_minimalist", "chair") and "minimalist" in PRESETS["modern_minimalist"].style_tags
    assert {"pampas", "dried"} <= _flowers("boho") and "macrame" in PRESETS["boho"].materials
    assert "hydrangea" in _flowers("garden_party") and PRESETS["garden_party"].mood == "day"
