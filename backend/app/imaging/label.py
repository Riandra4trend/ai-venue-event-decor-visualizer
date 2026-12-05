""""AI preview" labels and provenance metadata (ARCHITECTURE §2.12, §5.8, DV-FR-70/73).

* :func:`apply_label` burns a semi-transparent dark rounded badge with white text into the bottom-right
  corner (badge height ≈ 3.2 % of the short side, min 18 px, margin 1.5 %). The badge has a thin light
  rim so it stays visible on dark images, and white-on-dark text stays legible (contrast ≥ 7:1) on any
  background. Rendered 3× supersampled for smooth corners and text.
* :func:`embed_provenance` writes an XMP packet (IPTC ``DigitalSourceType`` =
  ``trainedAlgorithmicMedia``, generator, model, mode, created, …) into PNG (``iTXt``
  ``XML:com.adobe.xmp``), JPEG (``APP1``) or WebP (``VP8X`` + ``XMP `` chunk) **without re-encoding**
  the pixels; existing XMP packets are replaced. :func:`read_provenance` reads it back.
"""

from __future__ import annotations

import io
import json
import re
import struct
import xml.etree.ElementTree as ET
import zlib
from collections.abc import Mapping
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any
from xml.sax.saxutils import escape, quoteattr

import numpy as np
from PIL import Image, ImageDraw, ImageFont

__all__ = [
    "AI_PREVIEW",
    "AR_PREVIEW",
    "DIGITAL_SOURCE_TYPE_AI",
    "apply_label",
    "build_xmp",
    "embed_provenance",
    "read_provenance",
]

AI_PREVIEW = "AI preview"
AR_PREVIEW = "AR preview"
DIGITAL_SOURCE_TYPE_AI = "http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia"
_IPTC_DST_PREFIX = "http://cv.iptc.org/newscodes/digitalsourcetype/"
DV_NS = "https://ns.decor-visualizer.app/provenance/1.0/"

_BADGE_HEIGHT_FRAC = 0.032
_MIN_BADGE_PX = 18
_MARGIN_FRAC = 0.015
_BADGE_RGBA = (17, 17, 17, 184)  # ≈ 72 % opaque
_RIM_RGBA = (255, 255, 255, 96)
_TEXT_RGBA = (255, 255, 255, 255)
_SS = 3  # supersampling factor


# ---------------------------------------------------------------------------------------------
# badge
# ---------------------------------------------------------------------------------------------
@lru_cache(maxsize=64)
def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return ImageFont.load_default(size=max(4, int(size)))


# Pillow's bundled default font has no glyphs for typographic punctuation; map them to ASCII.
_PUNCT = str.maketrans({
    "\u2014": "-", "–": "-", "‒": "-", "−": "-", "‘": "'", "’": "'",
    "“": '"', "”": '"', "…": "...", " ": " ", "•": "-",
})


def _printable_label(text: str) -> str:
    return " ".join(str(text).translate(_PUNCT).split())


def _text_box(font: Any, text: str) -> tuple[int, int, int, int]:
    probe = ImageDraw.Draw(Image.new("L", (1, 1)))
    return probe.textbbox((0, 0), text, font=font)


