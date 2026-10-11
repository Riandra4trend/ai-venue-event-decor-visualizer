"""Deterministic Indonesian + English design-brief parser (DV-FR-21 fallback; always available).

``parse_text(text)`` turns a free-text brief such as *"tema merah, banyak mawar, nuansa Jawa modern"* or
*"white and gold, lots of hydrangeas on the aisle, no candles"* into a :class:`ParsedText`: colors (with
light/dark/pastel modifiers and role hints), flowers (type, color, density), styles, adat, preset hints,
mood, lighting, zones, elements with params, materials and cultural cues – each with negation
(*tanpa / no / without / jangan / bukan …*) and zone assignment.

Pipeline: fold + tokenize (hyphenated reduplication ``bunga-bunga`` → ``bunga``, ``-nya`` suffixes) →
clauses (punctuation and *tapi / but / namun …*) → longest-phrase lexicon matching → negation scopes →
color modifiers → adjacency (``mawar merah`` Indonesian order, ``red roses`` English order; ties follow the
detected language) → element merging (``kursi tiffany``) → zone scopes (``mawar di pelaminan`` applies
backwards, ``pelaminan pakai mawar`` forwards) → context-dependent elements (``karpet``, ``arch``, drapery,
``neon``, balloons resolve by zone).

The merge onto a base theme lives in :mod:`app.services.themes.builder`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from app.services.themes.vocab import COLORS, fold

# ---------------------------------------------------------------------------------------------
# lexicon
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Lex:
    kind: str
    value: Any = None
    weak: bool = False


_LEX: dict[tuple[str, ...], list[Lex]] = {}


def _add(phrases: str | Iterable[str], *lexes: Lex) -> None:
    for phrase in [phrases] if isinstance(phrases, str) else phrases:
        key = tuple(phrase.split())
        _LEX.setdefault(key, []).extend(lexes)


def _words(text: str) -> list[str]:
    return [w.strip() for w in text.split(",") if w.strip()]


# colors --------------------------------------------------------------------------------------
_COLOR_PHRASES: dict[str, str] = {
    "red": "merah, red, merah menyala, scarlet",
    "dark_red": "merah tua, dark red, deep red, merah gelap",
    "maroon": "maroon, marun, merah marun",
    "burgundy": "burgundy, burgundi, wine, merah anggur, merah wine",
    "pink": "pink, merah muda, merah jambu, jambu, rose pink, pinky",
    "dusty_pink": "dusty pink, dusty rose, old rose, oldrose, pink dusty, mauve",
    "blush": "blush, blush pink, baby pink, soft pink, pink pastel, pastel pink, pink muda, pink lembut, "
             "merah muda pucat",
    "fuchsia": "fuchsia, fuschia, fucshia, magenta, hot pink, pink fanta, pink terang, pink tua",
    "salmon": "salem, salmon",
    "coral": "coral, koral",
    "peach": "peach, persik",
    "orange": "oranye, orange, jingga",
    "terracotta": "terracotta, terakota, terra cotta, merah bata, bata, rust",
    "yellow": "kuning, yellow",
    "mustard": "mustard, kuning mustard, kunyit",
    "gold": "emas, gold, golden, keemasan, kuning emas, logam emas, gold metal",
    "rose_gold": "rose gold, rosegold",
    "silver": "perak, silver, keperakan",
    "bronze": "perunggu, bronze",
    "copper": "tembaga, copper",
    "champagne": "champagne, sampanye, champange, champaign",
    "white": "putih, white, putih bersih, pure white",
    "off_white": "off white, offwhite, broken white, putih tulang",
    "ivory": "gading, ivory, putih gading",
    "cream": "krem, cream, creme, kream",
    "beige": "beige, beis",
    "nude": "nude",
    "brown": "coklat, cokelat, brown, kecoklatan",
    "tan": "coklat muda, cokelat muda, light brown, tan",
    "dark_brown": "coklat tua, cokelat tua, dark brown, coklat gelap",
    "mocha": "mocca, mocha, moka, moca, mokka",
    "black": "hitam, black",
    "gray": "abu, abu-abu, abuabu, gray, grey",
    "charcoal": "charcoal, abu tua, abu-abu tua, dark gray, dark grey, abu gelap",
    "green": "hijau, green",
    "dark_green": "hijau tua, dark green, forest green, hijau botol, bottle green, hijau gelap",
    "light_green": "hijau muda, light green, lime",
    "sage": "sage, sage green, hijau sage",
    "olive": "olive, zaitun, hijau zaitun, army, hijau army",
    "emerald": "emerald, zamrud, hijau zamrud",
    "mint": "mint, hijau mint",
    "teal": "teal",
    "turquoise": "tosca, toska, turquoise, turkis",
    "blue": "biru, blue",
    "light_blue": "biru muda, light blue, baby blue",
    "sky_blue": "biru langit, sky blue",
    "royal_blue": "biru royal, royal blue, biru benhur, benhur",
    "navy": "navy, navy blue, biru navy, biru dongker, dongker, donker",
    "purple": "ungu, purple, violet",
    "lilac": "lilac, lila, ungu muda",
    "lavender": "lavender, lavendel",
}
for _key, _phrases in _COLOR_PHRASES.items():
    assert _key in COLORS, _key
    _add(_words(_phrases), Lex("color", _key))

_add(_words("muda, light, pale, soft, lembut, terang, bright"), Lex("mod", "light"))
_add(_words("tua, gelap, dark, deep"), Lex("mod", "dark"))
_add("pastel", Lex("mod", "pastel"), Lex("style", "pastel"))
_add(_words("aksen, accent, accents, sentuhan, touch, touches, detail, detailing, list"), Lex("role", "accent"))
_add(_words("dominan, dominant, utama, main, mainly, dominasi"), Lex("role", "primary"))

# flowers ------------------------------------------------------------------------------------
_FLOWER_PHRASES: dict[str, str] = {
    "rose": "mawar, rose, roses, garden rose, garden roses, mawar taman",
    "peony": "peony, peonies, peoni, peonia, paeonia",
    "hydrangea": "hydrangea, hydrangeas, hortensia",
    "orchid": "anggrek, orchid, orchids, anggrek bulan, phalaenopsis, dendrobium",
    "jasmine": "melati, jasmine, jasmines, roncean melati, melati roncean, ronce melati, roncean, ronce",
    "baby_breath": "baby breath, babys breath, babies breath, baby breaths, gypsophila, gypso",
    "carnation": "anyelir, carnation, carnations",
    "lily": "lily, lilies, lili, casablanca, lily casablanca",
    "tulip": "tulip, tulips",
    "chrysanthemum": "krisan, seruni, chrysanthemum, chrysanthemums, mum, mums",
    "frangipani": "kamboja, jepun, frangipani, frangipanis, plumeria",
    "sunflower": "bunga matahari, sunflower, sunflowers",
    "eucalyptus": "eucalyptus, eukaliptus, eucalyptus leaves, daun eucalyptus",
    "pampas": "pampas, rumput pampas, pampas grass",
    "gerbera": "gerbera, gerberas",
    "calla_lily": "calla, calla lily, calla lilies, callas, calla lilly",
    "lisianthus": "lisianthus, eustoma",
    "ranunculus": "ranunculus, ranunkulus",
    "dried": "bunga kering, dried flowers, dried flower, dried, dry flowers",
    "mixed_greenery": "daun, dedaunan, daun-daunan, greenery, greeneries, foliage, leaves, hijau-hijauan, "
                      "tanaman, ivy, monstera, palem, daun palem, tanaman hijau",
}
for _key, _phrases in _FLOWER_PHRASES.items():
    _add(_words(_phrases), Lex("flower", _key))
_add("greenery", Lex("style", "greenery"))
_add(_words("bunga, flowers, flower, floral, florals, kembang, rangkaian bunga, florist, bloom, blooms"),
     Lex("flower_any"))

# density ------------------------------------------------------------------------------------
_add(_words("banyak, lebat, rimbun, penuh, melimpah, berlimpah, ramai, full, lots, lot, plenty, abundant, "
            "abundance, lush, dense, heavy, maximal, maksimal, overflowing, padat, full bloom, extravagant"),
     Lex("density", "high"))
_add(_words("sedikit, simple, simpel, sederhana, tipis, sparse, few, subtle, secukupnya saja, airy"),
     Lex("density", "low"))
_add("minimal", Lex("density", "low"), Lex("style", "minimalist"))
_add(_words("light, soft"), Lex("density", "low", weak=True))
_add(_words("sedang, secukupnya, moderate, medium, balanced, cukup"), Lex("density", "medium"))

# styles, adat & presets ---------------------------------------------------------------------
_STYLE_PHRASES: dict[str, str] = {
    "modern": "modern, kontemporer, contemporary",
    "minimalist": "minimalis, minimalist, minimalism",
    "rustic": "rustic, rustik",
    "boho": "boho, bohemian, boho chic",
    "classic": "klasik, classic, classical",
    "elegant": "elegan, elegant, anggun",
    "luxury": "mewah, luxury, luxurious, megah, grand",
    "glam": "glam, glamor, glamour, glamorous",
    "garden": "garden, taman, kebun, outdoor, garden party, pesta kebun, pesta taman",
    "traditional": "tradisional, traditional, adat",
    "romantic": "romantis, romantic, romance, red romance",
    "vintage": "vintage, retro, antik, antique",
    "tropical": "tropis, tropical",
    "industrial": "industrial",
    "bold": "bold, berani, vibrant, cerah, ngejreng",
    "monochrome": "monokrom, monochrome, monochromatic",
    "natural": "natural, alami, organic, earthy, earth tone, earth tones, earthtone",
    "festive": "meriah, festive",
    "corporate": "corporate, korporat, perusahaan, kantor, company, brand, branding, launching, product launch, "
                 "peluncuran produk, gathering, seminar, konferensi, conference",
    "clean": "clean, bersih",
    "islamic": "islami, islamic, syari, syariah, muslim",
}
for _key, _phrases in _STYLE_PHRASES.items():
    _add(_words(_phrases), Lex("style", _key))

_ADAT_PHRASES: dict[str, str] = {
    "jawa": "jawa, javanese, jogja, jogjakarta, yogya, yogyakarta, solo, surakarta, kejawen, keraton, kraton, "
            "paes ageng, solo basahan, jawa tengah, jawa timur",
    "sunda": "sunda, sundanese, pasundan, jawa barat, priangan",
    "minang": "minang, minangkabau, padang, sumatera barat, sumatra barat, sumbar",
    "batak": "batak, toba, batak toba, karo, mandailing, simalungun",
    "bali": "bali, balinese, pawiwahan",
    "betawi": "betawi",
    "bugis": "bugis, makassar, bugis makassar, mandar",
    "tionghoa": "tionghoa, chinese, cina, china, oriental, peranakan, sangjit, tea pai, teapai, tea ceremony",
}
for _key, _phrases in _ADAT_PHRASES.items():
    _add(_words(_phrases), Lex("adat", _key))

#: (phrases, preset key, priority) – 3 = explicit theme name, 2 = style word.
_PRESET_PHRASES: tuple[tuple[str, str, int], ...] = (
    ("red romance", "red_romance", 3),
    ("romantis, romantic, romance", "red_romance", 2),
    ("white gold, white and gold, putih emas, putih dan emas, putih gold, white gold classic, gold and white, "
     "emas putih, emas dan putih", "white_gold_classic", 3),
    ("klasik, classic, elegan, elegant, mewah, luxury, luxurious, glam, glamor, glamour", "white_gold_classic", 2),
    ("rustic, rustik, rustic greenery", "rustic_greenery", 3),
    ("boho, bohemian, boho chic", "boho", 3),
    ("garden party, pesta kebun, pesta taman", "garden_party", 3),
    ("garden, taman, kebun, outdoor", "garden_party", 2),
    ("minimalis, minimalist, modern minimalis, modern minimalist, minimalism", "modern_minimalist", 3),
    ("modern, kontemporer, contemporary, clean", "modern_minimalist", 2),
    ("sangjit", "sangjit_red_gold", 3),
    ("corporate, korporat, perusahaan, kantor, company, brand, branding, launching, product launch, "
     "peluncuran produk, gathering, seminar, konferensi, conference", "corporate_brand", 3),
)
for _phrases, _preset, _prio in _PRESET_PHRASES:
    _add(_words(_phrases), Lex("preset", (_preset, _prio)))
# "putih emas" style phrases still carry their colors
for _phrase, _colors in (("white gold", ("white", "gold")), ("white and gold", ("white", "gold")),
                         ("putih emas", ("white", "gold")), ("putih dan emas", ("white", "gold")),
                         ("putih gold", ("white", "gold")), ("gold and white", ("gold", "white")),
                         ("emas putih", ("gold", "white")), ("emas dan putih", ("gold", "white")),
                         ("white gold classic", ("white", "gold")), ("red romance", ("red",))):
    _add(_phrase, *(Lex("color", c) for c in _colors))

# mood ---------------------------------------------------------------------------------------
_add(_words("malam, evening, night, nighttime, malam hari, makan malam, at night, night time"),
     Lex("mood", ("evening", 2)))
_add(_words("resepsi, reception, gala, dinner, sore, senja, sunset, after party, sore hari"),
     Lex("mood", ("evening", 1)))
_add(_words("pagi, siang, morning, day, daytime, siang hari, pagi hari, afternoon, noon, day time, daylight"),
     Lex("mood", ("day", 2)))
_add(_words("akad, akad nikah, ijab, ijab kabul, ijab qabul, pemberkatan, holy matrimony, matrimony, ceremony, "
            "brunch, lamaran, tunangan, engagement"),
     Lex("mood", ("day", 1)))

# lighting -----------------------------------------------------------------------------------
_add(_words("lampu gantung, chandelier, chandeliers, lampu kristal, lampu robyong, robyong, chandelier kristal"),
     Lex("light", ("chandeliers", True)))
_add(_words("fairy light, fairy lights, fairylight, fairylights, lampu tumblr, lampu tumbler, kelap-kelip, "
            "lampu kelap-kelip, kelap kelip, lampu hias, string light, string lights, twinkle light, "
            "twinkle lights, lampu twinkle, lampu natal"),
     Lex("light", ("fairy_lights", True)))
_add(_words("uplight, uplights, uplighting, up light, up lights, lampu sorot, par light, par lights, lampu par, "
            "lampu warna"),
     Lex("light", ("uplights", True)))
_add(_words("lilin, candle, candles, candlelight, candle light, candlelights, lampu lilin"),
     Lex("light", ("candles", True)))
_add(_words("lampion, lantern, lanterns, lentera"),
     Lex("light", ("lanterns", True)), Lex("material", "paper lanterns"), Lex("cue", "lanterns"))
_add(_words("hangat, warm, warm white, putih hangat, lampu kuning, kuning hangat, warm light, warm lighting, "
            "cahaya hangat"),
     Lex("light", ("temperature", "warm")))
_add(_words("dingin, cool, cool white, putih dingin, lampu putih, cool light, cool lighting"),
     Lex("light", ("temperature", "cool")))
_add(_words("netral, neutral light, natural light, cahaya alami, cahaya natural"),
     Lex("light", ("temperature", "neutral")))
_add(_words("redup, temaram, dim, soft light, soft lighting, cahaya lembut, lampu lembut, syahdu, cozy, intimate"),
     Lex("light", ("intensity", "soft")))
_add(_words("dramatis, dramatic, moody, dark and moody"), Lex("light", ("intensity", "dramatic")))
_add(_words("lampu terang, bright light, bright lighting, terang benderang"), Lex("light", ("intensity", "medium")))
_add(_words("lampu, lighting, lights, light up, pencahayaan, cahaya"), Lex("light", ("any", True)))

# zones --------------------------------------------------------------------------------------
_ZONE_PHRASES: dict[str, str] = {
    "pelaminan": "pelaminan, bridal stage, dekor pelaminan, area pelaminan",
    "stage": "panggung, stage, podium",
    "aisle": "aisle, lorong, jalur, walkway, jalur pengantin, jalan pengantin, wedding aisle, catwalk, "
             "jalan masuk pengantin",
    "entrance": "pintu masuk, entrance, lobby, lobi, welcome area, area masuk, meja penerima tamu, penerima tamu, "
                "registration, registrasi, meja registrasi, pintu, foyer",
    "ceiling": "plafon, langit-langit, ceiling, atap, plafond",
    "tables": "meja, meja tamu, tables, table, guest table, guest tables, meja bundar, round table, round tables, "
              "meja makan, dining table, dining tables, meja-meja",
    "wall": "dinding, tembok, wall, walls",
    "pillar": "pilar, tiang, pillar, pillars, column, columns, kolom",
    "photo_booth": "photo booth, photobooth, foto booth, spot foto, photo spot, area foto, photo corner, sudut foto, "
                   "photo wall",
    "floor": "lantai, floor",
    "window": "jendela, window, windows",
}
for _key, _phrases in _ZONE_PHRASES.items():
    _add(_words(_phrases), Lex("zone", _key))


def _el(element: str, **params: Any) -> Lex:
    return Lex("element", (element, params))


# elements -----------------------------------------------------------------------------------
_add(_words("tirai, drape, drapes, draperi, drapery, draperies, gorden, gordyn, curtain, curtains, kain, vitrase"),
     _el("_drapery"))
_add(_words("draperi plafon, ceiling drape, ceiling drapes, ceiling drapery, kain plafon, drapery plafon, "
            "tirai plafon"), _el("ceiling_drapery"))
_add("swag", _el("ceiling_drapery", style="swag"))
_add(_words("kanopi, canopy"), _el("ceiling_drapery", style="canopy"))
_add(_words("draperi lurus, straight drape, straight drapes"), _el("ceiling_drapery", style="straight"))
_add(_words("draperi dinding, wall drape, wall drapes, tirai dinding, kain dinding, wall draping"), _el("wall_drape"))
_add(_words("karpet, carpet, carpets, permadani, rug, rugs"), _el("_carpet"))
_add(_words("aisle runner, runner, karpet aisle, karpet jalur, red carpet"), _el("aisle_runner"))
_add("red carpet", Lex("color", "red"))
_add(_words("kelopak, kelopak bunga, petals, petal, taburan bunga, tabur bunga, rose petals, flower petals, "
            "kelopak mawar"), _el("aisle_runner", material="petals"))
_add(_words("cermin, mirror, mirror aisle"), _el("aisle_runner", material="mirror"))
_add(_words("taplak, taplak meja, tablecloth, tablecloths, table cloth, table cloths, table linen, table linens, "
            "linen, linens"), _el("table_linen"))
_add(_words("table runner, runner meja, table runners"), _el("table_linen", style="runner"))
_add("overlay", _el("table_linen", style="overlay"))
_add(_words("payet, sequin, sequins"), _el("table_linen", style="sequin"), Lex("material", "sequins"))
_add(_words("centerpiece, centerpieces, centrepiece, centrepieces, center piece, center pieces, hiasan meja, "
            "rangkaian meja, bunga meja"), _el("centerpiece"))
_add(_words("tinggi, tall, tinggi menjulang"), Lex("size", "tall"))
_add(_words("rendah, low, pendek"), Lex("size", "low"))
_add(_words("kursi, chair, chairs, kursi tamu"), _el("chair"))
_add(_words("tiffany, chiavari, kursi tiffany, tiffany chair, tiffany chairs, chiavari chairs"),
     _el("chair", style="tiffany"))
_add(_words("crossback, cross back, crossback chair, crossback chairs"), _el("chair", style="crossback"))
_add(_words("ghost chair, ghost chairs, kursi ghost, kursi akrilik, kursi transparan, ghost"),
     _el("chair", style="ghost"))
_add(_words("banquet, banquet chair, banquet chairs, kursi banquet, futura, kursi futura"),
     _el("chair", style="banquet"))
_add(_words("kursi rotan, rattan chair, rattan chairs"), _el("chair", style="rattan"), Lex("material", "rattan"))
_add(_words("sofa, sofa pengantin, kursi pengantin, throne, singgasana, kursi pelaminan"),
     _el("chair", style="sofa", _zone="pelaminan"))
_add(_words("sarung kursi, chair cover, chair covers, cover kursi"), _el("chair", cover=True))
_add(_words("pita kursi, sash, sashes, selempang, pita, chair sash, chair sashes"), _el("chair", _sash=True))
_add(_words("gerbang, gate, gates, gapura"), _el("entrance_gate"))
_add(_words("arch, arches, lengkung, lengkungan"), _el("_arch"))
_add(_words("gapura bunga, floral arch, flower arch, arch bunga, gerbang bunga, floral gate"),
     _el("entrance_gate", style="floral_arch"))
_add(_words("janur, janur kuning, janur melengkung"), _el("entrance_gate", style="janur"),
     Lex("material", "janur (young coconut leaf)"))
_add(_words("gerbang kayu, wooden gate, rustic gate, gapura kayu, wooden arch"), _el("entrance_gate", style="rustic_wood"),
     Lex("material", "wood"))
_add(_words("balon, balloon, balloons, balloon arch, balon gate"), _el("_balloon"))
_add(_words("gerbang bambu, bamboo gate, gapura bambu"), _el("entrance_gate", style="bamboo"), Lex("material", "bamboo"))
_add("candi bentar", _el("entrance_gate", style="candi_bentar"), Lex("material", "paras stone"))
_add("walasuji", _el("entrance_gate", style="walasuji"), Lex("material", "bamboo"))
_add("gigi balang", _el("entrance_gate", style="gigi_balang"))
_add(_words("gonjong, rumah gadang"), _el("entrance_gate", style="gonjong"))
_add("rumah bolon", _el("entrance_gate", style="rumah_bolon"))
_add(_words("backdrop, backdrops, latar, latar belakang, background"), _el("backdrop"))
_add(_words("floral wall, flower wall, dinding bunga, backdrop bunga, wall of flowers, flowerwall"),
     _el("backdrop", style="floral_wall"))
_add(_words("greenery wall, dinding daun, dinding dedaunan, green wall"), _el("backdrop", style="greenery_wall"))
_add(_words("panel, panels, backdrop panel"), _el("backdrop", style="panel"))
_add(_words("gebyok, gebyok ukir, gebyok kayu"), _el("backdrop", style="carved_gebyok"),
     Lex("material", "carved teak (gebyok)"))
_add(_words("neon, neon sign, lampu neon"), _el("_neon"), Lex("material", "neon"))
_add("siger", _el("backdrop", style="siger_panel"))
_add("lamming", _el("backdrop", style="lamming"))
_add(_words("moon gate, gerbang bulan, pintu bulan"), _el("backdrop", style="moon_gate"))
_add(_words("signage, sign, signs, papan nama, welcome sign, papan selamat datang, welcome board, papan, "
            "welcome signage"), _el("signage"))
_add(_words("balutan pilar, pillar wrap, pillar wraps, pilar dibalut, lilitan pilar"), _el("pillar_wrap"))
_add(_words("ayunan, swing"), _el("photo_booth", style="swing"))

# materials ----------------------------------------------------------------------------------
_MATERIAL_PHRASES: dict[str, str] = {
    "velvet": "beludru, velvet, bludru",
    "satin": "satin",
    "chiffon": "sifon, chiffon, chifon",
    "voile": "voile, voal",
    "silk": "sutra, silk, sutera",
    "lace": "renda, lace",
    "burlap": "goni, burlap, karung goni",
    "jute": "jute, rami, tali rami",
    "wood": "kayu, wood, wooden",
    "teak": "kayu jati, teak, jati",
    "rattan": "rotan, rattan",
    "bamboo": "bambu, bamboo",
    "macrame": "makrame, macrame",
    "wicker": "anyaman, wicker",
    "woven pandan": "pandan, anyaman pandan",
    "acrylic": "akrilik, acrylic",
    "glass": "kaca, glass",
    "crystal": "kristal, crystal, crystals",
    "brass": "kuningan, brass",
    "marble": "marmer, marble",
    "pearls": "mutiara, pearl, pearls",
    "batik": "batik, batik parang, parang, kawung, batik kawung, sogan, batik sogan",
    "songket": "songket",
    "ulos": "ulos, ulos ragi hotang, ragi hotang",
    "kain poleng": "kain poleng, poleng",
    "prada gold fabric": "prada, kain prada",
    "tenun": "tenun, kain tenun",
    "gold-thread embroidery": "sulaman emas, benang emas, sulaman benang emas",
    "led": "led, led screen, videotron",
    "metal truss": "truss, rigging",
    "lacquered trays": "nampan, trays, baki",
}
for _key, _phrases in _MATERIAL_PHRASES.items():
    _add(_words(_phrases), Lex("material", _key))
_FABRICS = {"satin": "satin", "chiffon": "chiffon", "voile": "voile", "velvet": "velvet"}

# cultural cues -------------------------------------------------------------------------------
_add(_words("kembar mayang, kembar mayang janur"), Lex("cue", "kembar_mayang"))
_add("tuwuhan", Lex("cue", "tuwuhan"))
_add("penjor", Lex("cue", "penjor"), Lex("material", "janur (young coconut leaf)"))  # flank the gate, not the gate
_add("carano", Lex("cue", "carano"), Lex("material", "brass"))
_add(_words("seserahan, hantaran"), Lex("cue", "seserahan"))
_add(_words("ondel, ondel ondel"), Lex("cue", "ondel_ondel"))
_add("kembang kelapa", Lex("cue", "kembang_kelapa"))
_add(_words("tedung, payung tedung, payung bali"), Lex("cue", "tedung"))
_add(_words("double happiness, shuang xi, shuangxi, huruf xi"), Lex("cue", "double_happiness"))
_add(_words("kain poleng, poleng"), Lex("cue", "poleng"))

# syntax -------------------------------------------------------------------------------------
_add(_words("tanpa, no, without, jangan, tidak, tak, bukan, non, hindari, avoid, kecuali, except, not, nggak, gak, "
            "ga, enggak, ngga, ndak, minus, dont, no more, nothing"), Lex("neg"))
_add(_words("terlalu, too"), Lex("too"))

_PREPS = frozenset(
    "di pada untuk ke at on in for along sepanjang around sekitar near dekat atas over above across throughout "
    "sekeliling dalam inside depan samping belakang beside behind both kiri kanan by".split()
)
_CONJ = frozenset("dan atau and or & / + plus serta maupun ataupun nor juga also".split())
_CONTRAST = frozenset("tapi tetapi namun but however sedangkan whereas melainkan instead".split())
_NEG_STOP = frozenset("dengan with plus tapi tetapi namun but however sedangkan whereas pakai pake using".split())
_NEG_SKIP = frozenset(
    "pakai pake use using menggunakan memakai ada any adanya pernah perlu need needs usah mau want ingin the a an "
    "some kasih beri tambah tambahan add adding".split()
)
FILLERS = frozenset(
    """
    warna berwarna color colour colors colours colored coloured yang of the a an nya sangat very super extra
    lebih more agak slightly bit tema theme nuansa konsep concept gaya style ala look vibe vibes kesan feel
    dekorasi dekor decor decoration decorations hiasan pernikahan wedding nikah acara event untuk buat pakai pake
    use using with dengan semua all serba whole seluruh full-color is are be ada
    """.split()
)
_BOUNDARY = frozenset(".,;:!?()[]\n")

_MAX_PHRASE = max(len(k) for k in _LEX)
_FIRST: dict[str, list[tuple[str, ...]]] = {}
for _phrase in sorted(_LEX, key=len, reverse=True):
    _FIRST.setdefault(_phrase[0], []).append(_phrase)
_SINGLE_HYPHEN = frozenset(k[0] for k in _LEX if len(k) == 1 and "-" in k[0])
_STEMS = frozenset(k[0] for k in _LEX) | FILLERS

# ---------------------------------------------------------------------------------------------
# language detection
# ---------------------------------------------------------------------------------------------
_ID_WORDS = frozenset(
    """
    dan yang dengan untuk banyak sedikit tema nuansa warna bunga mawar melati putih merah emas hijau biru kuning
    ungu hitam perak tanpa di ke pakai juga sangat saja ini itu ada tidak jangan dari pada kursi meja taplak
    plafon pelaminan lampu gantung lilin malam pagi siang resepsi akad karpet gerbang pintu masuk dinding tiang
    pilar kain tirai draperi mewah klasik elegan minimalis tradisional adat jawa sunda gaya lebih agak tapi namun
    atau buat bikin sama mau ingin kami saya acara pernikahan tamu muda tua lembut terang gelap cokelat coklat
    krem gading rangkaian hiasan dekorasi konsep serba semua
    """.split()
)
_EN_WORDS = frozenset(
    """
    and the with for lots of a an no without theme white red gold green blue yellow purple black silver flowers
    flower roses rose aisle tables table chairs chair ceiling lights light candles candle evening morning day
    night reception ceremony wedding warm cool soft lush minimal classic elegant luxury modern rustic garden
    please want would like some many more less but or on in at all over around along entrance gate wall walls
    pillars carpet runner linens linen centerpieces centerpiece style look feel colors color pink dusty
    """.split()
)


def detect_locale(text: str, default: str | None = None) -> str:
    """``"id"`` or ``"en"`` by vocabulary counts (ties → *default*, else ``"id"``)."""
    words = re.findall(r"[a-z]+", fold(text))
    id_score = sum(1 for w in words if w in _ID_WORDS)
    en_score = sum(1 for w in words if w in _EN_WORDS)
    if id_score > en_score:
        return "id"
    if en_score > id_score:
        return "en"
    return default if default in ("id", "en") else "id"


# ---------------------------------------------------------------------------------------------
# tokenizing & matching
# ---------------------------------------------------------------------------------------------
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:['-][a-z0-9]+)*|[.,;:!?()\[\]/&+\n]")


def tokenize(text: str) -> list[str]:
    """Folded tokens (see module docstring)."""
    out: list[str] = []
    for raw in _TOKEN_RE.findall(fold(text).replace("\r", "\n")):
        tok = raw.replace("'", "")
        if not tok:
            continue
        if tok in _SINGLE_HYPHEN:
            out.append(tok)
            continue
        if "-" in tok:
            parts = [p for p in tok.split("-") if p]
            if len(parts) == 2 and parts[0] == parts[1]:
                out.append(parts[0])  # reduplication: bunga-bunga → bunga
            elif len(parts) == 2 and parts[1] == "nya":
                out.append(parts[0])
            else:
                out.extend(parts)
            continue
        if len(tok) > 5 and tok.endswith("nya") and tok[:-3] in _STEMS:
            out.append(tok[:-3])  # bunganya → bunga
            continue
        out.append(tok)
    return out


@dataclass
class Mention:
    """A lexicon hit (``start``/``end`` are token indexes, ``end`` exclusive)."""

    kind: str
    value: Any
    start: int
    end: int
    clause: int
    weak: bool = False
    negated: bool = False
    hex: str | None = None  # colors (after modifiers)
    attached: Mention | None = None  # colors → noun
    colors: list[Mention] = field(default_factory=list)  # nouns ← colors
    density: str | None = None  # flowers ← density
    role_hint: str | None = None  # colors ← aksen/dominan
    zones: list[str] = field(default_factory=list)  # items ← explicit zones
    merged: bool = False  # element merged into a neighbour

    @property
    def element(self) -> str:
        return str(self.value[0]) if self.kind == "element" else ""

    @property
    def is_noun(self) -> bool:
        if self.kind in ("flower", "flower_any", "element", "zone"):
            return True
        return self.kind == "light" and self.value[0] in ("uplights", "any")


def _match(tokens: list[str]) -> tuple[list[Mention], list[int]]:
    clause_ids: list[int] = []
    clause = 0
    for tok in tokens:
        if tok in _BOUNDARY or tok in _CONTRAST:
            clause += 1
        clause_ids.append(clause)
    mentions: list[Mention] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in _BOUNDARY:
            i += 1
            continue
        hit: tuple[str, ...] | None = None
        for phrase in _FIRST.get(tok, ()):
            n = len(phrase)
            if tuple(tokens[i : i + n]) == phrase and len(set(clause_ids[i : i + n])) == 1:
                hit = phrase
                break
        if hit is None:
            i += 1
            continue
        for lex in _LEX[hit]:
            mentions.append(Mention(lex.kind, lex.value, i, i + len(hit), clause_ids[i], weak=lex.weak))
        i += len(hit)
    return mentions, clause_ids


# ---------------------------------------------------------------------------------------------
# result
# ---------------------------------------------------------------------------------------------
@dataclass
class ColorUse:
    key: str
    hex: str
    role_hint: str | None
    attached_to: str | None  # kind of the noun it describes ("flower", "element", "zone") or None (global)
    position: int


@dataclass
class FlowerUse:
    type: str
    hex: str | None
    density: str | None
    zones: list[str]
    position: int


@dataclass
class ElementUse:
    element: str
    zone: str | None
    zone_explicit: bool
    params: dict[str, Any]
    position: int


@dataclass
class ParsedText:
    text: str
    locale: str
    tokens: list[str]
    mentions: list[Mention]
    colors: list[ColorUse] = field(default_factory=list)
    negated_colors: list[str] = field(default_factory=list)  # hexes
    flowers: list[FlowerUse] = field(default_factory=list)
    negated_flowers: list[str] = field(default_factory=list)
    no_flowers: bool = False
    flower_color: str | None = None  # "bunga putih": color for flowers without their own color
    density: str | None = None  # global flower density
    styles: list[str] = field(default_factory=list)
    negated_styles: list[str] = field(default_factory=list)
    adat: list[str] = field(default_factory=list)
    negated_adat: list[str] = field(default_factory=list)
    presets: list[tuple[str, int, int]] = field(default_factory=list)  # (key, priority, position)
    negated_presets: list[str] = field(default_factory=list)
    mood: str | None = None
    lighting: dict[str, Any] = field(default_factory=dict)
    lighting_zones: dict[str, dict[str, Any]] = field(default_factory=dict)
    zones: list[str] = field(default_factory=list)
    negated_zones: list[str] = field(default_factory=list)
    elements: list[ElementUse] = field(default_factory=list)
    negated_elements: list[tuple[str, str | None]] = field(default_factory=list)
    materials: list[str] = field(default_factory=list)
    negated_materials: list[str] = field(default_factory=list)
    cues: list[tuple[str, str | None]] = field(default_factory=list)
    guest_count: int | None = None

    @property
    def has_colors(self) -> bool:
        return bool(self.colors)

    def summary(self) -> dict[str, Any]:
        """Compact summary (debugging / tests)."""
        return {
            "locale": self.locale,
            "colors": [(c.key, c.role_hint, c.attached_to) for c in self.colors],
            "negated_colors": self.negated_colors,
            "flowers": [(f.type, f.hex, f.density, f.zones) for f in self.flowers],
            "negated_flowers": self.negated_flowers,
            "no_flowers": self.no_flowers,
            "flower_color": self.flower_color,
            "density": self.density,
            "styles": self.styles,
            "negated_styles": self.negated_styles,
            "adat": self.adat,
            "presets": self.presets,
            "mood": self.mood,
            "lighting": self.lighting,
            "lighting_zones": self.lighting_zones,
            "zones": self.zones,
            "negated_zones": self.negated_zones,
            "elements": [(e.element, e.zone, e.params) for e in self.elements],
            "negated_elements": self.negated_elements,
            "materials": self.materials,
            "negated_materials": self.negated_materials,
            "cues": self.cues,
            "guest_count": self.guest_count,
        }


# ---------------------------------------------------------------------------------------------
# analysis passes
# ---------------------------------------------------------------------------------------------
_NEGATABLE = {"color", "flower", "flower_any", "style", "adat", "preset", "light", "zone", "element", "material",
              "cue"}
_ITEM_KINDS = ("flower", "flower_any", "element", "light", "cue")


def _preceded_by_prep(tokens: list[str], index: int) -> bool:
    """A locative preposition right before *index* (fillers such as "the" may sit in between)."""
    k = index - 1
    skipped = 0
    while k >= 0 and tokens[k] in FILLERS and tokens[k] not in _PREPS and skipped < 2:
        k -= 1
        skipped += 1
    return k >= 0 and tokens[k] in _PREPS


def _apply_negation(tokens: list[str], clause_ids: list[int], mentions: list[Mention]) -> None:
    starts: dict[int, list[Mention]] = {}
    for m in mentions:
        starts.setdefault(m.start, []).append(m)
    for neg in [m for m in mentions if m.kind == "neg"]:
        j, clause = neg.end, neg.clause
        seen = False
        unknown = 0
        too = False
        while j < len(tokens) and clause_ids[j] == clause:
            tok = tokens[j]
            starting = [m for m in starts.get(j, []) if m.kind != "neg"]
            if starting:
                kinds = {m.kind for m in starting}
                end = max(m.end for m in starting)
                if "too" in kinds:
                    too = True
                    j = end
                    continue
                density = [m for m in starting if m.kind == "density" and not m.weak]
                if density and not seen:
                    for m in density:  # "tidak terlalu banyak" → medium, "tidak banyak" → low
                        m.value = ("medium" if m.value == "high" else m.value) if too else (
                            "low" if m.value == "high" else "medium")
                    break
                if too:
                    break
                locative = _preceded_by_prep(tokens, j)
                for m in starting:
                    if m.kind == "zone" and locative:
                        continue  # "no candles on the tables": the zone is a location, not negated
                    if m.kind in _NEGATABLE and not m.weak:
                        m.negated = True
                        seen = True
                unknown = 0
                j = end
                continue
            if tok in _NEG_STOP and (seen or tok not in _NEG_SKIP):
                break
            if tok in _CONJ or tok in FILLERS or tok in _PREPS or tok in _NEG_SKIP:
                j += 1
                continue
            unknown += 1
            if seen or unknown > 2:
                break
            j += 1


#: "merah emas dengan peony": a word before "dengan/with" never describes the noun after it.
_FORWARD_BLOCKERS = frozenset("dengan with".split())


def _gap_ok(tokens: list[str], a: int, b: int, max_gap: int = 2, *, forward: bool = False) -> bool:
    """Tokens in [a, b) are only fillers (at most *max_gap* of them)."""
    if b < a or b - a > max_gap:
        return False
    if forward and any(tokens[k] in _FORWARD_BLOCKERS for k in range(a, b)):
        return False
    return all(tokens[k] in FILLERS for k in range(a, b))


def _neighbours(m: Mention, candidates: list[Mention]) -> tuple[Mention | None, Mention | None]:
    prev = [n for n in candidates if n.clause == m.clause and n.end <= m.start and n is not m]
    nxt = [n for n in candidates if n.clause == m.clause and n.start >= m.end and n is not m]
    return (max(prev, key=lambda n: n.end) if prev else None, min(nxt, key=lambda n: n.start) if nxt else None)


def _adjacent(m: Mention, candidates: list[Mention], tokens: list[str], max_gap: int = 2) -> list[Mention]:
    """Adjacent candidates: ``[next, prev]`` order, only those separated by fillers (a noun of the same phrase,
    e.g. "red carpet", is the only candidate)."""
    same = [n for n in candidates if n is not m and n.start == m.start and n.end == m.end]
    if same:
        return same[:1]
    prev, nxt = _neighbours(m, candidates)
    out = []
    if nxt is not None and _gap_ok(tokens, m.end, nxt.start, max_gap, forward=True):
        out.append(nxt)
    if prev is not None and _gap_ok(tokens, prev.end, m.start, max_gap):
        out.append(prev)
    return out


def _apply_modifiers(mentions: list[Mention]) -> None:
    from app.services.themes.colors import adjust_hex

    colors = [m for m in mentions if m.kind == "color"]
    for m in colors:
        m.hex = COLORS[m.value].hex
    for mod in [m for m in mentions if m.kind == "mod"]:
        target = next((c for c in colors if c.end == mod.start and c.clause == mod.clause), None)  # "kuning muda"
        if target is None:
            target = next((c for c in colors if c.start == mod.end and c.clause == mod.clause), None)  # "light pink"
        if target is not None and target.hex is not None:
            target.hex = adjust_hex(target.hex, mod.value)


#: generic element + specific neighbour → defaults merged into the specific element
_COMPATIBLE: dict[tuple[str, str], dict[str, Any]] = {
    ("_arch", "backdrop"): {"style": "arch"},
    ("_arch", "entrance_gate"): {},
    ("_arch", "photo_booth"): {},
    ("_drapery", "backdrop"): {"style": "drape"},
    ("_drapery", "ceiling_drapery"): {},
    ("_drapery", "wall_drape"): {},
    ("_drapery", "pillar_wrap"): {"style": "fabric"},
    ("_neon", "backdrop"): {"style": "neon_sign"},
    ("_neon", "photo_booth"): {"style": "neon"},
    ("_neon", "signage"): {"style": "neon"},
    ("_balloon", "entrance_gate"): {"style": "balloon"},
    ("_balloon", "photo_booth"): {"style": "balloon"},
    ("_carpet", "aisle_runner"): {},
    ("_carpet", "carpet"): {},
}


def _merge_elements(mentions: list[Mention], tokens: list[str]) -> None:
    """Merge adjacent element mentions describing one thing ("kursi tiffany", "arch janur", "backdrop arch")."""
    elements = sorted((m for m in mentions if m.kind == "element"), key=lambda m: m.start)
    for a, b in zip(elements, elements[1:], strict=False):
        if a.merged or b.merged or a.clause != b.clause or not _gap_ok(tokens, a.end, b.start, 1):
            continue
        ea, eb = a.element, b.element
        if ea == eb:
            keep, drop, defaults = a, b, {}
        elif ea.startswith("_") and not eb.startswith("_") and (ea, eb) in _COMPATIBLE:
            keep, drop, defaults = b, a, _COMPATIBLE[(ea, eb)]
        elif eb.startswith("_") and not ea.startswith("_") and (eb, ea) in _COMPATIBLE:
            keep, drop, defaults = a, b, _COMPATIBLE[(eb, ea)]
        else:
            continue
        keep.value = (keep.element, {**defaults, **drop.value[1], **keep.value[1]})
        keep.start, keep.end = min(a.start, b.start), max(a.end, b.end)
        keep.negated = keep.negated or drop.negated
        drop.merged = True


def _zone_scopes(tokens: list[str], mentions: list[Mention]) -> None:
    """Assign explicit zones to items per clause (backward after a preposition, forward otherwise; zones
    chained with "dan/and" share the same items)."""
    items = [m for m in mentions if m.kind in _ITEM_KINDS and not m.merged]
    zones = [m for m in mentions if m.kind == "zone" and not m.negated]
    by_clause: dict[int, list[Mention]] = {}
    for m in sorted(items + zones, key=lambda m: (m.start, 0 if m.kind == "zone" else 1)):
        by_clause.setdefault(m.clause, []).append(m)
    for seq in by_clause.values():
        pending: list[Mention] = []  # items without a zone yet (or only a forward one)
        forward: list[str] = []
        last_assigned: list[Mention] = []
        prev_zone: Mention | None = None
        for m in seq:
            if m.kind != "zone":
                if forward:
                    m.zones = list(forward)
                pending.append(m)
                prev_zone = None
                continue
            chained = prev_zone is not None and all(
                tokens[k] in _CONJ or tokens[k] in FILLERS for k in range(prev_zone.end, m.start)
            )
            if chained and last_assigned:
                for item in last_assigned:
                    if m.value not in item.zones:
                        item.zones.append(m.value)
                if forward:
                    forward.append(m.value)
            elif _preceded_by_prep(tokens, m.start) and pending:
                for item in pending:
                    item.zones = [m.value]
                last_assigned = pending
                pending = []
                forward = []
            else:
                forward = [m.value]
                last_assigned = []
                pending = []
            prev_zone = m


def _resolve_element(element: str, zone: str | None) -> tuple[str, dict[str, Any]]:
    """Generic element words resolve by zone (``karpet`` on the pelaminan is a carpet, otherwise a runner)."""
    if element == "_drapery":
        target = {"wall": "wall_drape", "window": "wall_drape", "pillar": "pillar_wrap", "pelaminan": "backdrop",
                  "stage": "backdrop", "backdrop": "backdrop"}.get(zone or "", "ceiling_drapery")
        return target, dict(_COMPATIBLE.get(("_drapery", target), {}))
    if element == "_carpet":
        return ("carpet" if zone in ("pelaminan", "stage", "entrance", "photo_booth", "floor", "carpet")
                else "aisle_runner"), {}
    if element == "_arch":
        if zone in ("pelaminan", "stage", "backdrop", "photo_booth"):
            return "backdrop", {"style": "arch"}
        return "entrance_gate", {"style": "floral_arch"}
    if element == "_neon":
        return ("photo_booth", {"style": "neon"}) if zone == "photo_booth" else ("backdrop", {"style": "neon_sign"})
    if element == "_balloon":
        return ("photo_booth", {"style": "balloon"}) if zone == "photo_booth" else ("entrance_gate", {"style": "balloon"})
    return element, {}


def _color_param(element: str, sash: bool) -> str:
    if element == "chair" and sash:
        return "sash_hex"
    if element == "lighting":
        return "uplight_hex"
    return "color_hex"


def _first_color(m: Mention) -> str | None:
    return next((c.hex for c in m.colors if not c.negated and c.hex), None)


def _interpret(parsed: ParsedText, tokens: list[str]) -> None:
    from app.services.themes.element_schema import ELEMENTS, ZONE_MAIN_ELEMENT

    mentions = parsed.mentions
    locale = parsed.locale
    live = [m for m in mentions if not m.merged]
    nouns = [m for m in live if m.is_noun]

    # role hints ("aksen emas", "dominan merah")
    colors = [m for m in live if m.kind == "color"]
    for role in [m for m in live if m.kind == "role"]:
        for c in colors:
            if c.clause == role.clause and (_gap_ok(tokens, role.end, c.start, 1) or _gap_ok(tokens, c.end, role.start, 1)):
                c.role_hint = role.value
                break
    # colors → nouns ("mawar merah" / "red roses"; ties follow the language)
    for c in colors:
        adjacent = _adjacent(c, nouns, tokens)
        if not adjacent:
            continue
        if len(adjacent) == 2:
            noun = adjacent[1] if locale == "id" else adjacent[0]
        else:
            noun = adjacent[0]
        c.attached = noun
        noun.colors.append(c)
    # density → flowers ("banyak mawar", "mawar yang banyak"); next to another noun it says nothing about flowers
    density_targets = [m for m in live if m.kind in ("flower", "flower_any", "element", "light", "zone", "cue",
                                                     "material")]
    for d in [m for m in live if m.kind == "density"]:
        adjacent = _adjacent(d, density_targets, tokens)
        flowerish = [n for n in adjacent if n.kind in ("flower", "flower_any")]
        if flowerish:
            flowerish[0].density = d.value
        elif not adjacent and not d.weak and not d.negated:
            parsed.density = parsed.density or d.value
    # sizes → centerpieces ("centerpiece tinggi")
    for s in [m for m in live if m.kind == "size"]:
        for noun in _adjacent(s, [n for n in nouns if n.element == "centerpiece"], tokens, 1):
            noun.value = ("centerpiece", {**noun.value[1], "style": s.value})
            break
    # fabrics → drapery elements of the clause
    for mat in [m for m in live if m.kind == "material" and m.value in _FABRICS]:
        for n in nouns:
            if n.clause == mat.clause and n.element in ("_drapery", "ceiling_drapery", "wall_drape"):
                fabric = _FABRICS[mat.value]
                if n.element == "ceiling_drapery" and fabric == "velvet":
                    continue
                n.value = (n.element, {**n.value[1], "fabric": fabric})

    _zone_scopes(tokens, mentions)

    for m in sorted(live, key=lambda m: m.start):
        kind = m.kind
        if kind == "color":
            if m.negated:
                parsed.negated_colors.append(m.hex or COLORS[m.value].hex)
                continue
            attached_kind = m.attached.kind if m.attached is not None else None
            if attached_kind == "light":
                continue  # uplight colors are lighting, not palette colors
            parsed.colors.append(ColorUse(m.value, m.hex or COLORS[m.value].hex, m.role_hint, attached_kind, m.start))
        elif kind == "flower":
            if m.negated:
                parsed.negated_flowers.append(m.value)
                continue
            parsed.flowers.append(FlowerUse(m.value, _first_color(m), m.density, list(m.zones), m.start))
        elif kind == "flower_any":
            if m.negated:
                parsed.no_flowers = True
                continue
            if parsed.flower_color is None:
                parsed.flower_color = _first_color(m)
            if m.density:
                parsed.density = parsed.density or m.density
        elif kind == "style":
            (parsed.negated_styles if m.negated else parsed.styles).append(m.value)
        elif kind == "adat":
            (parsed.negated_adat if m.negated else parsed.adat).append(m.value)
        elif kind == "preset":
            if m.negated:
                parsed.negated_presets.append(m.value[0])
            else:
                parsed.presets.append((m.value[0], m.value[1], m.start))
        elif kind == "light":
            key, value = m.value
            color = _first_color(m)
            if key == "any":
                if color and not m.negated:  # "lampu ungu" → colored uplights
                    key, value = "uplights", True
                else:
                    continue
            if key not in ("temperature", "intensity", "uplights", "chandeliers", "fairy_lights", "candles"):
                continue  # lanterns are cultural cues (zone notes)
            if m.negated:
                if not isinstance(value, bool):
                    continue
                value = False
            parsed.lighting[key] = value
            if key == "uplights" and value and color:
                parsed.lighting["uplight_hex"] = color
            for zone in m.zones:
                zone_light = parsed.lighting_zones.setdefault(zone, {})
                zone_light[key] = value
                if key == "uplights" and value and color:
                    zone_light["uplight_hex"] = color
        elif kind == "zone":
            (parsed.negated_zones if m.negated else parsed.zones).append(m.value)
        elif kind == "element":
            raw, raw_params = m.value
            params = dict(raw_params)
            zone_hint = params.pop("_zone", None)
            sash = bool(params.pop("_sash", False))
            targets: list[str | None] = list(m.zones) or [zone_hint]
            for zone in targets:
                element, defaults = _resolve_element(raw, zone)
                definition = ELEMENTS[element]
                if zone is not None and zone not in definition.zones:
                    zone, explicit = None, False  # "taplak di plafon" → the element's own zone
                else:
                    explicit = zone is not None
                if m.negated:
                    parsed.negated_elements.append((element, zone if explicit and m.zones else None))
                    continue
                element_params = {**defaults, **params}
                color = _first_color(m)
                if color:
                    element_params[_color_param(element, sash)] = color
                parsed.elements.append(ElementUse(element, zone, explicit, element_params, m.start))
        elif kind == "material":
            (parsed.negated_materials if m.negated else parsed.materials).append(m.value)
        elif kind == "cue":
            if not m.negated:
                parsed.cues.append((m.value, m.zones[0] if m.zones else None))

    # zone colors ("pelaminan merah", "plafon putih") → the zone's main element
    for z in [m for m in live if m.kind == "zone" and not m.negated and m.colors]:
        main = ZONE_MAIN_ELEMENT.get(z.value)
        color = _first_color(z)
        if main and color:
            existing = next((e for e in parsed.elements if e.element == main and e.zone in (None, z.value)), None)
            if existing is not None:
                existing.params.setdefault(_color_param(main, False), color)
                existing.zone, existing.zone_explicit = z.value, True
            else:
                parsed.elements.append(ElementUse(main, z.value, True, {_color_param(main, False): color}, z.start))

    # mood: explicit time words (weight 2) beat event words (weight 1)
    scores = {"day": 0, "evening": 0}
    for m in live:
        if m.kind == "mood" and not m.negated:
            scores[m.value[0]] += m.value[1]
    if scores["day"] != scores["evening"]:
        parsed.mood = "day" if scores["day"] > scores["evening"] else "evening"

    for name in ("styles", "negated_styles", "adat", "negated_adat", "zones", "negated_zones", "materials",
                 "negated_materials", "negated_flowers", "negated_colors", "negated_presets"):
        setattr(parsed, name, list(dict.fromkeys(getattr(parsed, name))))


_GUESTS_RE = re.compile(r"(\d{2,5})\s*(?:tamu|orang|pax|guests?|undangan|org|people|persons?)\b")


def parse_text(text: str, *, locale: str | None = None) -> ParsedText:
    """Parse a free-text brief (see module docstring). ``locale`` overrides language detection."""
    tokens = tokenize(text or "")
    detected = locale if locale in ("id", "en") else detect_locale(text or "")
    mentions, clause_ids = _match(tokens)
    parsed = ParsedText(text=text or "", locale=detected, tokens=tokens, mentions=mentions)
    _apply_negation(tokens, clause_ids, mentions)
    _apply_modifiers(mentions)
    _merge_elements(mentions, tokens)
    _interpret(parsed, tokens)
    match = _GUESTS_RE.search(fold(text or ""))
    if match:
        parsed.guest_count = int(match.group(1))
    return parsed


def _lookup(value: Any, kind: str) -> Any:
    if not isinstance(value, str) or not value.strip():
        return None
    tokens = tuple(tokenize(value))
    for n in range(min(len(tokens), _MAX_PHRASE), 0, -1):
        for i in range(0, len(tokens) - n + 1):
            for lex in _LEX.get(tokens[i : i + n], ()):
                if lex.kind == kind:
                    return lex.value
    return None


def flower_from_text(value: Any) -> str | None:
    """FlowerType for a free word/phrase (``"Roses"`` → ``rose``, ``"baby's breath"`` → ``baby_breath``)."""
    from app.core.enums import FlowerType

    if isinstance(value, str):
        slug = re.sub(r"[^a-z0-9]+", "_", fold(value)).strip("_")
        if FlowerType.has(slug):
            return slug
    found = _lookup(value, "flower")
    return str(found) if found else None


def lexicon_lookup(value: Any, kind: str) -> Any:
    """First lexicon value of *kind* found in *value* (longest phrase first), else ``None``."""
    return _lookup(value, kind)


__all__ = [
    "FILLERS",
    "ColorUse",
    "ElementUse",
    "FlowerUse",
    "Mention",
    "ParsedText",
    "detect_locale",
    "flower_from_text",
    "lexicon_lookup",
    "parse_text",
    "tokenize",
]
