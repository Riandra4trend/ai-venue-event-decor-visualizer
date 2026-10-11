"""Element controls (``GET /elements/schema``, DV-FR-23/26) and the ``DesignBriefStructured`` contract (§4.8)."""

from __future__ import annotations

import pytest
from conftest import API
from pydantic import ValidationError

from app.core.enums import ElementType, FlowerType, ShotType, ZoneLabel
from app.schemas.themes import BriefLighting, DesignBriefStructured
from app.services.themes.coerce import coerce_structured
from app.services.themes.element_schema import ELEMENTS, MOOD_PRESETS, default_lighting, validate_params


def _schema(client, actor, lang: str = "id") -> dict:
    response = client.get(f"{API}/elements/schema", headers={**actor.headers, "Accept-Language": lang})
    assert response.status_code == 200, response.text
    return response.json()


def _params(schema: dict, element: str) -> dict[str, dict]:
    entry = next(e for e in schema["elements"] if e["element"] == element)
    return {p["key"]: p for p in entry["params"]}


def _options(param: dict) -> list[str]:
    return [o["value"] for o in param["options"]]


# ---------------------------------------------------------------------------------------------
# GET /elements/schema
# ---------------------------------------------------------------------------------------------
def test_schema_covers_every_element_type_with_bilingual_labels(client, owner, make_member) -> None:
    schema = _schema(client, make_member("crew"))
    assert schema["version"] == 1
    assert [e["element"] for e in schema["elements"]] == ElementType.values()
    for entry in schema["elements"]:
        assert entry["label"]["en"] and entry["label"]["id"]
        assert entry["zones"] and entry["default_zone"] in entry["zones"]
        for param in entry["params"]:
            assert param["type"] in ("color", "enum", "number", "bool", "text")
            assert param["label"]["en"] and param["label"]["id"]
            if param["type"] == "enum":
                assert param["options"] and param["default"] in _options(param)
                assert all(o["label"]["en"] and o["label"]["id"] for o in param["options"])
            if param["type"] == "number":
                assert param["min"] < param["default"] < param["max"]
            if param["type"] == "color":
                assert param["palette_role"] in ("primary", "secondary", "accent", "neutral", "metallic")
    assert client.get(f"{API}/elements/schema").status_code == 401


def test_schema_params_match_the_contract(client, owner) -> None:
    schema = _schema(client, owner)
    flowers = _params(schema, "flowers")
    assert set(flowers) == {"type", "color_hex", "density"}
    assert _options(flowers["type"]) == FlowerType.values() and _options(flowers["density"]) == ["low", "medium", "high"]
    drapery = _params(schema, "ceiling_drapery")
    assert _options(drapery["style"]) == ["swag", "canopy", "straight", "none"]
    assert _options(drapery["fabric"]) == ["chiffon", "satin", "voile"] and drapery["color_hex"]["type"] == "color"
    lighting = _params(schema, "lighting")
    assert set(lighting) == {"temperature", "uplights", "uplight_hex", "chandeliers", "fairy_lights", "candles",
                             "intensity"}
    assert _options(lighting["temperature"]) == ["warm", "neutral", "cool"]
    assert _options(lighting["intensity"]) == ["soft", "medium", "dramatic"]
    assert {lighting[k]["type"] for k in ("uplights", "chandeliers", "fairy_lights", "candles")} == {"bool"}
    backdrop = _params(schema, "backdrop")
    assert {"floral_wall", "drape", "panel", "carved_gebyok", "arch", "greenery_wall", "neon_sign",
            "minimal"} <= set(_options(backdrop["style"]))
    assert _options(_params(schema, "aisle_runner")["material"]) == ["carpet", "petals", "fabric", "mirror"]
    assert {"color_hex", "overlay_hex", "style"} == set(_params(schema, "table_linen"))
    assert _options(_params(schema, "centerpiece")["style"]) == ["low", "tall", "candles", "greenery"]
    chair = _params(schema, "chair")
    assert {"tiffany", "crossback", "ghost", "banquet", "rattan"} <= set(_options(chair["style"]))
    assert {"style", "color_hex", "cover", "sash_hex"} == set(chair) and chair["cover"]["type"] == "bool"
    gate = _params(schema, "entrance_gate")
    assert {"floral_arch", "janur", "rustic_wood", "balloon", "minimal"} <= set(_options(gate["style"]))
    signage = _params(schema, "signage")
    assert {"text", "style", "color_hex"} == set(signage) and signage["text"]["type"] == "text"
    assert signage["text"]["max_length"] == 80
    for element in ("pillar_wrap", "carpet", "photo_booth", "wall_drape"):
        assert _params(schema, element)


