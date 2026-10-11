"""Printable venue markers (DV-FR-100/102): square poster PNG and A4 print PDF.

Poster layout (``POSTER_PX`` square, i.e. ``TARGET_FACTOR`` = 1.6 × the code edge)::

    ┌──────────────────────────────┐   deterministic high-texture border (seeded by venue_id + code):
    │  texture                     │   filled discs/ellipses, triangles, stars, blobs and strokes in varied
    │   ┌──────────────────────┐   │   colours/contrast – natural features for MindAR image tracking
    │   │ white quiet zone     │   │
    │   │   ┌──────────────┐   │   │   centre ``size_m × size_m``: the code itself –
    │   │   │  QR / ArUco  │   │   │   QR (payload ``{FRONTEND_BASE_URL}/ar/venue/{venue_id}?m={code}``) for
    │   │   └──────────────┘   │   │   kinds ``qr``/``image``, ``cv2.aruco`` DICT_4X4_50 marker for ``aruco``
    │   └──────────────────────┘   │
    └──────────────────────────────┘

The border contains no squares, rings or other concentric shapes (they imitate QR finder patterns). Every poster is
**self-verified** before it is returned: OpenCV must decode the QR payload (``cv2.QRCodeDetector``) or detect exactly
the marker id (``cv2.aruco.ArucoDetector``) at full and at half resolution; otherwise the next deterministic variant
(another texture salt and – for QR – another mask pattern) is tried. Rendering is therefore deterministic for a given
venue, code, kind and payload.

The PDF is always A4 portrait: page 1 holds the label, code, venue name, bilingual mounting instructions, the AR
URL, an assembly map and the 10 cm scale bar; the following pages print the poster at exact physical size – on one
page when it fits the printable area (174 × 237 mm), otherwise split into equal tiles – each with crop marks, a tile
label and the scale bar used to verify 100 % printing.
"""

from __future__ import annotations

import hashlib
import io
import logging
import math
from dataclasses import dataclass

import cv2
import numpy as np
import qrcode
from qrcode.constants import ERROR_CORRECT_M

from app.core.config import get_settings

log = logging.getLogger("app.venues.posters")

POSTER_RENDER_VERSION = 1
TARGET_FACTOR = 1.6
POSTER_PX = 1200
CODE_PX = 750  # POSTER_PX / TARGET_FACTOR
QUIET_PX = 90  # white quiet zone around the code (≥ 4 QR modules up to version 6, 0.7 ArUco cells)
ARUCO_DICTIONARY = "DICT_4X4_50"
QR_DICTIONARY = "QR"
#: Deterministic variants tried until OpenCV verifies the poster.
MAX_RENDER_ATTEMPTS = 16

# Colours of the texture (RGB): dark, light and saturated mid tones for strong local contrast.
_PALETTE: tuple[tuple[int, int, int], ...] = (
    (17, 24, 39), (0, 0, 0), (250, 250, 250), (255, 255, 255), (200, 30, 45), (245, 190, 30),
    (0, 140, 140), (90, 40, 150), (30, 110, 210), (240, 120, 40), (60, 160, 70), (120, 120, 120),
    (140, 20, 90), (20, 70, 60),
)


def ar_url(venue_id: str, code: int) -> str:
    """Deep link encoded in QR posters: ``{FRONTEND_BASE_URL}/ar/venue/{venue_id}?m={code}``."""
    return f"{get_settings().FRONTEND_BASE_URL}/ar/venue/{venue_id}?m={int(code)}"


