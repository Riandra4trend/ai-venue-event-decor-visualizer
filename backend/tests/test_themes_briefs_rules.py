"""Rules-based brief parser (DV-FR-21 fallback): Indonesian + English free text → structured brief."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from conftest import API, orm_event, orm_item, orm_scene
from sqlalchemy import select

from app.db.models import DesignBrief, Theme
from app.schemas.themes import DesignBriefStructured
from app.services.themes.builder import build_rules_structured, select_base_key
from app.services.themes.colors import distance
from app.services.themes.presets import PRESETS
from app.services.themes.rules_parser import detect_locale, flower_from_text, parse_text, tokenize

PRD_EXAMPLE = "tema merah, banyak mawar, nuansa Jawa modern"


def build(text: str, *, base_key: str | None = None, **kwargs: Any) -> tuple[Any, str, DesignBriefStructured]:
    parsed = parse_text(text)
    key = base_key or select_base_key(parsed, event_type=kwargs.pop("event_type", None))
    data, _ = build_rules_structured(parsed, base=PRESETS[key], locale=parsed.locale, **kwargs)
    return parsed, key, DesignBriefStructured.model_validate(data)


def primary(brief: DesignBriefStructured) -> str:
    return next(c.hex for c in brief.palette if c.role == "primary")


def flower(brief: DesignBriefStructured, kind: str):
    return next((f for f in brief.flowers if f.type == kind), None)


def elements(brief: DesignBriefStructured, zone: str, element: str) -> list[dict[str, Any]]:
    value = brief.zones.get(zone)
    return [e.params for e in value.elements if e.element == element] if value else []


def all_elements(brief: DesignBriefStructured, element: str) -> list[dict[str, Any]]:
    return [e.params for z in brief.zones.values() for e in z.elements if e.element == element]


def near(a: str, b: str, tolerance: float = 0.06) -> bool:
    return distance(a, b) < tolerance


# ---------------------------------------------------------------------------------------------
# 30 briefs (Indonesian, English, mixed)
# ---------------------------------------------------------------------------------------------
def _prd(parsed, key, b) -> None:
    assert parsed.locale == "id" and key == "adat_jawa"
    assert primary(b) == "#B3001B" and b.palette[0].name == "Merah"
    assert flower(b, "rose").density == "high" and flower(b, "rose").color_hex == "#B3001B"
    assert b.adat == "jawa" and "modern" in b.style_tags and "javanese" in b.style_tags
    assert b.title == "Adat Jawa — Merah Modern"
    assert elements(b, "pelaminan", "backdrop")[0]["style"] == "carved_gebyok"
    assert {"type": "rose", "color_hex": "#B3001B", "density": "high"} in elements(b, "pelaminan", "flowers")
    assert any(c.name == "Cokelat sogan" and c.role == "secondary" for c in b.palette)


def _red_roses(parsed, key, b) -> None:
    assert parsed.locale == "en" and key == "red_romance" and b.mood == "evening"
    assert primary(b) == "#B3001B" and any(c.hex == "#D4AF37" and c.role == "metallic" for c in b.palette)
    assert flower(b, "rose").color_hex == "#B3001B"


def _white_gold(parsed, key, b) -> None:
    assert key == "white_gold_classic" and primary(b) == "#FFFFFF"
    assert any(c.role == "metallic" and near(c.hex, "#D4AF37") for c in b.palette)
    assert {"type": "hydrangea", "color_hex": "#FFFFFF", "density": "high"} in elements(b, "aisle", "flowers")
    assert b.lighting.candles is False
    assert all(p.get("candles") is False for p in all_elements(b, "lighting"))
    assert all(p.get("style") != "candles" for p in all_elements(b, "centerpiece"))


def _no_candles_rustic(parsed, key, b) -> None:
    assert key == "rustic_greenery" and b.lighting.candles is False and b.lighting.chandeliers is False
    assert b.lighting.fairy_lights is True and "rustic" in b.style_tags


def _akad_pagi(parsed, key, b) -> None:
    assert b.mood == "day" and primary(b) == "#FFFFFF" and any(c.hex == "#9CAF88" for c in b.palette)
    assert all(f.density == "medium" for f in b.flowers) and parsed.density == "medium"


def _no_roses_lilies(parsed, key, b) -> None:
    assert parsed.negated_flowers == ["rose", "lily"]
    assert flower(b, "rose") is None and flower(b, "lily") is None
    assert all(p["type"] not in ("rose", "lily") for p in all_elements(b, "flowers"))
    assert {"type": "orchid", "color_hex": "#FFFFFF", "density": "medium"} in elements(b, "aisle", "flowers")
    assert {"type": "orchid", "color_hex": "#FFFFFF", "density": "medium"} in elements(b, "entrance", "flowers")
    assert b.lighting.temperature == "warm" and primary(b) == "#FFFFFF"


def _pelaminan_roses(parsed, key, b) -> None:
    pelaminan = elements(b, "pelaminan", "flowers")
    assert {"type": "rose", "color_hex": "#B3001B"} == {k: pelaminan[-1][k] for k in ("type", "color_hex")} or any(
        p["type"] == "rose" and p["color_hex"] == "#B3001B" for p in pelaminan)
    assert any(p["type"] == "jasmine" and p["color_hex"] == "#FFFFFF" for p in pelaminan)  # natural color kept
    assert elements(b, "aisle", "aisle_runner")[0]["color_hex"] == "#FFFFFF"


def _sangjit(parsed, key, b) -> None:
    assert key == "sangjit_red_gold" and b.adat == "tionghoa" and "chinese" in b.style_tags
    assert near(primary(b), "#C8102E") and flower(b, "peony") is not None
    assert "seserahan" in b.zones["tables"].notes.lower() and "lampion" in b.zones["ceiling"].notes.lower()
    assert "paper lanterns" in b.materials


def _minang(parsed, key, b) -> None:
    assert key == "adat_minang" and b.adat == "minang" and b.lighting.fairy_lights is False
    assert "songket" in b.materials and elements(b, "pelaminan", "backdrop")[0]["style"] == "songket_tiered"


def _batak(parsed, key, b) -> None:
    assert key == "adat_batak" and b.adat == "batak" and "ulos" in b.materials
    assert near(primary(b), "#B3001B") and any(c.role == "secondary" and near(c.hex, "#111111") for c in b.palette)
    assert b.title == "Adat Batak — Merah"


def _bali(parsed, key, b) -> None:
    assert parsed.locale == "en" and key == "adat_bali" and b.adat == "bali"
    assert flower(b, "frangipani") is not None
    assert elements(b, "entrance", "entrance_gate")[0]["style"] == "candi_bentar"  # penjor flank it, never replace it
    assert "penjor" in b.zones["entrance"].notes
    assert elements(b, "pillar", "pillar_wrap")[0] == {"style": "fabric", "color_hex": "#111111"}
    assert "poleng" in b.zones["pillar"].notes.lower()


def _betawi(parsed, key, b) -> None:
    assert key == "adat_betawi" and "ondel-ondel" in b.zones["entrance"].notes
    assert "kembang kelapa" in b.zones["aisle"].notes.lower()


def _bugis(parsed, key, b) -> None:
    assert key == "adat_bugis" and primary(b) == "#6A1B9A" and b.title.startswith("Adat Bugis-Makassar")
    assert elements(b, "entrance", "entrance_gate")[0]["style"] == "walasuji"
    assert any(c.role == "metallic" for c in b.palette)


def _sunda(parsed, key, b) -> None:
    assert key == "adat_sunda" and b.adat == "sunda" and "pastel" in b.style_tags and "bamboo" in b.materials
    assert primary(b) == "#FFFFFF" and elements(b, "pelaminan", "backdrop")[0]["style"] == "siger_panel"


def _boho(parsed, key, b) -> None:
    assert key == "boho" and primary(b) == "#E2725B"
    assert flower(b, "pampas").color_hex == "#E8D9C0" and flower(b, "dried").color_hex == "#C19A6B"


def _garden(parsed, key, b) -> None:
    assert key == "garden_party" and parsed.locale == "en" and "pastel" in b.style_tags
    assert elements(b, "photo_booth", "photo_booth")[0]["style"] == "swing" and flower(b, "peony")


def _minimal_no_flowers(parsed, key, b) -> None:
    assert key == "modern_minimalist" and parsed.no_flowers and b.flowers == []
    assert all_elements(b, "flowers") == [] and primary(b) == "#111111"
    assert all(p.get("style") == "ghost" for p in all_elements(b, "chair") if "style" in p)


def _corporate(parsed, key, b) -> None:
    assert key == "corporate_brand" and [c.hex for c in b.palette[:2]] == ["#E30613", "#003DA5"]
    assert b.lighting.uplights is True and "corporate" in b.style_tags


def _sage(parsed, key, b) -> None:
    assert primary(b) == "#9CAF88" and flower(b, "eucalyptus").density == "high"
    assert elements(b, "tables", "table_linen")[0]["color_hex"] == "#FFFDD0"
    assert any(p.get("style") == "crossback" for p in elements(b, "chair", "chair")) and "wood" in b.materials


def _drapery(parsed, key, b) -> None:
    ceiling = elements(b, "ceiling", "ceiling_drapery")[0]
    assert ceiling["color_hex"] == "#FFFFFF" and ceiling["fabric"] == "chiffon"
    assert b.lighting.uplights and b.lighting.uplight_hex == "#6A1B9A"
    assert elements(b, "wall", "lighting")[0]["uplight_hex"] == "#6A1B9A"
    assert b.mood == "evening" and parsed.guest_count == 500
    assert all(c.hex != "#6A1B9A" for c in b.palette)  # an uplight color is lighting, not a palette color


def _no_gold(parsed, key, b) -> None:
    assert all(not near(c.hex, "#D4AF37") for c in b.palette)
    assert primary(b) == "#DCAE96" and any(c.hex == "#ADD8E6" for c in b.palette)
    chair = next(p for p in elements(b, "chair", "chair") if p.get("style") == "tiffany")
    assert chair["color_hex"] == "#FFFFFF" and chair["sash_hex"] == "#DCAE96"
    assert any(c.hex == "#C19A6B" for c in b.palette)  # camel is not gold


def _backdrop_red(parsed, key, b) -> None:
    assert elements(b, "pelaminan", "backdrop")[0] == {"style": "floral_wall", "color_hex": "#B3001B"}
    assert elements(b, "aisle", "aisle_runner")[0]["color_hex"] == "#B3001B"
    assert "photo_booth" not in b.zones and parsed.negated_zones == ["photo_booth"]


def _rustic_not_boho(parsed, key, b) -> None:
    assert key == "rustic_greenery" and "boho" not in b.style_tags and parsed.negated_styles == ["boho"]
    assert flower(b, "sunflower").color_hex == "#F2C94C"


def _white_roses(parsed, key, b) -> None:
    assert key == "white_gold_classic" and primary(b) == "#FFFFFF"
    assert flower(b, "rose").density == "high" and flower(b, "baby_breath").density == "high"
    assert b.lighting.chandeliers and "crystal" in b.materials
    assert elements(b, "tables", "table_linen")[0]["color_hex"] == "#F7E7CE"


def _javanese_en(parsed, key, b) -> None:
    assert parsed.locale == "en" and key == "adat_jawa" and b.mood == "evening"
    assert b.title == "Javanese Traditional (Adat Jawa)" and b.palette[0].name == "Sogan brown"
    assert elements(b, "entrance", "entrance_gate")[0]["style"] == "janur"


def _islami(parsed, key, b) -> None:
    assert b.mood == "day" and "islamic" in b.style_tags and primary(b) == "#FFFFFF"
    assert flower(b, "orchid").color_hex == "#FFFFFF" and any(c.hex == "#2E7D32" for c in b.palette)


def _bali_modern_mixed(parsed, key, b) -> None:
    assert key == "adat_bali" and "modern" in b.style_tags and b.lighting.intensity == "soft"
    assert flower(b, "frangipani").color_hex == "#FFFFFF"


def _lilac(parsed, key, b) -> None:
    assert key == "garden_party" and b.mood == "day" and b.lighting.fairy_lights
    assert primary(b) == "#C8A2C8" and flower(b, "peony").color_hex not in ("#F4A6B8", None)
    assert len(b.palette) == 7


def _no_red(parsed, key, b) -> None:
    assert all(not near(c.hex, "#B3001B") for c in b.palette) and primary(b) == "#FFFFF0"


def _dark_green(parsed, key, b) -> None:
    assert parsed.locale == "en" and primary(b) == "#1B4D3E" and b.lighting.intensity == "dramatic"
    assert "bold" in b.style_tags and any(c.hex == "#D4AF37" and c.role == "metallic" for c in b.palette)


CASES: list[tuple[str, dict[str, Any], Callable[..., None]]] = [
    (PRD_EXAMPLE, {}, _prd),
    ("Red roses everywhere with gold accents, evening reception", {}, _red_roses),
    ("white and gold, lots of hydrangeas on the aisle, no candles", {}, _white_gold),
    ("tanpa lilin dan tanpa lampu gantung, nuansa rustic", {}, _no_candles_rustic),
    ("Akad pagi dengan nuansa putih dan sage, tidak terlalu banyak bunga", {}, _akad_pagi),
    ("no roses or lilies, white orchids along the aisle and entrance, warm lighting", {}, _no_roses_lilies),
    ("Pelaminan dengan mawar merah dan melati, aisle pakai karpet putih", {}, _pelaminan_roses),
    ("Sangjit merah emas dengan peony dan lampion, seserahan di meja", {}, _sangjit),
    ("Pernikahan adat Minang dengan pelaminan songket, tanpa lampu tumblr", {}, _minang),
    ("Adat Batak, ulos merah hitam", {}, _batak),
    ("Bali wedding with frangipani, penjor and kain poleng on the pillars", {}, _bali),
    ("Betawi dengan ondel-ondel dan kembang kelapa", {}, _betawi),
    ("Bugis Makassar, walasuji di pintu masuk, warna ungu emas", {}, _bugis),
    ("Sunda siger, bambu, putih emas pastel", {}, _sunda),
    ("boho dengan pampas dan bunga kering, terracotta", {}, _boho),
    ("garden party pastel with peonies and a floral swing photo booth", {}, _garden),
    ("Modern minimalis hitam putih, tanpa bunga, kursi ghost", {}, _minimal_no_flowers),
    ("Corporate launch in brand colors with uplights", {"brand_colors": ["#E30613", "#003DA5"]}, _corporate),
    ("tema hijau sage dengan banyak eucalyptus, taplak linen krem, kursi crossback kayu", {}, _sage),
    ("draperi plafon putih sifon, uplight ungu di dinding, resepsi malam 500 tamu", {}, _drapery),
    ("jangan pakai emas, warna dusty pink dan biru muda, kursi tiffany putih dengan pita dusty pink", {}, _no_gold),
    ("backdrop bunga merah di pelaminan, red carpet, tanpa photo booth", {}, _backdrop_red),
    ("Tema rustic tapi bukan boho, bunga matahari kuning", {}, _rustic_not_boho),
    ("Lots of white roses and baby's breath, champagne linens, crystal chandeliers, elegant evening", {}, _white_roses),
    ("Javanese wedding, gebyok backdrop, janur at the entrance, melati, night reception", {}, _javanese_en),
    ("Dekorasi akad nikah nuansa islami, putih hijau, anggrek putih, tanpa musik", {}, _islami),
    ("tema Bali modern with white frangipani dan lampu temaram", {}, _bali_modern_mixed),
    ("Lilac and lavender garden theme, light pink peonies, fairy lights, outdoor afternoon", {}, _lilac),
    ("Tanpa warna merah, tema klasik putih gading", {}, _no_red),
    ("dark green and gold, bold, dramatic lighting", {}, _dark_green),
]


@pytest.mark.parametrize(("text", "kwargs", "check"), CASES, ids=[c[0][:40] for c in CASES])
def test_brief_texts(text: str, kwargs: dict[str, Any], check: Callable[..., None]) -> None:
    parsed, key, brief = build(text, **kwargs)
    assert brief.source == "rules" and brief.theme_key == key and 2 <= len(brief.palette) <= 7
    assert sum(1 for c in brief.palette if c.role == "primary") == 1
    check(parsed, key, brief)


def test_case_count_covers_both_languages() -> None:
    locales = [parse_text(text).locale for text, _, _ in CASES]
    assert len(CASES) >= 25 and locales.count("id") >= 10 and locales.count("en") >= 8


# ---------------------------------------------------------------------------------------------
# parser units
# ---------------------------------------------------------------------------------------------
def test_tokenize_handles_reduplication_suffixes_and_hyphens() -> None:
    assert tokenize("Bunga-bunganya merah-putih di langit-langit, lampu kelap-kelip!") == [
        "bunga", "merah", "putih", "di", "langit-langit", ",", "lampu", "kelap-kelip", "!"]
    assert tokenize("baby’s breath, Café, bunganya") == ["babys", "breath", ",", "cafe", "bunga"]


def test_detect_locale() -> None:
    assert detect_locale("tema merah dengan banyak bunga") == "id"
    assert detect_locale("red theme with lots of flowers") == "en"
    assert detect_locale("rustic", default="en") == "en" and detect_locale("boho") == "id"


@pytest.mark.parametrize(
    ("text", "density", "negated"),
    [
        ("tidak terlalu banyak bunga", "medium", False),
        ("not too many flowers", "medium", False),
        ("tidak banyak bunga", "low", False),
        ("tanpa bunga", None, True),
        ("no flowers at all", None, True),
        ("bunga lebat dan penuh", "high", False),
        ("simple saja, sedikit bunga", "low", False),
    ],
)
def test_density_and_flower_negation(text: str, density: str | None, negated: bool) -> None:
    parsed = parse_text(text)
    assert parsed.density == density and parsed.no_flowers is negated


def test_negation_scope_stops_at_clause_and_positive_words() -> None:
    parsed = parse_text("tanpa lilin dan lampu gantung, tapi pakai fairy lights dengan mawar")
    assert parsed.lighting == {"candles": False, "chandeliers": False, "fairy_lights": True}
    assert [f.type for f in parsed.flowers] == ["rose"] and parsed.negated_flowers == []
    parsed = parse_text("no candles on the tables, white linens")
    assert parsed.lighting == {"candles": False} and parsed.negated_zones == []
    parsed = parse_text("jangan pakai warna emas atau perak")
    assert len(parsed.negated_colors) == 2 and parsed.colors == []
    parsed = parse_text("bukan merah tapi biru")
    assert [c.key for c in parsed.colors] == ["blue"] and parsed.negated_colors == ["#B3001B"]


def test_zone_scopes_both_word_orders() -> None:
    parsed = parse_text("mawar merah di pelaminan dan hydrangea di aisle")
    assert [(f.type, f.zones) for f in parsed.flowers] == [("rose", ["pelaminan"]), ("hydrangea", ["aisle"])]
    parsed = parse_text("pelaminan pakai melati, aisle pakai karpet putih")
    assert parsed.flowers[0].zones == ["pelaminan"]
    assert parsed.elements[0].element == "aisle_runner" and parsed.elements[0].zone == "aisle"
    parsed = parse_text("white orchids along the aisle and entrance")
    assert parsed.flowers[0].zones == ["aisle", "entrance"]
    parsed = parse_text("karpet merah di pelaminan, arch bunga di photo booth, tirai di dinding")
    assert [(e.element, e.zone, e.params) for e in parsed.elements] == [
        ("carpet", "pelaminan", {"color_hex": "#B3001B"}),
        ("backdrop", "photo_booth", {"style": "arch"}),
        ("wall_drape", "wall", {}),
    ]


def test_color_adjacency_modifiers_and_roles() -> None:
    parsed = parse_text("red roses and white linens", locale="en")
    assert [(c.key, c.attached_to) for c in parsed.colors] == [("red", "flower"), ("white", "element")]
    parsed = parse_text("mawar merah, taplak putih")
    assert parsed.flowers[0].hex == "#B3001B" and parsed.elements[0].params == {"color_hex": "#FFFFFF"}
    parsed = parse_text("kuning muda dan light pink")
    yellow, pink = parsed.colors
    assert yellow.hex != "#F2C94C" and pink.hex != "#F4A6B8" and all(c.attached_to is None for c in parsed.colors)
    parsed = parse_text("tema putih dengan aksen emas, dominan hijau")
    assert {c.key: c.role_hint for c in parsed.colors} == {"white": None, "gold": "accent", "green": "primary"}
    parsed = parse_text("merah emas dengan peony")  # a color before "dengan" never describes the next noun
    assert parsed.flowers[0].hex is None


def test_mood_scoring_prefers_explicit_time() -> None:
    assert parse_text("akad pagi, resepsi malam").mood is None
    assert parse_text("resepsi di siang hari").mood == "day"
    assert parse_text("akad nikah").mood == "day" and parse_text("gala dinner").mood == "evening"


def test_flower_synonyms() -> None:
    for word, flower_type in (("Roses", "rose"), ("baby's breath", "baby_breath"), ("anggrek bulan", "orchid"),
                              ("kamboja", "frangipani"), ("bunga matahari", "sunflower"), ("calla lilies",
                                                                                            "calla_lily"),
                              ("dedaunan", "mixed_greenery"), ("seruni", "chrysanthemum")):
        assert flower_from_text(word) == flower_type
    assert flower_from_text("cactus") is None and flower_from_text(None) is None


@pytest.mark.parametrize(
    ("text", "event_type", "expected"),
    [
        ("dekorasi untuk acara", "sangjit", "sangjit_red_gold"),
        ("dekorasi untuk acara", "product_launch", "corporate_brand"),
        ("tema rustic", "corporate", "rustic_greenery"),
        ("nuansa Bali", "corporate", "adat_bali"),
        ("tema modern", None, "modern_minimalist"),
        ("warna hijau", None, "rustic_greenery"),
        ("warna navy", None, "modern_minimalist"),
        ("blush and lilac", None, "garden_party"),
        ("sesuatu yang cantik", None, "white_gold_classic"),
        ("tema rustic tapi bukan rustic", None, "white_gold_classic"),
    ],
)
def test_base_selection(text: str, event_type: str | None, expected: str) -> None:
    assert select_base_key(parse_text(text), event_type=event_type) == expected


def test_reference_hints_merge_into_rules_brief() -> None:
    reference = {"palette": [{"hex": "#2E7D32", "role": "primary", "name": "Hijau"}],
                 "cues": {"mood": "day", "flowers": ["mixed_greenery"], "materials": ["wood"],
                          "style_tags": ["greenery"], "elements": ["photo_booth"]}}
    _, _, brief = build("dekorasi resepsi", base_key="white_gold_classic", reference=reference)
    assert brief.mood == "evening"  # "resepsi" in the text beats the reference mood
    assert any(c.hex == "#2E7D32" for c in brief.palette) and "greenery" in brief.style_tags
    assert "wood" in brief.materials and "photo_booth" in brief.zones
    _, _, brief = build("dekorasi cantik", base_key="white_gold_classic", reference=reference)
    assert brief.mood == "day" and primary(brief) == "#2E7D32"
    assert flower(brief, "mixed_greenery") is not None


# ---------------------------------------------------------------------------------------------
# API (Gemini disabled in tests → rules path)
# ---------------------------------------------------------------------------------------------
def _parse(client, actor, text: str, **extra):
    return client.post(f"{API}/briefs/parse", json={"text": text, **extra}, headers=actor.headers)


def test_parse_prd_example_via_api(client, owner, db) -> None:
    response = _parse(client, owner, PRD_EXAMPLE)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["source"] == "rules" and body["model"] == "rules-v1" and body["locale"] == "id"
    assert body["source_text"] == PRD_EXAMPLE and body["scene_id"] is None and body["scene_revision"] is None
    structured = body["structured"]
    assert structured["palette"][0] == {"hex": "#B3001B", "role": "primary", "name": "Merah"}
    rose = next(f for f in structured["flowers"] if f["type"] == "rose")
    assert rose == {"type": "rose", "color_hex": "#B3001B", "density": "high"}
    assert structured["adat"] == "jawa" and "modern" in structured["style_tags"]
    assert structured["source"] == "rules" and structured["theme_key"] == "adat_jawa"
    db.expire_all()
    row = db.get(DesignBrief, body["id"])
    jawa = db.scalar(select(Theme).where(Theme.org_id.is_(None), Theme.key == "adat_jawa"))
    assert row.theme_id == jawa.id == body["theme_id"] and row.created_by == owner.user_id
    assert row.structured == structured


def test_parse_maps_only_own_active_catalog_items(client, owner, other_org, db) -> None:
    arch = orm_item(db, owner.org_id, name="Red Rose Arch", category="arch", flower_types=["rose"],
                    colors=[{"hex": "#B3001B", "name": "red"}], suitable_zones=["aisle", "entrance"])
    chair = orm_item(db, owner.org_id, name="Tiffany Chair Gold", category="chair", colors=[{"hex": "#D4AF37",
                                                                                            "name": "gold"}])
    orm_item(db, owner.org_id, name="Concept Red Roses", category="florals", flower_types=["rose"], is_concept=True)
    orm_item(db, owner.org_id, name="Archived Red Rose Stand", category="flower_stand", flower_types=["rose"],
             status="archived")
    foreign = orm_item(db, other_org.org_id, name="Red Rose Arch Deluxe", category="arch", flower_types=["rose"])
    db.commit()
    response = _parse(client, owner, "tema merah romantis, banyak mawar merah di aisle, kursi tiffany emas")
    assert response.status_code == 201, response.text
    structured = response.json()["structured"]
    ids = {m["item_id"] for m in structured["catalog_matches"]}
    assert arch.id in ids and chair.id in ids and foreign.id not in ids and len(ids) == 2
    aisle = next(m for m in structured["catalog_matches"] if m["item_id"] == arch.id)
    assert aisle["zone"] in ("aisle", "entrance") and aisle["reason"]
    aisle_flowers = [e for e in structured["zones"]["aisle"]["elements"] if e["element"] == "flowers"]
    assert any(arch.id in e["catalog_item_ids"] for e in aisle_flowers)
    assert "price" not in response.text


def test_parse_quantity_hints_use_the_event(client, owner, db) -> None:
    event = orm_event(db, owner.org_id, guest_count=300, seats_per_table=10)
    orm_item(db, owner.org_id, name="Ivory Table Linen", category="table_linen", colors=[{"hex": "#FFFFF0"}])
    orm_item(db, owner.org_id, name="Banquet Chair", category="chair")
    db.commit()
    response = _parse(client, owner, "taplak putih dan kursi banquet", event_id=event.id)
    assert response.status_code == 201, response.text
    hints = {m["reason"].split(":")[0]: m["quantity_hint"] for m in response.json()["structured"]["catalog_matches"]}
    assert hints["Taplak meja"] == 30 and hints["Kursi"] == 300
    assert response.json()["event_id"] == event.id


def test_parse_event_type_selects_the_base(client, owner, db) -> None:
    event = orm_event(db, owner.org_id, event_type="sangjit")
    db.commit()
    body = _parse(client, owner, "dekorasi untuk acara keluarga", event_id=event.id).json()
    assert body["structured"]["theme_key"] == "sangjit_red_gold" and body["structured"]["adat"] == "tionghoa"


def test_parse_links_scene_and_guards_revision(client, owner, db) -> None:
    event = orm_event(db, owner.org_id)
    scene = orm_scene(db, event)
    db.commit()
    first = _parse(client, owner, PRD_EXAMPLE, scene_id=scene.id, base_revision=0)
    assert first.status_code == 201 and first.json()["scene_revision"] == 1
    assert first.json()["event_id"] == event.id
    db.expire_all()
    assert scene.brief_id == first.json()["id"] and scene.theme_id == first.json()["theme_id"]
    stale = _parse(client, owner, "tema putih", scene_id=scene.id, base_revision=0)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "scene.revision_conflict"
    assert _parse(client, owner, "tema putih", scene_id=scene.id).json()["scene_revision"] == 2


def test_parse_with_explicit_theme_keeps_it(client, owner) -> None:
    created = client.post(f"{API}/themes", json={
        "name": {"en": "Our Sage"}, "palette": [{"hex": "#9CAF88", "role": "primary"}, {"hex": "#FFFFFF",
                                                                                         "role": "neutral"}],
        "elements": {"aisle": [{"element": "aisle_runner", "params": {"color_hex": "#FFFFFF"}}]},
    }, headers=owner.headers).json()
    body = _parse(client, owner, "nuansa Jawa, banyak melati", theme_id=created["id"]).json()
    assert body["theme_id"] == created["id"] and body["structured"]["theme_key"] == "our_sage"
    assert body["structured"]["adat"] == "jawa" and primary(DesignBriefStructured.model_validate(
        body["structured"])) == "#9CAF88"
    assert any(f["type"] == "jasmine" and f["density"] == "high" for f in body["structured"]["flowers"])


def test_parse_locale_detection_and_override(client, owner) -> None:
    english = _parse(client, owner, "white and gold with lots of roses").json()
    assert english["locale"] == "en" and english["structured"]["title"].startswith("White & Gold Classic")
    forced = _parse(client, owner, "white and gold with lots of roses", locale="id").json()
    assert forced["locale"] == "id" and forced["structured"]["title"].startswith("Klasik Putih & Emas")


@pytest.mark.parametrize(
    "payload",
    [
        {"text": ""},
        {"text": "   "},
        {"text": "x" * 2001},
        {"text": "merah", "locale": "fr"},
        {"text": "merah", "unknown": 1},
        {"text": "merah", "base_revision": -1},
        {},
    ],
)
def test_parse_validation_errors(client, owner, payload) -> None:
    response = client.post(f"{API}/briefs/parse", json=payload, headers=owner.headers)
    assert response.status_code == 422 and response.json()["error"]["code"] == "validation_error"


def test_parse_permissions_and_cross_org(client, owner, other_org, make_member, db) -> None:
    for role in ("crew", "sales"):
        response = _parse(client, make_member(role), "tema merah")
        assert response.status_code == 403 and response.json()["error"]["code"] == "auth.forbidden"
    assert _parse(client, make_member("designer"), "tema merah").status_code == 201
    theme = client.post(f"{API}/themes", json={"name": {"en": "Mine"}, "palette": [
        {"hex": "#B3001B", "role": "primary"}, {"hex": "#FFFFFF", "role": "neutral"}]}, headers=owner.headers).json()
    foreign_event = orm_event(db, other_org.org_id)
    db.commit()
    for payload, code in (({"theme_id": theme["id"]}, "themes.not_found"),
                          ({"event_id": foreign_event.id}, "event.not_found"),
                          ({"reference_image_id": "0" * 32}, "themes.reference_not_found")):
        response = _parse(client, other_org, "tema merah", **payload)
        assert response.status_code == 404 and response.json()["error"]["code"] == code