def test_schema_zones_moods_and_vocabularies(client, owner) -> None:
    schema = _schema(client, owner, "en")
    zones = {z["key"]: z for z in schema["zones"]}
    assert set(zones) == set(ZoneLabel.values()) | {"tables", "photo_booth"}
    assert zones["tables"]["kind"] == "area" and zones["tables"]["zone_labels"] == ["table"]
    assert zones["photo_booth"]["shot_types"] == ["photo_booth"] and zones["pelaminan"]["label"]["id"] == "Pelaminan"
    for zone in zones.values():
        assert zone["label"]["en"] and zone["label"]["id"]
        assert all(ZoneLabel.has(z) for z in zone["zone_labels"]) and all(ShotType.has(s) for s in zone["shot_types"])
        for element in zone["elements"]:
            assert zone["key"] in next(e for e in schema["elements"] if e["element"] == element)["zones"]
    assert "lighting" in zones["ceiling"]["elements"] and "aisle_runner" in zones["aisle"]["elements"]
    moods = {m["key"]: m for m in schema["moods"]}
    assert set(moods) == {"day", "evening"}
    assert moods["day"]["lighting"]["candles"] is False and moods["day"]["ar"]["ambient"] == 0.9
    assert moods["evening"]["lighting"]["temperature"] == "warm" and moods["evening"]["lighting"]["chandeliers"]
    assert moods["evening"]["ar"] == {"ambient": 0.35, "sun": 0.2, "color": "#FFD8A8", "uplight_hex": "#FFB347"}
    assert [r["value"] for r in schema["palette_roles"]] == ["primary", "secondary", "accent", "neutral", "metallic"]
    assert [d["value"] for d in schema["densities"]] == ["low", "medium", "high"]
    adat = {a["value"]: a for a in schema["adat"]}
    assert {"jawa", "sunda", "minang", "batak", "bali", "betawi", "bugis", "tionghoa"} == set(adat)
    assert adat["jawa"]["preset_key"] == "adat_jawa" and adat["jawa"]["style_tag"] == "javanese"
    assert schema["palette"] == {"min": 2, "max": 7}
    assert {"velvet", "gold metal", "batik", "songket"} <= {m["value"] for m in schema["materials"]}


def test_mood_defaults_validate() -> None:
    for mood in MOOD_PRESETS:
        BriefLighting.model_validate(default_lighting(mood))
    assert default_lighting("nope") == default_lighting("evening")


# ---------------------------------------------------------------------------------------------
# validate_params
# ---------------------------------------------------------------------------------------------
def test_validate_params_strict() -> None:
    clean, problems = validate_params("backdrop", {"style": "Carved_Gebyok", "color_hex": "8b5a2b"})
    assert clean == {"style": "carved_gebyok", "color_hex": "#8B5A2B"} and problems == []
    assert validate_params("lighting", {"uplight_hex": None, "uplights": True})[0] == {"uplight_hex": None,
                                                                                       "uplights": True}
    assert validate_params("aisle_runner", {"width_m": 2})[0] == {"width_m": 2.0}
    for element, params in (
        ("backdrop", {"style": "volcano"}),
        ("backdrop", {"glitter": True}),
        ("lighting", {"uplights": "yes"}),
        ("aisle_runner", {"width_m": 9}),
        ("aisle_runner", {"width_m": float("nan")}),
        ("signage", {"text": "x" * 81}),
        ("chair", {"color_hex": "#12"}),
        ("flowers", {"type": "cactus"}),
        ("flowers", "rose"),
    ):
        with pytest.raises(ValueError):
            validate_params(element, params)
    with pytest.raises(ValueError):
        validate_params("fountain", {})