def texture_seed(venue_id: str, code: int, salt: int = 0) -> int:
    digest = hashlib.sha256(f"marker-texture|{venue_id}|{int(code)}|{int(salt)}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


def poster_fingerprint(venue_id: str, code: int, kind: str, payload: str) -> str:
    """Changes whenever the poster pixels would change (used in the storage key → regenerate when stale)."""
    text = f"v{POSTER_RENDER_VERSION}|{venue_id}|{int(code)}|{kind}|{payload}|{POSTER_PX}|{CODE_PX}|{QUIET_PX}"
    return hashlib.sha256(text.encode()).hexdigest()[:12]


# =============================================================================================
# poster PNG
# =============================================================================================
def _band_point(rng: np.random.Generator, inner0: int, inner1: int) -> tuple[int, int]:
    """Random point of the texture band (outside the central square)."""
    while True:
        x, y = (int(v) for v in rng.integers(0, POSTER_PX, 2))
        if not (inner0 < x < inner1 and inner0 < y < inner1):
            return x, y


def render_texture(seed: int) -> np.ndarray:
    """Deterministic ``POSTER_PX²`` RGB texture: varied filled shapes and strokes, no squares or rings."""
    rng = np.random.default_rng(seed)
    k = POSTER_PX / 1600.0  # shape sizes were designed for a 1600 px poster
    img = np.empty((POSTER_PX, POSTER_PX, 3), np.uint8)
    img[:] = np.array([int(v) for v in rng.integers(196, 240, 3)], np.uint8)
    inner0 = (POSTER_PX - CODE_PX) // 2 - QUIET_PX
    inner1 = POSTER_PX - inner0
    aa = cv2.LINE_AA

    def px(value: float) -> int:
        return max(1, int(round(float(value) * k)))

    # A few large soft blobs give low-frequency variation, then many small high-contrast shapes.
    for _ in range(14):
        x, y = _band_point(rng, inner0, inner1)
        col = tuple(int(c) for c in rng.integers(150, 235, 3))
        axes = (px(rng.integers(60, 160)), px(rng.integers(40, 120)))
        cv2.ellipse(img, (x, y), axes, float(rng.uniform(0, 180)), 0, 360, col, -1, aa)
    for _ in range(int(round(480 * k * k))):
        x, y = _band_point(rng, inner0, inner1)
        col = tuple(int(c) for c in _PALETTE[int(rng.integers(0, len(_PALETTE)))])
        r = px(rng.integers(6, 58))
        kind = int(rng.integers(0, 5))
        if kind == 0:  # filled disc / ellipse
            axes = (r, max(3, int(r * rng.uniform(0.35, 1.0))))
            cv2.ellipse(img, (x, y), axes, float(rng.uniform(0, 180)), 0, 360, col, -1, aa)
        elif kind == 1:  # triangle
            angles = rng.uniform(0, 2 * math.pi, 3)
            pts = np.array([[x + r * math.cos(a), y + r * math.sin(a)] for a in angles], np.int32)
            cv2.fillPoly(img, [pts], col, aa)
        elif kind == 2:  # star
            spikes = int(rng.integers(5, 9))
            rot = float(rng.uniform(0, 2 * math.pi))
            star = []
            for j in range(2 * spikes):
                rr = r if j % 2 == 0 else r * 0.45
                a = rot + j * math.pi / spikes
                star.append([x + rr * math.cos(a), y + rr * math.sin(a)])
            cv2.fillPoly(img, [np.array(star, np.int32)], col, aa)
        elif kind == 3:  # wandering stroke
            stroke = [[float(x), float(y)]]
            a = float(rng.uniform(0, 2 * math.pi))
            for _ in range(int(rng.integers(3, 8))):
                a += float(rng.uniform(-1.2, 1.2))
                step = float(rng.uniform(18, 40)) * k
                stroke.append([stroke[-1][0] + step * math.cos(a), stroke[-1][1] + step * math.sin(a)])
            cv2.polylines(img, [np.array(stroke, np.int32)], False, col, px(rng.integers(3, 12)), aa)
        else:  # irregular blob (5–8 vertices)
            count = int(rng.integers(5, 9))
            angles = np.sort(rng.uniform(0, 2 * math.pi, count))
            radii = rng.uniform(0.45, 1.0, count) * r
            blob = [[x + rr * math.cos(a), y + rr * math.sin(a)] for a, rr in zip(angles, radii, strict=True)]
            cv2.fillPoly(img, [np.array(blob, np.int32)], col, aa)
    return img


def qr_matrix(payload: str, mask_pattern: int | None = None) -> np.ndarray:
    """QR modules (``True`` = dark) without quiet zone, error correction M (automatic or given mask)."""
    qr = qrcode.QRCode(version=None, error_correction=ERROR_CORRECT_M, box_size=1, border=0,
                       mask_pattern=mask_pattern)
    qr.add_data(payload)
    qr.make(fit=True)
    return np.array(qr.get_matrix(), dtype=bool)


def code_image(kind: str, code: int, payload: str, mask_pattern: int | None = None) -> np.ndarray:
    """``CODE_PX²`` grayscale code (0 = black, 255 = white): ArUco marker or QR symbol."""
    if kind == "aruco":
        dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
        return cv2.aruco.generateImageMarker(dictionary, int(code), CODE_PX, borderBits=1)
    modules = qr_matrix(payload, mask_pattern)
    n = modules.shape[0]
    index = np.arange(CODE_PX) * n // CODE_PX
    return np.where(modules[np.ix_(index, index)], 0, 255).astype(np.uint8)


def _compose(texture: np.ndarray, code: np.ndarray) -> np.ndarray:
    a = (POSTER_PX - CODE_PX) // 2
    texture[a - QUIET_PX : a + CODE_PX + QUIET_PX, a - QUIET_PX : a + CODE_PX + QUIET_PX] = 255
    texture[a : a + CODE_PX, a : a + CODE_PX] = code[..., None]
    return texture


def poster_decodes(rgb: np.ndarray, kind: str, code: int, payload: str) -> bool:
    """True when OpenCV reads the poster (QR payload / exactly the ArUco id) at full and half resolution."""
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    half = cv2.resize(gray, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    for image in (gray, half):
        if kind == "aruco":
            dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
            detector = cv2.aruco.ArucoDetector(dictionary, cv2.aruco.DetectorParameters())
            _corners, ids, _rejected = detector.detectMarkers(image)
            if ids is None or [int(i) for i in ids.ravel()] != [int(code)]:
                return False
        else:
            data, _points, _ = cv2.QRCodeDetector().detectAndDecode(image)
            if data != payload:
                return False
    return True


def render_poster(venue_id: str, code: int, kind: str, payload: str) -> np.ndarray:
    """The verified square poster as RGB ``POSTER_PX²`` (code edge = ``CODE_PX`` = poster / 1.6)."""
    img: np.ndarray | None = None
    for attempt in range(MAX_RENDER_ATTEMPTS):
        # attempt 0 uses the automatic QR mask; later attempts cycle through the 8 mask patterns
        mask = None if attempt == 0 or kind == "aruco" else (attempt - 1) % 8
        img = _compose(render_texture(texture_seed(venue_id, code, attempt)), code_image(kind, code, payload, mask))
        if poster_decodes(img, kind, code, payload):
            return img
    log.error("marker poster %s/%s (%s) could not be verified after %d attempts", venue_id, code, kind,
              MAX_RENDER_ATTEMPTS)
    assert img is not None
    return img


def poster_png(venue_id: str, code: int, kind: str, payload: str) -> bytes:
    rgb = render_poster(venue_id, code, kind, payload)
    ok, buf = cv2.imencode(".png", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_PNG_COMPRESSION, 6])
    if not ok:  # pragma: no cover - OpenCV always encodes uint8 images
        raise RuntimeError("PNG encoding failed")
    return buf.tobytes()


# =============================================================================================
# A4 PDF
# =============================================================================================
A4_W_MM = 210.0
A4_H_MM = 297.0
MARGIN_MM = 12.0
CROP_MM = 6.0  # clearance around printed poster areas for crop marks
TILE_MAX_W_MM = A4_W_MM - 2 * MARGIN_MM - 2 * CROP_MM  # 174
TILE_TOP_MM = A4_H_MM - MARGIN_MM - CROP_MM  # top edge of a tile on its page (from the bottom)
TILE_BOTTOM_RESERVED_MM = 36.0  # label + scale bar
TILE_MAX_H_MM = TILE_TOP_MM - TILE_BOTTOM_RESERVED_MM - CROP_MM  # 237


@dataclass(frozen=True)
class Tile:
    """A rectangle of the poster (mm, origin at the poster's top-left) printed on one A4 page."""

    index: int
    row: int
    col: int
    x_mm: float
    y_mm: float
    w_mm: float
    h_mm: float


@dataclass(frozen=True)
class PrintPlan:
    poster_mm: float
    rows: int
    cols: int
    tiles: tuple[Tile, ...]

    @property
    def pages(self) -> int:
        """Instruction page + one page per tile."""
        return 1 + len(self.tiles)


def plan_print(size_m: float) -> PrintPlan:
    """How a poster of code size *size_m* is printed on A4 at 100 % (poster = 1.6 × size_m): equal tiles no
    larger than the printable tile area (one tile when the poster fits)."""
    poster_mm = round(TARGET_FACTOR * float(size_m) * 1000.0, 4)
    cols = math.ceil(poster_mm / TILE_MAX_W_MM - 1e-9)
    rows = math.ceil(poster_mm / TILE_MAX_H_MM - 1e-9)
    tw, th = poster_mm / cols, poster_mm / rows
    tiles = tuple(
        Tile(r * cols + c + 1, r, c, c * tw, r * th, tw, th) for r in range(rows) for c in range(cols)
    )
    return PrintPlan(poster_mm, rows, cols, tiles)


def _pdf_text(text: str) -> str:
    """Standard PDF fonts use WinAnsi: replace characters they cannot show."""
    return text.encode("cp1252", "replace").decode("cp1252")


def _instructions(kind: str, mount: str, height_m: float, plan: PrintPlan) -> dict[str, list[str]]:
    h = f"{height_m:.2f}".rstrip("0").rstrip(".")
    h_id = h.replace(".", ",")
    mount_text = {
        "wall": (
            f"Fix the poster flat on the wall at its registered spot, centre {h} m above the floor and perfectly "
            "level (use a spirit level). Do not fold, crop or cover it.",
            f"Tempel poster rata di dinding pada titik yang terdaftar, titik tengah {h_id} m dari lantai dan benar-"
            "benar datar (gunakan waterpass). Jangan dilipat, dipotong, atau ditutupi.",
        ),
        "floor": (
            "Lay the poster flat on the floor at its registered spot with the top edge pointing toward the primary "
            "marker wall, and tape down all four edges.",
            "Letakkan poster rata di lantai pada titik yang terdaftar dengan sisi atas menghadap dinding penanda "
            "utama, lalu rekatkan keempat sisinya.",
        ),
        "stand": (
            f"Mount the poster on a rigid board on a stand at its registered spot, vertical and level, centre {h} m "
            "above the floor.",
            f"Pasang poster pada papan kaku di tiang penyangga pada titik yang terdaftar, tegak dan datar, titik "
            f"tengah {h_id} m dari lantai.",
        ),
    }.get(mount) or ("Mount the poster flat at its registered spot.", "Pasang poster rata di titik yang terdaftar.")
    print_text = (
        "Print at 100 % / actual size (no 'fit to page') on matte paper and check the 10 cm scale bar with a ruler "
        "before mounting.",
        "Cetak 100 % / ukuran sebenarnya (tanpa 'sesuaikan halaman') di kertas doff dan periksa skala 10 cm dengan "
        "penggaris sebelum memasang.",
    )
    use_text = (
        ("Open the event's AR viewer on a phone at the venue and point the camera at the marker.",
         "Buka penampil AR acara di ponsel saat berada di venue lalu arahkan kamera ke penanda.")
        if kind == "aruco"
        else ("Scan the QR code (or open the link below) on a phone at the venue and point the camera at the poster.",
              "Pindai kode QR (atau buka tautan di bawah) di ponsel saat berada di venue lalu arahkan kamera ke poster.")
    )
    en, id_ = [print_text[0]], [print_text[1]]
    if len(plan.tiles) > 1:
        n = len(plan.tiles)
        p = f"{plan.poster_mm:.0f}"
        en.append(f"The poster is {p} × {p} mm and is printed on {n} A4 tiles ({plan.cols} × {plan.rows}). Trim every "
                  "tile along its crop marks and join them edge to edge in the numbered order, without gaps or overlap.")
        id_.append(f"Poster berukuran {p} × {p} mm dan dicetak pada {n} lembar A4 ({plan.cols} × {plan.rows}). Potong "
                   "setiap lembar sesuai tanda potong lalu sambungkan rapat sesuai urutan nomor, tanpa celah atau "
                   "tumpang tindih.")
    en += [mount_text[0], use_text[0]]
    id_ += [mount_text[1], use_text[1]]
    return {"en": en, "id": id_}


def render_pdf(
    *,
    poster: bytes,
    size_m: float,
    code: int,
    kind: str,
    label: str | None,
    venue_name: str,
    mount: str,
    height_m: float,
    url: str,
) -> bytes:
    """A4 PDF: poster at exact physical size (tiled when larger than a page), crop marks, 10 cm scale bar,
    label, code, venue name, bilingual mounting instructions and the AR URL."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader, simpleSplit
    from reportlab.pdfgen import canvas

    plan = plan_print(size_m)
    image = ImageReader(io.BytesIO(poster))
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4, pageCompression=1)
    title = f"AR marker {code} - {venue_name}"
    pdf.setTitle(_pdf_text(title))
    pdf.setAuthor("Decor Visualizer")
    pdf.setSubject(_pdf_text(f"Venue marker {code} ({kind}), code {size_m * 100:.1f} cm"))
    left = MARGIN_MM * mm
    width = (A4_W_MM - 2 * MARGIN_MM) * mm

    def crop_marks(x0: float, y0: float, x1: float, y1: float) -> None:
        pdf.setLineWidth(0.4)
        pdf.setStrokeColorRGB(0, 0, 0)
        gap, length = 1.5 * mm, 4.5 * mm
        for x, sx in ((x0, -1), (x1, 1)):
            for y, sy in ((y0, -1), (y1, 1)):
                pdf.line(x + sx * gap, y, x + sx * (gap + length), y)
                pdf.line(x, y + sy * gap, x, y + sy * (gap + length))

    def scale_bar(x: float, y: float) -> None:
        pdf.setStrokeColorRGB(0, 0, 0)
        pdf.setFillColorRGB(0, 0, 0)
        pdf.setLineWidth(0.8)
        pdf.line(x, y, x + 100 * mm, y)
        for i in range(11):
            tick = (2.5 if i % 5 == 0 else 1.5) * mm
            pdf.line(x + i * 10 * mm, y, x + i * 10 * mm, y + tick)
        pdf.setFont("Helvetica", 7)
        pdf.drawString(x, y - 3.2 * mm, "0")
        pdf.drawRightString(x + 100 * mm, y - 3.2 * mm, "10 cm")
        pdf.drawString(x + 104 * mm, y + 0.4 * mm,
                       _pdf_text("Must measure exactly 10 cm / Harus tepat 10 cm"))

    def header(subtitle: str) -> float:
        top = (A4_H_MM - MARGIN_MM) * mm
        pdf.setFillColorRGB(0, 0, 0)
        pdf.setFont("Helvetica-Bold", 14)
        pdf.drawString(left, top - 5 * mm, _pdf_text(f"AR marker {code}" + (f" - {label}" if label else "")))
        pdf.setFont("Helvetica", 9)
        pdf.drawString(left, top - 10 * mm, _pdf_text(venue_name))
        pdf.drawString(left, top - 14.5 * mm, _pdf_text(subtitle))
        return top - 17 * mm

    def paragraphs(lines: dict[str, list[str]], y: float) -> float:
        for lang, heading in (("en", "English"), ("id", "Bahasa Indonesia")):
            pdf.setFont("Helvetica-Bold", 8.5)
            pdf.drawString(left, y, heading)
            y -= 4.2 * mm
            pdf.setFont("Helvetica", 8.2)
            for text in lines[lang]:
                for line in simpleSplit(_pdf_text("- " + text), "Helvetica", 8.2, width):
                    pdf.drawString(left, y, line)
                    y -= 3.6 * mm
            y -= 1.6 * mm
        return y

    def url_line(y: float) -> float:
        pdf.setFont("Helvetica", 7.5)
        for line in simpleSplit(_pdf_text(f"AR link: {url}"), "Helvetica", 7.5, width):
            pdf.drawString(left, y, line)
            y -= 3.4 * mm
        return y

    details = (
        f"Code {code} ({'ArUco ' + ARUCO_DICTIONARY if kind == 'aruco' else 'QR'}) - code size "
        f"{size_m * 1000:.0f} mm - poster {plan.poster_mm:.0f} x {plan.poster_mm:.0f} mm - mount: {mount}"
    )
    texts = _instructions(kind, mount, height_m, plan)
    p = plan.poster_mm * mm
    # page 1: instructions, AR link, assembly map, scale bar
    y = header(details) - 4 * mm
    y = paragraphs(texts, y)
    y = url_line(y) - 4 * mm
    map_size = min(70 * mm, y - (MARGIN_MM + 16) * mm)
    if map_size > 20 * mm:
        mx, my = left, y - map_size
        pdf.drawImage(image, mx, my, map_size, map_size)
        pdf.setStrokeColorRGB(0.85, 0.1, 0.1)
        pdf.setFillColorRGB(0.85, 0.1, 0.1)
        pdf.setLineWidth(0.8)
        pdf.setFont("Helvetica-Bold", 9)
        for tile in plan.tiles:
            tx = mx + tile.x_mm / plan.poster_mm * map_size
            ty = my + map_size - (tile.y_mm + tile.h_mm) / plan.poster_mm * map_size
            tw = tile.w_mm / plan.poster_mm * map_size
            th = tile.h_mm / plan.poster_mm * map_size
            pdf.rect(tx, ty, tw, th, stroke=1, fill=0)
            pdf.drawCentredString(tx + tw / 2, ty + th / 2 - 1.5 * mm, str(tile.index))
        pdf.setFillColorRGB(0, 0, 0)
    scale_bar(left, (MARGIN_MM + 4) * mm)
    pdf.showPage()
    for tile in plan.tiles:
        tw, th = tile.w_mm * mm, tile.h_mm * mm
        x0 = (A4_W_MM * mm - tw) / 2
        top = TILE_TOP_MM * mm
        y0 = top - th
        pdf.saveState()
        clip = pdf.beginPath()
        clip.rect(x0, y0, tw, th)
        pdf.clipPath(clip, stroke=0, fill=0)
        # place the whole poster so that this tile's region lands in the clip rectangle
        pdf.drawImage(image, x0 - tile.x_mm * mm, top + tile.y_mm * mm - p, p, p)
        pdf.restoreState()
        crop_marks(x0, y0, x0 + tw, y0 + th)
        pdf.setFillColorRGB(0, 0, 0)
        pdf.setFont("Helvetica-Bold", 10)
        pdf.drawString(left, (MARGIN_MM + 17) * mm, _pdf_text(
            f"Tile {tile.index} / {len(plan.tiles)} - row {tile.row + 1}, column {tile.col + 1}"
        ))
        pdf.setFont("Helvetica", 8)
        pdf.drawString(left, (MARGIN_MM + 12.5) * mm, _pdf_text(
            f"Marker {code} - {venue_name} - lembar {tile.index} / {len(plan.tiles)}"
        ))
        scale_bar(left, (MARGIN_MM + 4) * mm)
        pdf.showPage()
    pdf.save()
    return buf.getvalue()


__all__ = [
    "ARUCO_DICTIONARY",
    "CODE_PX",
    "POSTER_PX",
    "MAX_RENDER_ATTEMPTS",
    "POSTER_RENDER_VERSION",
    "QR_DICTIONARY",
    "QUIET_PX",
    "TARGET_FACTOR",
    "PrintPlan",
    "Tile",
    "ar_url",
    "code_image",
    "plan_print",
    "poster_decodes",
    "poster_fingerprint",
    "poster_png",
    "qr_matrix",
    "render_pdf",
    "render_poster",
    "render_texture",
    "texture_seed",
]