def _render_badge(text: str, badge_h: int, max_w: int) -> Image.Image:
    """RGBA badge image of height ``badge_h`` (≤ ``max_w`` wide), premultiplied-correct downsampling."""
    h_ss = badge_h * _SS
    font_px = max(4, round(h_ss * 0.56))
    font = _font(font_px)
    x0, y0, x1, y1 = _text_box(font, text)
    text_w = x1 - x0
    pad = round(h_ss * 0.5)
    w_ss = text_w + 2 * pad
    if w_ss > max_w * _SS:  # long text on a narrow image: shrink the font to fit
        scale = (max_w * _SS - 2 * pad) / max(1, text_w)
        font_px = max(4, int(font_px * max(0.2, scale)))
        font = _font(font_px)
        x0, y0, x1, y1 = _text_box(font, text)
        text_w = x1 - x0
        w_ss = min(max_w * _SS, text_w + 2 * pad)
    w_ss = max(w_ss, h_ss)
    canvas = Image.new("RGBA", (w_ss, h_ss), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    radius = round(h_ss * 0.3)
    draw.rounded_rectangle((0, 0, w_ss - 1, h_ss - 1), radius=radius, fill=_BADGE_RGBA,
                           outline=_RIM_RGBA, width=max(1, _SS))
    # centre the ink box (not the advance box) so the text looks optically centred
    tx = (w_ss - text_w) / 2 - x0
    ty = (h_ss - (y1 - y0)) / 2 - y0
    draw.text((tx, ty), text, font=font, fill=_TEXT_RGBA)
    out_w = max(1, round(w_ss / _SS))
    small = canvas.convert("RGBa").resize((out_w, badge_h), Image.Resampling.LANCZOS)
    return small.convert("RGBA")


def apply_label(rgb: Any, text: str = AI_PREVIEW) -> np.ndarray:
    """Return a copy of ``rgb`` with the badge burned into the bottom-right corner.

    Accepts ``HxWx3`` (or ``HxWx4``; the badge area becomes opaque) uint8 images of any size ≥ 1×1;
    on tiny images the badge is shrunk to fit. ``text`` defaults to ``"AI preview"``; use
    ``"AR preview"`` for AR/3D captures.
    """
    img = np.asarray(rgb)
    if img.ndim != 3 or img.shape[2] not in (3, 4) or img.dtype != np.uint8:
        raise ValueError(f"apply_label: expected HxWx3/4 uint8 image, got {img.shape} {img.dtype}")
    h, w = img.shape[:2]
    if h == 0 or w == 0:
        raise ValueError("apply_label: empty image")
    label = _printable_label(text or AI_PREVIEW) or AI_PREVIEW
    short = min(h, w)
    margin = max(1, round(_MARGIN_FRAC * short))
    badge_h = max(_MIN_BADGE_PX, round(_BADGE_HEIGHT_FRAC * short))
    badge_h = max(1, min(badge_h, h - 2 * margin if h > 2 * margin else h))
    max_w = max(1, w - 2 * margin if w > 2 * margin else w)
    badge = _render_badge(label, badge_h, max_w)
    bw, bh = badge.size
    bw = min(bw, w)
    bh = min(bh, h)
    x = max(0, w - margin - bw)
    y = max(0, h - margin - bh)
    over = np.asarray(badge, dtype=np.float32)[:bh, :bw]
    alpha = over[..., 3:4] / 255.0
    out = img.copy()
    region = out[y : y + bh, x : x + bw, :3].astype(np.float32)
    blended = region * (1.0 - alpha) + over[..., :3] * alpha
    out[y : y + bh, x : x + bw, :3] = np.clip(np.floor(blended + 0.5), 0, 255).astype(np.uint8)
    if img.shape[2] == 4:
        a = out[y : y + bh, x : x + bw, 3].astype(np.float32) / 255.0
        a_new = alpha[..., 0] + a * (1.0 - alpha[..., 0])
        out[y : y + bh, x : x + bw, 3] = np.clip(np.floor(a_new * 255.0 + 0.5), 0, 255).astype(np.uint8)
    return out


# ---------------------------------------------------------------------------------------------
# XMP
# ---------------------------------------------------------------------------------------------
_NCNAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")
_XMP_START = b"<x:xmpmeta"
_XMP_END = b"</x:xmpmeta>"


def _xmp_value(value: Any) -> str:
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=UTC)
        return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _clean_xml_text(text: str) -> str:
    # XML 1.0 forbids most control characters; drop them.
    return "".join(ch for ch in text if ch in "\t\n\r" or ord(ch) >= 0x20)


def build_xmp(meta: Mapping[str, Any]) -> bytes:
    """Build the XMP packet (UTF-8 bytes) for ``meta``.

    Recognised keys: ``generator`` (→ ``xmp:CreatorTool``), ``created`` (→ ``xmp:CreateDate``; default
    now), ``label`` (→ ``dc:description``; default "AI preview"), ``digital_source_type`` (IPTC code or
    URI; default ``trainedAlgorithmicMedia``). Every scalar/JSON-able key is also stored as ``dv:<key>``.
    """
    data = dict(meta or {})
    created = data.get("created") or datetime.now(UTC)
    data["created"] = _xmp_value(created)
    data.setdefault("generator", "Decor Visualizer")
    dst = str(data.pop("digital_source_type", "") or DIGITAL_SOURCE_TYPE_AI)
    if not dst.startswith("http"):
        dst = _IPTC_DST_PREFIX + dst
    label = str(data.get("label") or AI_PREVIEW)
    attrs = [
        f"Iptc4xmpExt:DigitalSourceType={quoteattr(_clean_xml_text(dst))}",
        f"xmp:CreatorTool={quoteattr(_clean_xml_text(_xmp_value(data['generator'])))}",
        f"xmp:CreateDate={quoteattr(_clean_xml_text(data['created']))}",
    ]
    for key in sorted(data):
        if not _NCNAME.match(key) or data[key] is None:
            continue
        attrs.append(f"dv:{key}={quoteattr(_clean_xml_text(_xmp_value(data[key])))}")
    body = (
        '<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        '  <rdf:Description rdf:about=""\n'
        '    xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/"\n'
        '    xmlns:xmp="http://ns.adobe.com/xap/1.0/"\n'
        '    xmlns:dc="http://purl.org/dc/elements/1.1/"\n'
        f'    xmlns:dv="{DV_NS}"\n    '
        + "\n    ".join(attrs)
        + ">\n"
        "   <dc:description><rdf:Alt><rdf:li xml:lang=\"x-default\">"
        + escape(_clean_xml_text(label))
        + "</rdf:li></rdf:Alt></dc:description>\n"
        "  </rdf:Description>\n"
        " </rdf:RDF>\n"
        "</x:xmpmeta>\n"
        '<?xpacket end="w"?>'
    )
    return body.encode("utf-8")