def test_validate_params_lenient_reports_every_change() -> None:
    clean, problems = validate_params(
        "aisle_runner", {"width_m": "9", "material": "Flower petals", "color_hex": "red", "sparkle": 1}, strict=False)
    assert clean == {"width_m": 3.0, "material": "petals"}
    assert {(p.code, p.key) for p in problems} == {("clamped", "width_m"), ("invalid_value", "color_hex"),
                                                   ("unknown_param", "sparkle")}
    clean, _ = validate_params("lighting", {"candles": "ya", "chandeliers": 0}, strict=False)
    assert clean == {"candles": True, "chandeliers": False}
    clean, _ = validate_params("flowers", {"type": "Mawar", "density": "high"}, strict=False)
    assert clean == {"type": "rose", "density": "high"}
    clean, problems = validate_params("signage", {"text": "  Welcome   Ayu  " + "x" * 100}, strict=False)
    assert len(clean["text"]) == 80 and clean["text"].startswith("Welcome Ayu") and problems[0].code == "truncated"


def test_every_element_default_is_valid() -> None:
    for name, definition in ELEMENTS.items():
        defaults = {k: v for k, v in definition.defaults().items() if v is not None}
        assert validate_params(name, defaults)[0] == defaults


# ---------------------------------------------------------------------------------------------
# DesignBriefStructured
# ---------------------------------------------------------------------------------------------
def _brief(**overrides) -> dict:
    data = {
        "version": 1, "title": "Red Romance — Jawa Modern", "locale": "id", "theme_key": "red_romance",
        "style_tags": ["modern", "javanese"], "adat": "jawa", "mood": "evening",
        "palette": [{"hex": "#b3001b", "role": "primary", "name": "Merah mawar"}, {"hex": "D4AF37", "role": "metallic"}],
        "flowers": [{"type": "rose", "color_hex": "#B3001B", "density": "high"}],
        "materials": ["velvet", "gold metal"],
        "lighting": {"temperature": "warm", "uplight_hex": "#FFB347", "chandeliers": True, "fairy_lights": False,
                     "candles": True, "intensity": "medium"},
        "zones": {"pelaminan": {"elements": [{"element": "backdrop", "params": {"style": "carved_gebyok",
                                                                               "color_hex": "#8B5A2B"},
                                              "catalog_item_ids": [], "notes": ""}], "notes": ""}},
        "catalog_matches": [{"item_id": "abc", "variant_id": None, "reason": "red rose arch", "zone": "aisle",
                             "quantity_hint": 1}],
        "notes": "", "source": "gemini", "warnings": [],
    }
    data.update(overrides)
    return data


def test_architecture_example_validates() -> None:
    brief = DesignBriefStructured.model_validate(_brief())
    assert brief.palette[0].hex == "#B3001B" and brief.palette[1].hex == "#D4AF37"
    assert brief.palette[1].name == "Emas"  # empty names are filled in the brief language
    assert brief.lighting.uplights is True  # follows uplight_hex when not given
    assert brief.palette_hexes() == ["#B3001B", "#D4AF37"] and brief.color_for_role("accent") == "#B3001B"
    assert brief.density() == "high"
    dumped = brief.model_dump(mode="json")
    assert DesignBriefStructured.model_validate(dumped) == brief
    assert set(dumped) == {"version", "title", "locale", "theme_key", "style_tags", "adat", "mood", "palette",
                           "flowers", "materials", "lighting", "zones", "catalog_matches", "notes", "source",
                           "warnings"}


def test_zone_aliases_are_normalized_and_merged() -> None:
    brief = DesignBriefStructured.model_validate(_brief(zones={
        "chairs": {"elements": [{"element": "chair", "params": {"style": "tiffany"}}], "notes": "gold"},
        "chair": {"elements": [{"element": "chair", "params": {"cover": True}}], "notes": "covers"},
        "Guest Tables": {"elements": [{"element": "table_linen", "params": {}}]},
        "photobooth": {"elements": []},
    }))
    assert set(brief.zones) == {"chair", "tables", "photo_booth"}
    assert len(brief.zones["chair"].elements) == 2 and brief.zones["chair"].notes == "gold covers"


