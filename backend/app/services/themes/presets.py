"""Global theme presets (DV-FR-20), seeded into ``themes`` (``org_id IS NULL``, ``is_preset``) at start-up.

Each preset: bilingual name/description, a fitting palette (``{hex, role, name, name_i18n}``), elements per
zone using the element controls of :mod:`.element_schema` (``{element, params, catalog_item_ids, notes,
notes_i18n}`` – ``notes`` is English for prompts, ``notes_i18n`` holds both languages for the UI), mood,
materials (keys of :data:`app.services.themes.vocab.MATERIALS`), flowers, style tags and adat.

The regional adat presets (Jawa, Sunda, Minang, Batak, Bali, Betawi, Bugis) and Sangjit are researched
interpretations of each tradition's characteristic elements; they ship with ``review_status =
"needs_review"`` until pilot decorators have reviewed them with reference photos (PRD risk "Regional adat
styles look wrong or generic"). Sacred objects (e.g. Balinese offerings) are deliberately not used as decor.

``corporate_brand`` stores a neutral navy/silver palette; briefs built from it take the organization's
``brand_colors`` instead (see :func:`app.services.themes.builder.brand_palette`).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

CORPORATE_KEY = "corporate_brand"


def _n(en: str, id_: str) -> dict[str, str]:
    return {"en": en, "id": id_}


def _c(hex_color: str, role: str, en: str, id_: str) -> dict[str, Any]:
    return {"hex": hex_color, "role": role, "name": en, "name_i18n": _n(en, id_)}


def _e(element: str, notes: tuple[str, str] | None = None, **params: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"element": element, "params": params, "catalog_item_ids": [], "notes": ""}
    if notes:
        out["notes"] = notes[0]
        out["notes_i18n"] = _n(*notes)
    return out


def _f(flower: str, hex_color: str | None, density: str = "medium") -> dict[str, Any]:
    return {"type": flower, "color_hex": hex_color, "density": density}


def _light(temperature: str = "warm", *, uplights: bool = False, uplight_hex: str | None = None,
           chandeliers: bool = False, fairy_lights: bool = False, candles: bool = False,
           intensity: str = "medium", notes: tuple[str, str] | None = None) -> dict[str, Any]:
    return _e("lighting", notes, temperature=temperature, uplights=uplights, uplight_hex=uplight_hex,
              chandeliers=chandeliers, fairy_lights=fairy_lights, candles=candles, intensity=intensity)


@dataclass(frozen=True)
class PresetDef:
    key: str
    name: dict[str, str]
    description: dict[str, str]
    palette: list[dict[str, Any]]
    elements: dict[str, list[dict[str, Any]]]
    mood: str
    materials: list[str]
    flowers: list[dict[str, Any]]
    style_tags: list[str]
    adat: str | None
    review_status: str
    sort_order: int

    def row_values(self) -> dict[str, Any]:
        """Column values of the ``themes`` row (deep copies; JSON-safe)."""
        return {
            "name": copy.deepcopy(self.name),
            "description": copy.deepcopy(self.description),
            "palette": copy.deepcopy(self.palette),
            "elements": copy.deepcopy(self.elements),
            "mood": self.mood,
            "materials": list(self.materials),
            "flowers": copy.deepcopy(self.flowers),
            "style_tags": list(self.style_tags),
            "adat": self.adat,
            "is_preset": True,
            "sort_order": self.sort_order,
        }


_PRESET_LIST: list[PresetDef] = [
    # -----------------------------------------------------------------------------------------
    PresetDef(
        key="white_gold_classic",
        name=_n("White & Gold Classic", "Klasik Putih & Emas"),
        description=_n(
            "Timeless white florals, champagne linens and gold chiavari chairs under crystal chandeliers: "
            "an elegant ballroom classic.",
            "Rangkaian bunga putih yang abadi, taplak champagne, dan kursi tiffany emas di bawah lampu kristal: "
            "klasik ballroom yang elegan.",
        ),
        palette=[
            _c("#FFFFFF", "primary", "Pure white", "Putih bersih"),
            _c("#F3E5AB", "secondary", "Champagne", "Champagne"),
            _c("#C9A227", "metallic", "Antique gold", "Emas antik"),
            _c("#FFFFF0", "neutral", "Ivory", "Gading"),
        ],
        elements={
            "pelaminan": [
                _e("backdrop", ("White carved panels with gold trim and a floral crown",
                                "Panel ukir putih dengan list emas dan mahkota bunga"),
                   style="panel", color_hex="#FFFFFF"),
                _e("flowers", type="rose", color_hex="#FFFFFF", density="high"),
                _e("flowers", type="hydrangea", color_hex="#FFFFFF", density="medium"),
                _e("chair", ("Gold-framed bridal sofa with ivory upholstery",
                             "Sofa pengantin berangka emas dengan jok gading"), style="sofa", color_hex="#C9A227"),
                _e("carpet", style="plain", color_hex="#FFFFF0"),
            ],
            "aisle": [
                _e("aisle_runner", color_hex="#FFFFFF", material="carpet", width_m=1.2),
                _e("flowers", ("Tall gold flower stands with white roses on both sides",
                               "Standing bunga emas tinggi dengan mawar putih di kedua sisi"),
                   type="rose", color_hex="#FFFFFF", density="medium"),
            ],
            "entrance": [
                _e("entrance_gate", style="floral_arch", color_hex="#FFFFFF"),
                _e("signage", style="acrylic", color_hex="#C9A227"),
            ],
            "ceiling": [
                _e("ceiling_drapery", style="swag", color_hex="#FFFFFF", fabric="chiffon"),
                _light("warm", uplights=True, uplight_hex="#FFE9B0", chandeliers=True, candles=True,
                       notes=("Crystal chandeliers", "Lampu gantung kristal")),
            ],
            "tables": [
                _e("table_linen", color_hex="#FFFFFF", overlay_hex="#F3E5AB", style="overlay"),
                _e("centerpiece", ("Tall gold candelabra with white roses", "Kandelabra emas tinggi dengan mawar putih"),
                   style="tall", color_hex="#FFFFFF"),
            ],
            "chair": [_e("chair", style="tiffany", color_hex="#C9A227", cover=False)],
            "wall": [_e("wall_drape", style="pleated", color_hex="#FFFFFF", fabric="satin")],
            "pillar": [_e("pillar_wrap", style="floral", color_hex="#FFFFFF")],
            "photo_booth": [_e("photo_booth", style="floral_wall", color_hex="#FFFFFF", width_m=2.4)],
        },
        mood="evening",
        materials=["satin", "chiffon", "gold metal", "crystal", "glass"],
        flowers=[_f("rose", "#FFFFFF", "high"), _f("hydrangea", "#FFFFFF"), _f("baby_breath", "#FFFFFF")],
        style_tags=["classic", "elegant", "luxury"],
        adat=None,
        review_status="approved",
        sort_order=10,
    ),
    # -----------------------------------------------------------------------------------------
    PresetDef(
        key="red_romance",
        name=_n("Red Romance", "Romansa Merah"),
        description=_n(
            "Deep red roses, burgundy velvet and candlelight for a passionate evening reception with gold accents.",
            "Mawar merah pekat, beludru burgundi, dan cahaya lilin untuk resepsi malam yang romantis "
            "dengan aksen emas.",
        ),
        palette=[
            _c("#B3001B", "primary", "Rose red", "Merah mawar"),
            _c("#800020", "secondary", "Burgundy", "Burgundi"),
            _c("#F4C2C2", "accent", "Blush pink", "Merah muda lembut"),
            _c("#D4AF37", "metallic", "Gold", "Emas"),
            _c("#FFFFFF", "neutral", "White", "Putih"),
        ],
        elements={
            "pelaminan": [
                _e("backdrop", ("Wall of red roses framed in gold", "Dinding mawar merah berbingkai emas"),
                   style="floral_wall", color_hex="#B3001B"),
                _e("flowers", type="rose", color_hex="#B3001B", density="high"),
                _e("chair", ("Burgundy velvet bridal sofa", "Sofa pengantin beludru burgundi"),
                   style="sofa", color_hex="#800020"),
            ],
            "aisle": [
                _e("aisle_runner", ("White runner scattered with red rose petals",
                                    "Karpet putih bertabur kelopak mawar merah"),
                   color_hex="#FFFFFF", material="petals"),
                _e("flowers", type="rose", color_hex="#B3001B", density="high"),
                _light("warm", candles=True, intensity="soft",
                       notes=("Candles in glass holders lining the aisle", "Lilin dalam gelas di sepanjang aisle")),
            ],
            "entrance": [_e("entrance_gate", style="floral_arch", color_hex="#B3001B")],
            "ceiling": [
                _e("ceiling_drapery", style="canopy", color_hex="#FFFFFF", fabric="voile"),
                _light("warm", uplights=True, uplight_hex="#B3001B", chandeliers=True, fairy_lights=True,
                       candles=True, intensity="dramatic"),
            ],
            "tables": [
                _e("table_linen", color_hex="#800020", overlay_hex="#D4AF37", style="overlay"),
                _e("centerpiece", ("Low red roses with candles", "Mawar merah rendah dengan lilin"),
                   style="candles", color_hex="#B3001B"),
            ],
            "chair": [_e("chair", style="tiffany", color_hex="#D4AF37", sash_hex="#B3001B")],
            "wall": [_e("wall_drape", style="pleated", color_hex="#800020", fabric="velvet")],
            "photo_booth": [_e("photo_booth", style="floral_wall", color_hex="#B3001B")],
        },
        mood="evening",
        materials=["velvet", "satin", "gold metal", "glass", "candles"],
        flowers=[_f("rose", "#B3001B", "high"), _f("peony", "#F4C2C2"), _f("ranunculus", "#800020")],
        style_tags=["romantic", "classic", "luxury"],
        adat=None,
        review_status="approved",
        sort_order=20,
    ),
    # -----------------------------------------------------------------------------------------
    PresetDef(
        key="rustic_greenery",
        name=_n("Rustic Greenery", "Rustik Hijau Dedaunan"),
        description=_n(
            "Lush eucalyptus and greenery, raw wood, burlap and fairy lights. Relaxed, natural and warm.",
            "Dedaunan eukaliptus yang rimbun, kayu alami, kain goni, dan lampu tumblr. Santai, alami, dan hangat.",
        ),
        palette=[
            _c("#5E7F4F", "primary", "Leaf green", "Hijau daun"),
            _c("#9CAF88", "secondary", "Sage", "Hijau sage"),
            _c("#8B5A2B", "accent", "Natural wood", "Kayu alami"),
            _c("#F5F0E6", "neutral", "Natural linen", "Linen alami"),
            _c("#FFFFFF", "neutral", "White", "Putih"),
        ],
        elements={
            "pelaminan": [
                _e("backdrop", ("Greenery wall in a raw-wood frame", "Dinding dedaunan dalam bingkai kayu alami"),
                   style="greenery_wall", color_hex="#5E7F4F"),
                _e("flowers", type="eucalyptus", color_hex="#9CAF88", density="high"),
                _e("flowers", type="rose", color_hex="#FFFFFF", density="medium"),
                _e("chair", ("Wooden bench with linen cushions", "Bangku kayu dengan bantal linen"),
                   style="sofa", color_hex="#8B5A2B"),
            ],
            "aisle": [
                _e("aisle_runner", ("Burlap or linen runner with lanterns", "Runner goni atau linen dengan lentera"),
                   color_hex="#F5F0E6", material="fabric"),
                _e("flowers", type="mixed_greenery", color_hex="#5E7F4F", density="medium"),
            ],
            "entrance": [
                _e("entrance_gate", style="rustic_wood", color_hex="#8B5A2B"),
                _e("signage", style="wooden", color_hex="#8B5A2B"),
            ],
            "ceiling": [
                _light("warm", fairy_lights=True, candles=True, intensity="soft",
                       notes=("Fairy lights and Edison bulbs with hanging greenery",
                              "Lampu tumblr dan bohlam Edison dengan dedaunan gantung")),
                _e("flowers", type="mixed_greenery", color_hex="#5E7F4F", density="medium"),
            ],
            "tables": [
                _e("table_linen", color_hex="#F5F0E6", style="runner"),
                _e("centerpiece", ("Eucalyptus garland with candles in glass jars",
                                   "Untaian eukaliptus dengan lilin dalam toples kaca"),
                   style="greenery", color_hex="#5E7F4F"),
            ],
            "chair": [_e("chair", style="crossback", color_hex="#8B5A2B")],
            "pillar": [_e("pillar_wrap", style="greenery", color_hex="#5E7F4F")],
            "photo_booth": [_e("photo_booth", style="greenery_wall", color_hex="#5E7F4F")],
        },
        mood="day",
        materials=["wood", "burlap", "jute", "lace", "glass"],
        flowers=[_f("eucalyptus", "#9CAF88", "high"), _f("mixed_greenery", "#5E7F4F", "high"),
                 _f("rose", "#FFFFFF"), _f("baby_breath", "#FFFFFF", "low")],
        style_tags=["rustic", "natural", "garden", "greenery"],
        adat=None,
        review_status="approved",
        sort_order=30,
    ),
    # -----------------------------------------------------------------------------------------
    PresetDef(
        key="modern_minimalist",
        name=_n("Modern Minimalist", "Modern Minimalis"),
        description=_n(
            "Clean lines in white and charcoal, sculptural calla lilies and acrylic accents: less is more.",
            "Garis bersih dalam putih dan hitam arang, calla lily yang sculptural, dan aksen akrilik: "
            "sederhana namun berkelas.",
        ),
        palette=[
            _c("#FFFFFF", "primary", "White", "Putih"),
            _c("#2B2B2B", "secondary", "Charcoal black", "Hitam arang"),
            _c("#E5E5E5", "neutral", "Light gray", "Abu-abu muda"),
            _c("#8FA382", "accent", "Muted sage", "Hijau sage redup"),
            _c("#C0C0C0", "metallic", "Brushed silver", "Perak doff"),
        ],
        elements={
            "pelaminan": [
                _e("backdrop", ("Clean white panel with a black geometric frame",
                                "Panel putih polos dengan bingkai geometris hitam"),
                   style="minimal", color_hex="#FFFFFF"),
                _e("flowers", type="calla_lily", color_hex="#FFFFFF", density="low"),
                _e("chair", style="ghost", color_hex="#F5F5F5"),
            ],
            "aisle": [
                _e("aisle_runner", color_hex="#FFFFFF", material="mirror"),
                _e("flowers", ("Clear acrylic pedestals with single orchid stems",
                               "Pedestal akrilik bening dengan anggrek tunggal"),
                   type="orchid", color_hex="#FFFFFF", density="low"),
            ],
            "entrance": [
                _e("entrance_gate", style="minimal", color_hex="#2B2B2B"),
                _e("signage", style="acrylic", color_hex="#2B2B2B"),
            ],
            "ceiling": [
                _light("neutral", uplights=True, uplight_hex="#FFFFFF", intensity="medium",
                       notes=("Linear pendant lights", "Lampu gantung linear")),
            ],
            "tables": [
                _e("table_linen", color_hex="#FFFFFF", style="fitted"),
                _e("centerpiece", style="low", color_hex="#FFFFFF"),
            ],
            "chair": [_e("chair", style="ghost", color_hex="#F5F5F5")],
            "photo_booth": [_e("photo_booth", style="frame", color_hex="#2B2B2B")],
        },
        mood="day",
        materials=["acrylic", "glass", "silver metal", "stretch fabric"],
        flowers=[_f("calla_lily", "#FFFFFF"), _f("orchid", "#FFFFFF", "low"), _f("eucalyptus", "#8FA382", "low")],
        style_tags=["modern", "minimalist", "clean"],
        adat=None,
        review_status="approved",
        sort_order=40,
    ),
    # -----------------------------------------------------------------------------------------
    PresetDef(
        key="boho",
        name=_n("Boho", "Boho"),
        description=_n(
            "Pampas grass, dried florals, macramé and rattan in terracotta and sand tones. Free-spirited and earthy.",
            "Rumput pampas, bunga kering, makrame, dan rotan dalam nuansa terakota dan pasir. Bebas dan membumi.",
        ),
        palette=[
            _c("#E2725B", "primary", "Terracotta", "Terakota"),
            _c("#DCAE96", "secondary", "Dusty pink", "Dusty pink"),
            _c("#F2E6D8", "neutral", "Sand", "Pasir"),
            _c("#C19A6B", "accent", "Camel", "Cokelat camel"),
            _c("#9CAF88", "accent", "Sage", "Hijau sage"),
        ],
        elements={
            "pelaminan": [
                _e("backdrop", ("Round arch with macramé and pampas", "Arch bulat dengan makrame dan pampas"),
                   style="arch", color_hex="#F2E6D8"),
                _e("flowers", type="pampas", color_hex="#E8D9C0", density="high"),
                _e("flowers", type="dried", color_hex="#C19A6B", density="medium"),
                _e("chair", ("Peacock rattan chairs", "Kursi rotan peacock"), style="rattan", color_hex="#C19A6B"),
                _e("carpet", ("Layered vintage rugs", "Tumpukan karpet vintage"), style="traditional",
                   color_hex="#B5654A"),
            ],
            "aisle": [
                _e("aisle_runner", ("Layered Persian-style rugs", "Karpet bergaya Persia bertumpuk"),
                   color_hex="#B5654A", material="carpet"),
                _e("flowers", type="pampas", color_hex="#E8D9C0", density="medium"),
            ],
            "entrance": [
                _e("entrance_gate", ("Triangle wooden arch with pampas and dried palm leaves",
                                     "Arch kayu segitiga dengan pampas dan daun palem kering"),
                   style="rustic_wood", color_hex="#C19A6B"),
            ],
            "ceiling": [
                _e("ceiling_drapery", style="canopy", color_hex="#F2E6D8", fabric="voile"),
                _light("warm", fairy_lights=True, candles=True, intensity="soft",
                       notes=("Rattan pendant lamps", "Lampu gantung rotan")),
            ],
            "tables": [
                _e("table_linen", color_hex="#F2E6D8", style="runner"),
                _e("centerpiece", style="low", color_hex="#DCAE96"),
            ],
            "chair": [_e("chair", style="rattan", color_hex="#C19A6B")],
            "photo_booth": [_e("photo_booth", ("Dried-flower and macramé wall", "Dinding bunga kering dan makrame"),
                               style="floral_wall", color_hex="#DCAE96")],
        },
        mood="day",
        materials=["rattan", "macrame", "jute", "linen", "wood", "terracotta", "dried botanicals"],
        flowers=[_f("pampas", "#E8D9C0", "high"), _f("dried", "#C19A6B"), _f("rose", "#DCAE96"),
                 _f("eucalyptus", "#9CAF88", "low")],
        style_tags=["boho", "natural", "rustic"],
        adat=None,
        review_status="approved",
        sort_order=50,
    ),
    # -----------------------------------------------------------------------------------------
    PresetDef(
        key="garden_party",
        name=_n("Garden Party", "Garden Party (Pesta Taman)"),
        description=_n(
            "Soft pastel blooms, hydrangeas and peonies, white wicker and a floral swing, fresh and joyful "
            "in daylight.",
            "Bunga pastel yang lembut, hortensia dan peony, perabot anyaman putih, dan ayunan bunga, segar dan "
            "ceria di siang hari.",
        ),
        palette=[
            _c("#F4A7B9", "primary", "Soft pink", "Merah muda lembut"),
            _c("#9CAF88", "secondary", "Sage green", "Hijau sage"),
            _c("#FFDAB9", "accent", "Peach", "Peach"),
            _c("#C8A2C8", "accent", "Lilac", "Ungu muda"),
            _c("#FFFFFF", "neutral", "White", "Putih"),
        ],
        elements={
            "pelaminan": [
                _e("backdrop", style="floral_wall", color_hex="#F4A7B9"),
                _e("flowers", type="hydrangea", color_hex="#C8A2C8", density="high"),
                _e("flowers", type="peony", color_hex="#F4A7B9", density="medium"),
                _e("chair", ("White wicker loveseat", "Kursi anyaman putih untuk berdua"), style="sofa",
                   color_hex="#FFFFFF"),
            ],
            "aisle": [
                _e("aisle_runner", color_hex="#FFFFFF", material="petals"),
                _e("flowers", type="hydrangea", color_hex="#FFFFFF", density="medium"),
            ],
            "entrance": [
                _e("entrance_gate", style="floral_arch", color_hex="#F4A7B9"),
                _e("signage", style="floral_frame", color_hex="#FFFFFF"),
            ],
            "ceiling": [
                _e("ceiling_drapery", ("Sheer tent canopy", "Kanopi tenda tipis"), style="canopy",
                   color_hex="#FFFFFF", fabric="voile"),
                _light("neutral", fairy_lights=True, intensity="soft"),
            ],
            "tables": [
                _e("table_linen", color_hex="#FFFFFF", overlay_hex="#F4A7B9", style="overlay"),
                _e("centerpiece", ("Mixed pastel blooms in vintage jars", "Bunga pastel campur dalam toples vintage"),
                   style="low", color_hex="#F4A7B9"),
            ],
            "chair": [_e("chair", style="crossback", color_hex="#FFFFFF")],
            "photo_booth": [_e("photo_booth", ("Floral swing", "Ayunan berhias bunga"), style="swing",
                               color_hex="#F4A7B9")],
        },
        mood="day",
        materials=["wicker", "linen", "glass", "lace"],
        flowers=[_f("hydrangea", "#C8A2C8", "high"), _f("peony", "#F4A7B9"), _f("rose", "#FFDAB9"),
                 _f("lisianthus", "#FFFFFF"), _f("mixed_greenery", "#9CAF88")],
        style_tags=["garden", "romantic", "pastel"],
        adat=None,
        review_status="approved",
        sort_order=60,
    ),
    # -----------------------------------------------------------------------------------------
    PresetDef(
        key="adat_jawa",
        name=_n("Javanese Traditional (Adat Jawa)", "Adat Jawa"),
        description=_n(
            "Classic Javanese (Solo–Yogyakarta) wedding decor: a carved-teak gebyok pelaminan, curved janur kuning "
            "and tuwuhan at the gate, melati roncean, a pair of kembar mayang and batik parang/kawung accents in "
            "sogan brown, prada gold, cream and janur green.",
            "Dekorasi pengantin Jawa klasik (Solo–Yogyakarta): pelaminan gebyok ukir kayu jati, janur kuning "
            "melengkung dan tuwuhan di gerbang, roncean melati, sepasang kembar mayang, serta aksen batik "
            "parang/kawung dalam warna cokelat sogan, emas prada, krem, dan hijau janur.",
        ),
        palette=[
            _c("#5C3A1E", "primary", "Sogan brown", "Cokelat sogan"),
            _c("#3E2412", "secondary", "Dark teak", "Kayu jati tua"),
            _c("#C9A227", "metallic", "Prada gold", "Emas prada"),
            _c("#F3E5C8", "neutral", "Cream", "Krem"),
            _c("#B8B23A", "accent", "Janur green", "Hijau janur"),
        ],
        elements={
            "pelaminan": [
                _e("backdrop", ("Carved-teak gebyok (Jepara/Kudus style) with prada-gold highlights as the "
                                "pelaminan backdrop",
                                "Gebyok ukir kayu jati (gaya Jepara/Kudus) dengan sentuhan emas prada sebagai "
                                "latar pelaminan"),
                   style="carved_gebyok", color_hex="#5C3A1E"),
                _e("flowers", ("Melati roncean (jasmine strings) draped over the gebyok and the bridal seat",
                               "Roncean melati menjuntai di gebyok dan kursi pengantin"),
                   type="jasmine", color_hex="#FFFFFF", density="high"),
                _e("flowers", ("A pair of kembar mayang (janur and leaf arrangements) flanking the pelaminan",
                               "Sepasang kembar mayang (rangkaian janur dan dedaunan) di kiri-kanan pelaminan"),
                   type="mixed_greenery", color_hex="#B8B23A", density="medium"),
                _e("flowers", type="rose", color_hex="#FFFFFF", density="medium"),
                _e("chair", ("Carved gilded bridal chairs with cream upholstery",
                             "Kursi pengantin ukir berlapis emas dengan jok krem"), style="sofa", color_hex="#C9A227"),
                _e("carpet", ("Batik parang motif carpet", "Karpet bermotif batik parang"), style="traditional",
                   color_hex="#5C3A1E"),
            ],
            "entrance": [
                _e("entrance_gate", ("Curved janur kuning with tuwuhan (pisang raja, cengkir gading, padi and tebu) "
                                     "on both sides of the gate",
                                     "Janur kuning melengkung dengan tuwuhan (pisang raja, cengkir gading, padi, dan "
                                     "tebu) di kedua sisi gerbang"),
                   style="janur", color_hex="#B8B23A"),
                _e("signage", ("Carved wooden welcome sign with a batik frame",
                               "Papan nama kayu ukir berbingkai batik"), style="wooden", color_hex="#5C3A1E"),
            ],
            "aisle": [
                _e("aisle_runner", ("Runner with a batik parang border", "Karpet dengan tepi motif batik parang"),
                   color_hex="#7B4B2A", material="carpet"),
                _e("flowers", ("Flower stands with jasmine and white roses", "Standing bunga melati dan mawar putih"),
                   type="jasmine", color_hex="#FFFFFF", density="medium"),
            ],
            "ceiling": [
                _e("ceiling_drapery", style="swag", color_hex="#F3E5C8", fabric="satin"),
                _light("warm", uplights=True, uplight_hex="#FFB347", chandeliers=True,
                       notes=("Lampu robyong (Javanese brass chandeliers)",
                              "Lampu robyong (lampu gantung kuningan khas Jawa)")),
            ],
            "tables": [
                _e("table_linen", ("Batik kawung overlays", "Overlay batik kawung"), color_hex="#F3E5C8",
                   overlay_hex="#5C3A1E", style="overlay"),
                _e("centerpiece", ("Jasmine and white roses in brass bowls", "Melati dan mawar putih dalam mangkuk kuningan"),
                   style="low", color_hex="#FFFFFF"),
            ],
            "chair": [_e("chair", style="banquet", color_hex="#F3E5C8", cover=True, sash_hex="#C9A227")],
            "wall": [_e("wall_drape", ("Sogan batik panels between the drapes", "Panel kain batik sogan di antara draperi"),
                        style="pleated", color_hex="#F3E5C8", fabric="satin")],
            "pillar": [_e("pillar_wrap", ("Melati roncean wrapped around the pillars", "Roncean melati melilit pilar"),
                          style="floral", color_hex="#FFFFFF")],
            "photo_booth": [_e("photo_booth", ("Mini gebyok or joglo-style frame with janur",
                                               "Gebyok mini atau bingkai bergaya joglo dengan janur"),
                               style="traditional", color_hex="#5C3A1E")],
        },
        mood="evening",
        materials=["carved teak (gebyok)", "batik", "janur (young coconut leaf)", "brass", "velvet",
                   "prada gold fabric"],
        flowers=[_f("jasmine", "#FFFFFF", "high"), _f("rose", "#FFFFFF"), _f("mixed_greenery", "#B8B23A")],
        style_tags=["traditional", "javanese", "classic", "elegant"],
        adat="jawa",
        review_status="needs_review",
        sort_order=110,
    ),
    # -----------------------------------------------------------------------------------------
    PresetDef(
        key="adat_sunda",
        name=_n("Sundanese Traditional (Adat Sunda)", "Adat Sunda"),
        description=_n(
            "Sundanese (West Java) wedding decor: a white-and-gold pelaminan crowned with a siger motif, bamboo "
            "and rattan craft, melati and soft pastel blooms. Graceful and light.",
            "Dekorasi pengantin Sunda (Jawa Barat): pelaminan putih-emas bermahkota motif siger, kerajinan bambu "
            "dan rotan, melati serta bunga pastel yang lembut. Anggun dan ringan.",
        ),
        palette=[
            _c("#FFFFFF", "primary", "White", "Putih"),
            _c("#D4AF37", "metallic", "Gold", "Emas"),
            _c("#A8D5BA", "accent", "Soft mint", "Hijau mint lembut"),
            _c("#F6C6C7", "accent", "Soft pink", "Merah muda lembut"),
            _c("#C8A27A", "neutral", "Natural bamboo", "Bambu alami"),
        ],
        elements={
            "pelaminan": [
                _e("backdrop", ("White panels with gold ornaments and a siger crown motif at the top",
                                "Panel putih berornamen emas dengan motif mahkota siger di puncaknya"),
                   style="siger_panel", color_hex="#FFFFFF"),
                _e("flowers", ("Melati roncean", "Roncean melati"), type="jasmine", color_hex="#FFFFFF",
                   density="high"),
                _e("flowers", type="rose", color_hex="#F6C6C7", density="medium"),
                _e("chair", style="sofa", color_hex="#D4AF37"),
            ],
            "entrance": [
                _e("entrance_gate", ("Bamboo (awi) gate with woven rattan and janur",
                                     "Gapura bambu (awi) dengan anyaman rotan dan janur"),
                   style="bamboo", color_hex="#C8A27A"),
                _e("signage", style="wooden", color_hex="#C8A27A"),
            ],
            "aisle": [
                _e("aisle_runner", color_hex="#FFFFFF", material="carpet"),
                _e("flowers", ("Bamboo flower stands with white orchids", "Standing bunga bambu dengan anggrek putih"),
                   type="orchid", color_hex="#FFFFFF", density="medium"),
            ],
            "ceiling": [
                _e("ceiling_drapery", style="swag", color_hex="#FFFFFF", fabric="voile"),
                _light("warm", uplights=True, uplight_hex="#FFE4B5", chandeliers=True, fairy_lights=True,
                       intensity="soft"),
            ],
            "tables": [
                _e("table_linen", color_hex="#FFFFFF", overlay_hex="#A8D5BA", style="overlay"),
                _e("centerpiece", ("Pastel blooms in woven bamboo baskets", "Bunga pastel dalam keranjang anyaman bambu"),
                   style="low", color_hex="#F6C6C7"),
            ],
            "chair": [_e("chair", style="rattan", color_hex="#C8A27A")],
            "photo_booth": [_e("photo_booth", ("Bamboo saung (hut) facade", "Fasad saung bambu"), style="traditional",
                               color_hex="#C8A27A")],
        },
        mood="day",
        materials=["bamboo", "rattan", "woven pandan", "satin", "gold metal", "janur (young coconut leaf)"],
        flowers=[_f("jasmine", "#FFFFFF", "high"), _f("rose", "#F6C6C7"), _f("orchid", "#FFFFFF")],
        style_tags=["traditional", "sundanese", "elegant", "pastel"],
        adat="sunda",
        review_status="needs_review",
        sort_order=120,
    ),
    # -----------------------------------------------------------------------------------------
    PresetDef(
        key="adat_minang",
        name=_n("Minangkabau Traditional (Adat Minang)", "Adat Minang"),
        description=_n(
            "Minangkabau (West Sumatra) pelaminan of layered songket and tabir in marawa red, black and gold with "
            "gold-thread embroidery, a draped langit-langit canopy, carano and gonjong roof motifs.",
            "Pelaminan Minangkabau (Sumatera Barat) dari songket dan tabir berlapis dalam warna marawa merah, hitam, "
            "dan emas bersulam benang emas, langit-langit kain yang menjuntai, carano, serta motif atap gonjong.",
        ),
        palette=[
            _c("#B0141B", "primary", "Minang red", "Merah Minang"),
            _c("#111111", "secondary", "Black", "Hitam"),
            _c("#D4AF37", "metallic", "Gold", "Emas"),
            _c("#E8B923", "accent", "Marawa yellow", "Kuning marawa"),
            _c("#F3E5C8", "neutral", "Cream", "Krem"),
        ],
        elements={
            "pelaminan": [
                _e("backdrop", ("Tiered pelaminan of layered songket and tabir with gold-thread embroidery and "
                                "gonjong motifs",
                                "Pelaminan bertingkat dari songket dan tabir berlapis bersulam benang emas dengan "
                                "motif gonjong"),
                   style="songket_tiered", color_hex="#B0141B"),
                _e("flowers", type="rose", color_hex="#B0141B", density="low"),
                _e("chair", ("Gold-embroidered banta gadang cushions with a carano (brass betel tray) in front",
                             "Banta gadang bersulam emas dengan carano (wadah sirih kuningan) di depan pelaminan"),
                   style="sofa", color_hex="#D4AF37"),
                _e("carpet", ("Songket-patterned carpet", "Karpet bermotif songket"), style="traditional",
                   color_hex="#B0141B"),
            ],
            "entrance": [
                _e("entrance_gate", ("Gate with a rumah gadang gonjong roof and marawa banners",
                                     "Gerbang beratap gonjong rumah gadang dengan umbul-umbul marawa"),
                   style="gonjong", color_hex="#B0141B"),
            ],
            "aisle": [
                _e("aisle_runner", ("Red runner with songket edges and marawa banners (black, red, yellow) along "
                                    "the way",
                                    "Karpet merah bertepi songket dengan umbul-umbul marawa (hitam, merah, kuning) "
                                    "di sepanjang jalur"),
                   color_hex="#B0141B", material="carpet"),
            ],
            "ceiling": [
                _e("ceiling_drapery", ("Langit-langit: layered embroidered cloth stretched above the pelaminan",
                                       "Langit-langit: kain berlapis bersulam yang dibentangkan di atas pelaminan"),
                   style="canopy", color_hex="#B0141B", fabric="satin"),
                _light("warm", uplights=True, uplight_hex="#E8B923", chandeliers=True),
            ],
            "tables": [
                _e("table_linen", ("Songket accents", "Aksen songket"), color_hex="#F3E5C8", overlay_hex="#B0141B",
                   style="overlay"),
                _e("centerpiece", ("Small brass carano", "Carano kuningan kecil"), style="low", color_hex="#D4AF37"),
            ],
            "chair": [_e("chair", style="banquet", color_hex="#B0141B", cover=True, sash_hex="#D4AF37")],
            "wall": [_e("wall_drape", ("Layered tabir curtains with gold embroidery", "Tabir berlapis bersulam emas"),
                        style="pleated", color_hex="#B0141B", fabric="satin")],
            "pillar": [_e("pillar_wrap", ("Marawa-striped fabric wraps", "Balutan kain bergaris warna marawa"),
                          style="fabric", color_hex="#111111")],
            "photo_booth": [_e("photo_booth", ("Miniature rumah gadang facade", "Fasad rumah gadang mini"),
                               style="traditional", color_hex="#B0141B")],
        },
        mood="evening",
        materials=["songket", "gold-thread embroidery", "satin", "velvet", "brass"],
        flowers=[_f("rose", "#B0141B"), _f("jasmine", "#FFFFFF", "low")],
        style_tags=["traditional", "minangkabau", "luxury"],
        adat="minang",
        review_status="needs_review",
        sort_order=130,
    ),
    # -----------------------------------------------------------------------------------------
    PresetDef(
        key="adat_batak",
        name=_n("Batak Traditional (Adat Batak)", "Adat Batak"),
        description=_n(
            "Batak Toba wedding decor in the three Batak colors (red, black and white): ulos ragi hotang drapes, "
            "gorga-carved and painted panels with singa-singa motifs and a rumah bolon roof gate.",
            "Dekorasi pernikahan Batak Toba dalam tiga warna Batak (merah, hitam, dan putih): kain ulos ragi "
            "hotang, panel berukir dan berlukis gorga dengan motif singa-singa, serta gerbang beratap rumah bolon.",
        ),
        palette=[
            _c("#9E1B1B", "primary", "Gorga red", "Merah gorga"),
            _c("#1A1A1A", "secondary", "Black", "Hitam"),
            _c("#F5F5F0", "neutral", "White", "Putih"),
            _c("#6E1414", "accent", "Ulos maroon", "Merah ulos"),
            _c("#C9A227", "metallic", "Gold", "Emas"),
        ],
        elements={
            "pelaminan": [
                _e("backdrop", ("Gorga-carved panels painted red, white and black with ulos ragi hotang draped across",
                                "Panel berukir gorga bercat merah, putih, dan hitam dengan ulos ragi hotang yang "
                                "dibentangkan"),
                   style="ulos_drape", color_hex="#9E1B1B"),
                _e("flowers", type="rose", color_hex="#F5F5F0", density="medium"),
                _e("chair", ("Bridal seat draped with ulos", "Kursi pengantin berselempang ulos"), style="sofa",
                   color_hex="#1A1A1A"),
            ],
            "entrance": [
                _e("entrance_gate", ("Gate shaped like a rumah bolon saddle roof with gorga ornaments and singa-singa "
                                     "heads",
                                     "Gerbang berbentuk atap pelana rumah bolon dengan ornamen gorga dan kepala "
                                     "singa-singa"),
                   style="rumah_bolon", color_hex="#9E1B1B"),
            ],
            "aisle": [
                _e("aisle_runner", ("Ulos borders along the runner", "Ulos di tepi karpet sepanjang jalur"),
                   color_hex="#9E1B1B", material="carpet"),
                _e("flowers", type="rose", color_hex="#9E1B1B", density="medium"),
            ],
            "ceiling": [
                _e("ceiling_drapery", style="swag", color_hex="#F5F5F0", fabric="satin"),
                _light("warm", uplights=True, uplight_hex="#9E1B1B", chandeliers=True),
            ],
            "tables": [
                _e("table_linen", ("Ulos table runners", "Table runner kain ulos"), color_hex="#F5F5F0",
                   overlay_hex="#9E1B1B", style="runner"),
                _e("centerpiece", style="low", color_hex="#9E1B1B"),
            ],
            "chair": [_e("chair", style="banquet", color_hex="#F5F5F0", cover=True, sash_hex="#9E1B1B")],
            "wall": [_e("wall_drape", ("Ulos panels and gorga boards", "Panel ulos dan papan gorga"),
                        style="pleated", color_hex="#9E1B1B", fabric="satin")],
            "pillar": [_e("pillar_wrap", ("Gorga-pattern wraps", "Balutan bermotif gorga"), style="fabric",
                          color_hex="#1A1A1A")],
            "photo_booth": [_e("photo_booth", ("Mini rumah bolon facade", "Fasad rumah bolon mini"),
                               style="traditional", color_hex="#9E1B1B")],
        },
        mood="day",
        materials=["ulos", "wood", "satin", "gold metal"],
        flowers=[_f("rose", "#9E1B1B"), _f("rose", "#F5F5F0"), _f("chrysanthemum", "#F5F5F0", "low")],
        style_tags=["traditional", "batak"],
        adat="batak",
        review_status="needs_review",
        sort_order=140,
    ),
    # -----------------------------------------------------------------------------------------
    PresetDef(
        key="adat_bali",
        name=_n("Balinese Traditional (Adat Bali)", "Adat Bali"),
        description=_n(
            "Balinese pawiwahan decor: a candi bentar split gate flanked by penjor of janur, gilded carved panels "
            "and prada gold fabric, kain poleng wraps, frangipani and tedung ceremonial umbrellas.",
            "Dekorasi pawiwahan Bali: gerbang candi bentar diapit penjor berhias janur, panel ukir berprada emas "
            "dan kain prada, balutan kain poleng, bunga kamboja (jepun), serta tedung (payung upacara).",
        ),
        palette=[
            _c("#F5C518", "primary", "Ceremonial yellow", "Kuning upacara"),
            _c("#C9A227", "metallic", "Prada gold", "Emas prada"),
            _c("#FFFFFF", "neutral", "White", "Putih"),
            _c("#111111", "secondary", "Poleng black", "Hitam poleng"),
            _c("#B3001B", "accent", "Red", "Merah"),
        ],
        elements={
            "entrance": [
                _e("entrance_gate", ("Candi bentar (split gate) in paras stone with a pair of penjor decorated with "
                                     "janur",
                                     "Candi bentar dari batu paras dengan sepasang penjor berhias janur"),
                   style="candi_bentar", color_hex="#8E8A7E"),
                _e("flowers", type="frangipani", color_hex="#FFFFFF", density="medium"),
            ],
            "pelaminan": [
                _e("backdrop", ("Gilded carved Balinese panels with prada fabric and lamak (janur hangings)",
                                "Panel ukir Bali berlapis prada dengan kain prada dan lamak janur"),
                   style="bali_carved_prada", color_hex="#C9A227"),
                _e("flowers", type="frangipani", color_hex="#FFFFFF", density="high"),
                _e("chair", ("Carved gilded bridal chairs", "Kursi pengantin ukir berprada emas"), style="sofa",
                   color_hex="#C9A227"),
            ],
            "aisle": [
                _e("aisle_runner", ("Frangipani petals with yellow and white tedung (ceremonial umbrellas) along the "
                                    "way",
                                    "Taburan bunga kamboja dengan tedung kuning dan putih di sepanjang jalur"),
                   color_hex="#FFFFFF", material="petals"),
            ],
            "pillar": [
                _e("pillar_wrap", ("Kain poleng (black-and-white checked cloth) wrapped around the pillars",
                                   "Kain poleng (kotak hitam-putih) membalut pilar"),
                   style="fabric", color_hex="#111111"),
            ],
            "ceiling": [
                _e("ceiling_drapery", style="straight", color_hex="#F5C518", fabric="satin"),
                _light("warm", uplights=True, uplight_hex="#FFB347", fairy_lights=True, candles=True,
                       intensity="soft"),
            ],
            "tables": [
                _e("table_linen", ("Prada fabric overlays", "Overlay kain prada"), color_hex="#FFFFFF",
                   overlay_hex="#F5C518", style="overlay"),
                _e("centerpiece", ("Frangipani in woven palm-leaf or coconut-shell bowls",
                                   "Kamboja dalam wadah anyaman janur atau batok kelapa"),
                   style="low", color_hex="#FFFFFF"),
            ],
            "chair": [_e("chair", style="banquet", color_hex="#FFFFFF", cover=True, sash_hex="#F5C518")],
            "wall": [_e("wall_drape", ("Yellow and gold prada drapes", "Draperi kuning dan kain prada"),
                        style="straight", color_hex="#F5C518", fabric="satin")],
            "photo_booth": [_e("photo_booth", ("Mini candi bentar with penjor", "Candi bentar mini dengan penjor"),
                               style="traditional", color_hex="#8E8A7E")],
        },
        mood="day",
        materials=["prada gold fabric", "kain poleng", "wood", "paras stone", "janur (young coconut leaf)", "bamboo"],
        flowers=[_f("frangipani", "#FFFFFF", "high"), _f("orchid", "#FFFFFF"), _f("mixed_greenery", "#B8B23A")],
        style_tags=["traditional", "balinese", "tropical"],
        adat="bali",
        review_status="needs_review",
        sort_order=150,
    ),
    # -----------------------------------------------------------------------------------------
    PresetDef(
        key="adat_betawi",
        name=_n("Betawi Traditional (Adat Betawi)", "Adat Betawi"),
        description=_n(
            "Betawi (Jakarta) wedding decor in red, green and gold: a pelaminan and gate trimmed with gigi balang "
            "ornaments, kembang kelapa along the way and a pair of ondel-ondel welcoming the guests.",
            "Dekorasi pernikahan Betawi dalam warna merah, hijau, dan emas: pelaminan dan gerbang berhias lisplang "
            "gigi balang, kembang kelapa di sepanjang jalur, dan sepasang ondel-ondel penyambut tamu.",
        ),
        palette=[
            _c("#C1121F", "primary", "Betawi red", "Merah Betawi"),
            _c("#1B7F3B", "secondary", "Betawi green", "Hijau Betawi"),
            _c("#D4AF37", "metallic", "Gold", "Emas"),
            _c("#F2C14E", "accent", "Kembang kelapa yellow", "Kuning kembang kelapa"),
            _c("#FFF8E7", "neutral", "Cream", "Krem"),
        ],
        elements={
            "entrance": [
                _e("entrance_gate", ("Gate trimmed with gigi balang (lisplang) ornaments, flanked by a pair of "
                                     "ondel-ondel",
                                     "Gerbang berhias lisplang gigi balang, diapit sepasang ondel-ondel"),
                   style="gigi_balang", color_hex="#1B7F3B"),
                _e("signage", style="wooden", color_hex="#C1121F"),
            ],
            "pelaminan": [
                _e("backdrop", ("Red-and-gold pelaminan with gigi balang trim and Betawi batik motifs",
                                "Pelaminan merah-emas dengan hiasan gigi balang dan motif batik Betawi"),
                   style="betawi_ornament", color_hex="#C1121F"),
                _e("flowers", type="rose", color_hex="#C1121F", density="medium"),
                _e("chair", style="sofa", color_hex="#D4AF37"),
            ],
            "aisle": [
                _e("aisle_runner", ("Kembang kelapa (colourful paper and foil flowers on bamboo sticks) along both "
                                    "sides",
                                    "Kembang kelapa (rangkaian kertas warna-warni pada batang bambu) di kedua sisi "
                                    "jalur"),
                   color_hex="#C1121F", material="carpet"),
                _e("flowers", type="chrysanthemum", color_hex="#F2C14E", density="medium"),
            ],
            "ceiling": [
                _e("ceiling_drapery", style="swag", color_hex="#FFF8E7", fabric="satin"),
                _light("warm", uplights=True, uplight_hex="#F2C14E", chandeliers=True),
            ],
            "tables": [
                _e("table_linen", color_hex="#FFF8E7", overlay_hex="#1B7F3B", style="overlay"),
                _e("centerpiece", style="low", color_hex="#C1121F"),
            ],
            "chair": [_e("chair", style="banquet", color_hex="#FFF8E7", cover=True, sash_hex="#C1121F")],
            "wall": [_e("wall_drape", style="pleated", color_hex="#1B7F3B", fabric="satin")],
            "photo_booth": [_e("photo_booth", ("Rumah kebaya facade with ondel-ondel",
                                               "Fasad rumah kebaya dengan ondel-ondel"),
                               style="traditional", color_hex="#1B7F3B")],
        },
        mood="evening",
        materials=["wood", "batik", "satin", "gold metal", "bamboo"],
        flowers=[_f("rose", "#C1121F"), _f("chrysanthemum", "#F2C14E"), _f("jasmine", "#FFFFFF", "low")],
        style_tags=["traditional", "betawi", "festive"],
        adat="betawi",
        review_status="needs_review",
        sort_order=160,
    ),
    # -----------------------------------------------------------------------------------------
    PresetDef(
        key="adat_bugis",
        name=_n("Bugis-Makassar Traditional (Adat Bugis)", "Adat Bugis-Makassar"),
        description=_n(
            "Bugis-Makassar (South Sulawesi) wedding decor: a walasuji bamboo-lattice gate, a tiered lamming "
            "pelaminan with timpa laja gables, bright silk in gold, red, green and purple, and bosara trays on "
            "the tables.",
            "Dekorasi pernikahan Bugis-Makassar (Sulawesi Selatan): gerbang walasuji dari anyaman bambu, pelaminan "
            "lamming bertingkat dengan timpa laja, kain sutra cerah berwarna emas, merah, hijau, dan ungu, serta "
            "bosara di meja.",
        ),
        palette=[
            _c("#6A1B9A", "primary", "Silk purple", "Ungu sutra"),
            _c("#C1121F", "secondary", "Silk red", "Merah sutra"),
            _c("#1E8449", "accent", "Silk green", "Hijau sutra"),
            _c("#D4AF37", "metallic", "Gold", "Emas"),
            _c("#FFF8E7", "neutral", "Cream", "Krem"),
        ],
        elements={
            "entrance": [
                _e("entrance_gate", ("Walasuji: a square bamboo lattice gate symbolising sulapa eppa (the four-sided "
                                     "world)",
                                     "Walasuji: gerbang anyaman bambu belah ketupat, simbol sulapa eppa (empat sisi)"),
                   style="walasuji", color_hex="#C8A27A"),
            ],
            "pelaminan": [
                _e("backdrop", ("Tiered lamming pelaminan with timpa laja gables, bright Bugis silk and gold ornaments",
                                "Pelaminan lamming bertingkat dengan timpa laja, kain sutra Bugis yang cerah, dan "
                                "ornamen emas"),
                   style="lamming", color_hex="#6A1B9A"),
                _e("flowers", type="orchid", color_hex="#6A1B9A", density="medium"),
                _e("chair", style="sofa", color_hex="#D4AF37"),
            ],
            "aisle": [
                _e("aisle_runner", ("Low walasuji fences along the aisle", "Pagar walasuji rendah di sepanjang jalur"),
                   color_hex="#C1121F", material="carpet"),
                _e("flowers", type="rose", color_hex="#C1121F", density="medium"),
            ],
            "ceiling": [
                _e("ceiling_drapery", style="swag", color_hex="#6A1B9A", fabric="satin"),
                _light("warm", uplights=True, uplight_hex="#D4AF37", chandeliers=True),
            ],
            "tables": [
                _e("table_linen", color_hex="#FFF8E7", overlay_hex="#1E8449", style="overlay"),
                _e("centerpiece", ("Bosara (lidded cake trays) as table decor", "Bosara (wadah kue bertutup) sebagai "
                                   "hiasan meja"), style="low", color_hex="#D4AF37"),
            ],
            "chair": [_e("chair", style="banquet", color_hex="#FFF8E7", cover=True, sash_hex="#6A1B9A")],
            "wall": [_e("wall_drape", ("Panels of bright Bugis silk (lipa' sabbe)",
                                       "Panel kain sutra Bugis (lipa' sabbe) yang cerah"),
                        style="pleated", color_hex="#D4AF37", fabric="satin")],
            "photo_booth": [_e("photo_booth", ("Walasuji frame with a mini lamming", "Bingkai walasuji dengan lamming "
                                               "mini"), style="traditional", color_hex="#C8A27A")],
        },
        mood="evening",
        materials=["silk", "bamboo", "gold metal", "velvet"],
        flowers=[_f("orchid", "#6A1B9A"), _f("rose", "#C1121F"), _f("jasmine", "#FFFFFF", "low")],
        style_tags=["traditional", "bugis", "festive"],
        adat="bugis",
        review_status="needs_review",
        sort_order=170,
    ),
    # -----------------------------------------------------------------------------------------
    PresetDef(
        key="sangjit_red_gold",
        name=_n("Sangjit Red & Gold", "Sangjit Merah & Emas"),
        description=_n(
            "Chinese-Indonesian sangjit (betrothal gift ceremony) in lucky red and gold: a round moon-gate backdrop "
            "with the double-happiness (囍) sign, peonies, red lanterns and rows of seserahan trays.",
            "Sangjit Tionghoa-Indonesia (seserahan pertunangan) dalam merah dan emas pembawa keberuntungan: backdrop "
            "moon gate bulat dengan aksara double-happiness (囍), peony, lampion merah, dan deretan nampan seserahan.",
        ),
        palette=[
            _c("#C8102E", "primary", "Lucky red", "Merah hoki"),
            _c("#D4AF37", "metallic", "Gold", "Emas"),
            _c("#8B0000", "secondary", "Dark red", "Merah tua"),
            _c("#F4A6B8", "accent", "Peony pink", "Merah muda peony"),
            _c("#FFF5E1", "neutral", "Warm ivory", "Gading hangat"),
        ],
        elements={
            "pelaminan": [
                _e("backdrop", ("Round moon-gate backdrop with a gold double-happiness (囍) sign and dragon-phoenix "
                                "motifs",
                                "Backdrop moon gate bulat dengan aksara double-happiness (囍) emas dan motif "
                                "naga-burung hong"),
                   style="moon_gate", color_hex="#C8102E"),
                _e("flowers", type="peony", color_hex="#F4A6B8", density="high"),
                _e("flowers", type="rose", color_hex="#C8102E", density="medium"),
                _e("chair", style="sofa", color_hex="#C8102E"),
            ],
            "tables": [
                _e("table_linen", color_hex="#C8102E", overlay_hex="#D4AF37", style="overlay"),
                _e("centerpiece", ("Rows of red-and-gold seserahan trays and boxes",
                                   "Deretan nampan dan kotak seserahan merah-emas"), style="low", color_hex="#D4AF37"),
            ],
            "entrance": [
                _e("entrance_gate", ("Red floral arch with hanging lanterns", "Gapura bunga merah dengan lampion "
                                     "bergantung"), style="floral_arch", color_hex="#C8102E"),
                _e("signage", ("Double-happiness welcome sign", "Papan selamat datang double-happiness"),
                   style="acrylic", color_hex="#D4AF37"),
            ],
            "ceiling": [
                _e("ceiling_drapery", style="swag", color_hex="#C8102E", fabric="satin"),
                _light("warm", uplights=True, uplight_hex="#C8102E",
                       notes=("Red paper lanterns", "Lampion kertas merah")),
            ],
            "chair": [_e("chair", style="banquet", color_hex="#FFF5E1", cover=True, sash_hex="#C8102E")],
            "photo_booth": [_e("photo_booth", ("Moon gate with lanterns and peonies", "Moon gate dengan lampion dan "
                                               "peony"), style="traditional", color_hex="#C8102E")],
        },
        mood="day",
        materials=["silk", "satin", "gold metal", "lacquered trays", "paper lanterns"],
        flowers=[_f("peony", "#F4A6B8", "high"), _f("rose", "#C8102E"), _f("orchid", "#FFFFFF", "low")],
        style_tags=["chinese", "traditional", "festive"],
        adat="tionghoa",
        review_status="needs_review",
        sort_order=180,
    ),
    # -----------------------------------------------------------------------------------------
    PresetDef(
        key=CORPORATE_KEY,
        name=_n("Corporate Brand", "Brand Korporat"),
        description=_n(
            "A clean, branded look for launches, conferences and gala dinners. Briefs use your organization's "
            "brand colors (Settings → brand colors); a neutral navy-and-silver palette is used until they are set.",
            "Tampilan bersih bernuansa brand untuk peluncuran produk, konferensi, dan gala dinner. Brief memakai "
            "warna brand organisasi Anda (Pengaturan → warna brand); palet netral biru dongker dan perak dipakai "
            "sampai warna brand diisi.",
        ),
        palette=[
            _c("#1F2A44", "primary", "Navy", "Biru dongker"),
            _c("#3A7BD5", "secondary", "Brand blue", "Biru brand"),
            _c("#FFFFFF", "neutral", "White", "Putih"),
            _c("#D9D9D9", "neutral", "Light gray", "Abu-abu muda"),
            _c("#C0C0C0", "metallic", "Silver", "Perak"),
        ],
        elements={
            "stage": [
                _e("backdrop", ("Stage backdrop or LED wall with the logo in brand colors",
                                "Backdrop panggung atau layar LED dengan logo dalam warna brand"),
                   style="panel", color_hex="#1F2A44"),
                _e("carpet", style="plain", color_hex="#1F2A44"),
                _light("cool", uplights=True, uplight_hex="#3A7BD5", intensity="dramatic"),
                _e("flowers", ("Low white orchid planters along the stage front",
                               "Pot anggrek putih rendah di depan panggung"),
                   type="orchid", color_hex="#FFFFFF", density="low"),
            ],
            "entrance": [
                _e("entrance_gate", ("Branded entrance frame", "Rangka gerbang dengan identitas brand"),
                   style="minimal", color_hex="#1F2A44"),
                _e("signage", ("Welcome and wayfinding signage in brand colors",
                               "Papan selamat datang dan penunjuk arah dalam warna brand"),
                   style="acrylic", color_hex="#1F2A44"),
            ],
            "tables": [
                _e("table_linen", color_hex="#FFFFFF", style="fitted"),
                _e("centerpiece", style="low", color_hex="#FFFFFF"),
            ],
            "chair": [_e("chair", style="banquet", color_hex="#1F2A44", cover=True)],
            "photo_booth": [_e("photo_booth", ("Step-and-repeat logo wall", "Dinding logo step-and-repeat"),
                               style="step_and_repeat", color_hex="#1F2A44")],
        },
        mood="evening",
        materials=["acrylic", "led", "stretch fabric", "metal truss", "glass"],
        flowers=[_f("orchid", "#FFFFFF", "low"), _f("calla_lily", "#FFFFFF", "low"),
                 _f("mixed_greenery", "#2E7D32", "low")],
        style_tags=["corporate", "modern", "clean"],
        adat=None,
        review_status="approved",
        sort_order=200,
    ),
]

PRESETS: dict[str, PresetDef] = {p.key: p for p in _PRESET_LIST}
PRESET_KEYS: tuple[str, ...] = tuple(PRESETS)
ADAT_PRESET_KEYS: tuple[str, ...] = tuple(p.key for p in _PRESET_LIST if p.adat)

__all__ = ["ADAT_PRESET_KEYS", "CORPORATE_KEY", "PRESETS", "PRESET_KEYS", "PresetDef"]