# --- PNG ---------------------------------------------------------------------------------------
_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_XMP_KEYWORD = b"XML:com.adobe.xmp"


def _png_chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    if not data.startswith(_PNG_SIG):
        raise ValueError("not a PNG file")
    pos, chunks = len(_PNG_SIG), []
    while pos + 8 <= len(data):
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        ctype = data[pos + 4 : pos + 8]
        end = pos + 12 + length
        if end > len(data):
            raise ValueError("truncated PNG chunk")
        chunks.append((ctype, data[pos + 8 : pos + 8 + length]))
        pos = end
        if ctype == b"IEND":
            break
    if not chunks or chunks[0][0] != b"IHDR" or chunks[-1][0] != b"IEND":
        raise ValueError("malformed PNG")
    return chunks


def _png_chunk(ctype: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF)


def _is_png_xmp(ctype: bytes, payload: bytes) -> bool:
    return ctype == b"iTXt" and payload.startswith(_XMP_KEYWORD + b"\x00")


def _png_embed(data: bytes, xmp: bytes) -> bytes:
    chunks = _png_chunks(data)
    itxt = _XMP_KEYWORD + b"\x00" + b"\x00\x00" + b"\x00" + b"\x00" + xmp
    out = [_PNG_SIG]
    for i, (ctype, payload) in enumerate(chunks):
        if _is_png_xmp(ctype, payload):
            continue
        out.append(_png_chunk(ctype, payload))
        if i == 0:  # right after IHDR
            out.append(_png_chunk(b"iTXt", itxt))
    return b"".join(out)


# --- JPEG --------------------------------------------------------------------------------------
_JPEG_XMP_SIG = b"http://ns.adobe.com/xap/1.0/\x00"
_STANDALONE = {0x01, *range(0xD0, 0xD8)}


def _jpeg_segments(data: bytes) -> tuple[list[tuple[int, bytes]], bytes]:
    """Split a JPEG into header segments (marker, payload) before SOS and the remaining bytes."""
    if not data.startswith(b"\xff\xd8"):
        raise ValueError("not a JPEG file")
    pos, segs = 2, []
    n = len(data)
    while pos < n:
        if data[pos] != 0xFF:
            raise ValueError("malformed JPEG marker")
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            raise ValueError("truncated JPEG")
        marker = data[pos]
        pos += 1
        if marker == 0xDA or marker == 0xD9:  # SOS / EOI: the rest is copied verbatim
            return segs, bytes([0xFF, marker]) + data[pos:]
        if marker in _STANDALONE:
            segs.append((marker, b""))
            continue
        if pos + 2 > n:
            raise ValueError("truncated JPEG segment")
        (length,) = struct.unpack(">H", data[pos : pos + 2])
        if length < 2 or pos + length > n:
            raise ValueError("bad JPEG segment length")
        segs.append((marker, data[pos + 2 : pos + length]))
        pos += length
    raise ValueError("JPEG without image data")


def _jpeg_segment(marker: int, payload: bytes) -> bytes:
    if marker in _STANDALONE:
        return bytes([0xFF, marker])
    return bytes([0xFF, marker]) + struct.pack(">H", len(payload) + 2) + payload


def _jpeg_embed(data: bytes, xmp: bytes) -> bytes:
    payload = _JPEG_XMP_SIG + xmp
    if len(payload) + 2 > 0xFFFF:
        raise ValueError("XMP packet too large for a JPEG APP1 segment")
    segs, rest = _jpeg_segments(data)
    segs = [(m, p) for m, p in segs if not (m == 0xE1 and p.startswith(_JPEG_XMP_SIG))]
    # Keep JFIF APP0 / Exif APP1 first (as their specs require), then our XMP.
    insert_at = 0
    while insert_at < len(segs) and (
        (segs[insert_at][0] == 0xE0 and segs[insert_at][1].startswith(b"JFIF"))
        or (segs[insert_at][0] == 0xE1 and segs[insert_at][1].startswith(b"Exif\x00"))
    ):
        insert_at += 1
    segs.insert(insert_at, (0xE1, payload))
    return b"\xff\xd8" + b"".join(_jpeg_segment(m, p) for m, p in segs) + rest