@pytest.mark.parametrize(
    "overrides",
    [
        {"palette": [{"hex": "#FFFFFF", "role": "primary"}]},
        {"palette": [{"hex": "#FFFFFF", "role": "primary"}] * 8},
        {"palette": [{"hex": "#XYZXYZ", "role": "primary"}, {"hex": "#FFFFFF", "role": "neutral"}]},
        {"palette": [{"hex": "#FFFFFF", "role": "boss"}, {"hex": "#000000", "role": "neutral"}]},
        {"flowers": [{"type": "cactus"}]},
        {"flowers": [{"type": "rose", "density": "extreme"}]},
        {"mood": "night"},
        {"lighting": {"temperature": "hot"}},
        {"zones": {"rooftop": {"elements": []}}},
        {"zones": {"aisle": {"elements": [{"element": "fountain"}]}}},
        {"zones": {"aisle": {"elements": [{"element": "aisle_runner", "params": {"material": "lava"}}]}}},
        {"catalog_matches": [{"item_id": "", "reason": "x"}]},
        {"catalog_matches": [{"item_id": "a", "zone": "moon"}]},
        {"version": 2},
        {"locale": "fr"},
        {"source": "magic"},
        {"style_tags": ["!!!"]},
        {"unknown": True},
    ],
)
def test_invalid_briefs_are_rejected(overrides) -> None:
    with pytest.raises(ValidationError):
        DesignBriefStructured.model_validate(_brief(**overrides))


def test_from_stored_never_raises_and_reports_changes() -> None:
    brief = DesignBriefStructured.from_stored({
        "locale": "en",
        "palette": [{"hex": "red"}, {"hex": "nope"}],
        "flowers": [{"type": "Roses", "density": "lots"}, {"type": "cactus"}, "baby's breath"],
        "mood": "night",
        "zones": [{"zone": "guest tables", "elements": [{"element": "linens", "params": [{"key": "style",
                                                                                          "value": "runner"}]}]},
                  {"zone": "moon", "elements": []}],
        "catalog_matches": [{"item_id": "abc", "zone": "aisle", "quantity_hint": "3"}],
        "unknown": 1,
    })
    assert [p.hex for p in brief.palette][:1] == ["#B3001B"] and len(brief.palette) >= 2
    assert [(f.type, f.density) for f in brief.flowers] == [("rose", "high"), ("baby_breath", "medium")]
    assert brief.mood == "evening" and brief.zones["tables"].elements[0].element == "table_linen"
    assert brief.zones["tables"].elements[0].params == {"style": "runner"}
    assert brief.catalog_matches[0].quantity_hint == 3 and brief.warnings
    for garbage in (None, "x", [], {"palette": "x", "zones": 5, "lighting": "on", "flowers": {"a": 1}}):
        result = DesignBriefStructured.from_stored(garbage)
        assert len(result.palette) >= 2 and result.version == 1


def test_coerce_fills_palette_from_base_and_caps_it() -> None:
    base = [{"hex": "#5C3A1E", "role": "primary", "name": "Sogan", "name_i18n": {"en": "Sogan brown", "id": "Cokelat sogan"}},
            {"hex": "#C9A227", "role": "metallic", "name": "Prada gold"}]
    brief, warnings = coerce_structured({"palette": [{"hex": "#B3001B", "role": "primary"}]}, locale="id",
                                        base_palette=base)
    assert [p.hex for p in brief.palette] == ["#B3001B", "#5C3A1E"] and brief.palette[1].name == "Cokelat sogan"
    assert any("tema dasar" in w for w in warnings)
    many = [{"hex": f"#{i:02X}{i:02X}{i:02X}", "role": "accent"} for i in range(0, 200, 20)]
    brief, warnings = coerce_structured({"palette": many}, locale="en")
    assert len(brief.palette) == 7 and brief.palette[0].role == "primary"
    assert any("limited to 7" in w for w in warnings)