# --- WebP --------------------------------------------------------------------------------------
def _webp_chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ValueError("not a WebP file")
    (riff_size,) = struct.unpack("<I", data[4:8])
    end = min(len(data), 8 + riff_size)
    pos, chunks = 12, []
    while pos + 8 <= end:
        ctype = data[pos : pos + 4]
        (size,) = struct.unpack("<I", data[pos + 4 : pos + 8])
        if pos + 8 + size > end:
            raise ValueError("truncated WebP chunk")
        chunks.append((ctype, data[pos + 8 : pos + 8 + size]))
        pos += 8 + size + (size & 1)
    if not chunks:
        raise ValueError("empty WebP")
    return chunks


def _webp_chunk(ctype: bytes, payload: bytes) -> bytes:
    pad = b"\x00" if len(payload) & 1 else b""
    return ctype + struct.pack("<I", len(payload)) + payload + pad


def _webp_embed(data: bytes, xmp: bytes) -> bytes:
    chunks = [(t, p) for t, p in _webp_chunks(data) if t != b"XMP "]
    if chunks[0][0] == b"VP8X":
        flags = bytearray(chunks[0][1])
        flags[0] |= 0x04
        chunks[0] = (b"VP8X", bytes(flags))
    else:
        with Image.open(io.BytesIO(data)) as im:
            width, height = im.size
        has_alpha = any(t == b"ALPH" for t, _ in chunks)
        for t, p in chunks:
            if t == b"VP8L" and len(p) >= 5:
                (bits,) = struct.unpack("<I", p[1:5])
                has_alpha = has_alpha or bool((bits >> 28) & 1)
        flags = 0x04 | (0x10 if has_alpha else 0)
        vp8x = bytes([flags, 0, 0, 0]) + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
        chunks.insert(0, (b"VP8X", vp8x))
    chunks.append((b"XMP ", xmp))
    body = b"WEBP" + b"".join(_webp_chunk(t, p) for t, p in chunks)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def _detect_fmt(data: bytes) -> str:
    if data.startswith(_PNG_SIG):
        return "png"
    if data.startswith(b"\xff\xd8"):
        return "jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    raise ValueError("unsupported image format for provenance (PNG, JPEG or WebP)")


def embed_provenance(image_bytes: bytes, fmt: str | None, meta: Mapping[str, Any]) -> bytes:
    """Return ``image_bytes`` with an XMP provenance packet (pixels untouched).

    :param fmt: ``"png"``, ``"jpeg"``/``"jpg"``, ``"webp"`` or ``None`` (sniffed). Must match the data.
    :raises ValueError: unsupported/malformed image data or format mismatch.
    """
    data = bytes(image_bytes)
    actual = _detect_fmt(data)
    want = (fmt or actual).strip().lower().lstrip(".")
    want = {"jpg": "jpeg", "image/jpeg": "jpeg", "image/png": "png", "image/webp": "webp"}.get(want, want)
    if want != actual:
        raise ValueError(f"format mismatch: declared {fmt!r} but data is {actual}")
    xmp = build_xmp(meta)
    if actual == "png":
        return _png_embed(data, xmp)
    if actual == "jpeg":
        return _jpeg_embed(data, xmp)
    return _webp_embed(data, xmp)


def _extract_xmp(data: bytes) -> bytes | None:
    start = data.find(_XMP_START)
    if start < 0:
        return None
    end = data.find(_XMP_END, start)
    if end < 0:
        return None
    return data[start : end + len(_XMP_END)]


def read_provenance(image_bytes: bytes) -> dict[str, Any] | None:
    """Read the provenance written by :func:`embed_provenance` (``None`` when absent or unparsable).

    Returns ``{"digital_source_type", "creator_tool", "create_date", "label", <dv:* fields>...}``.
    """
    packet = _extract_xmp(bytes(image_bytes))
    if packet is None:
        return None
    try:
        root = ET.fromstring(packet)
    except ET.ParseError:
        return None
    rdf = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
    desc = root.find(f".//{rdf}Description")
    if desc is None:
        return None
    out: dict[str, Any] = {}
    names = {
        "{http://iptc.org/std/Iptc4xmpExt/2008-02-29/}DigitalSourceType": "digital_source_type",
        "{http://ns.adobe.com/xap/1.0/}CreatorTool": "creator_tool",
        "{http://ns.adobe.com/xap/1.0/}CreateDate": "create_date",
    }
    for key, value in desc.attrib.items():
        if key in names:
            out[names[key]] = value
        elif key.startswith("{" + DV_NS + "}"):
            out[key[len(DV_NS) + 2 :]] = value
    li = desc.find(".//{http://purl.org/dc/elements/1.1/}description//" + rdf + "li")
    if li is not None and li.text:
        out["label"] = li.text
    return out
