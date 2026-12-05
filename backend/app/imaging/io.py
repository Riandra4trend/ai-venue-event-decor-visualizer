"""Image decoding / encoding (ARCHITECTURE §2.12).

Upload policy (:func:`load_upload`)
-----------------------------------
* **Accepted**: JPEG (incl. multi-picture MPO, first image), PNG (incl. APNG, first frame), WebP (incl.
  animated, first frame), HEIC/HEIF (iPhone; via ``pillow-heif``) and AVIF (HEIF-family container,
  decoded natively by Pillow 12).
* **Rejected with 415** ``image.unsupported_format``: GIF (animations / palette art, not camera photos,
  frame-count bombs), BMP/DIB (uncompressed, rarely produced by phones, fragile headers), TIFF
  (multi-page, 16/32-bit and CMYK scans, many codecs → large attack surface and memory use), and every
  other container (ICO, PSD, SVG, PDF, …). Format is decided from the file's magic bytes, never from
  the file name or the client-supplied content type, and Pillow is only allowed to use the decoders of
  the accepted formats.
* **Decompression bombs**: images above 80 megapixels are rejected with 413
  ``image.too_many_pixels`` *before* pixel data is decoded (Pillow's own bomb error is mapped too).
* Zero-byte, truncated or garbage input → 415 ``image.empty`` / ``image.corrupt``.
* When the ``pillow-heif`` native library cannot be loaded (for example a host policy blocks its DLL), the
  module still imports: a warning is logged once and HEIC/HEIF uploads get 415 ``image.heic_unavailable``.
* EXIF orientation 1–8 is applied, embedded ICC profiles are converted to sRGB (iPhone Display-P3,
  Adobe RGB, CMYK), every pixel mode (CMYK, L, LA, P, I;16, I, F, …) becomes 8-bit RGB, transparency
  is composited on **white**, and the image is downscaled to ``max_side`` with ``INTER_AREA``.
* The returned pixels carry **no metadata at all** (GPS, timestamps, serial numbers, XMP, ICC are all
  dropped); only the camera fields needed for the ground-plane model are returned in ``meta["exif"]``
  (``FocalLength``, ``FocalLengthIn35mmFilm``, ``Make``, ``Model``). Re-encode with the ``encode_*``
  helpers, which never write metadata.
"""

from __future__ import annotations

import io
import logging
import math
import re
import struct
import zlib
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np
import pillow_heif
from PIL import Image, ImageCms, ImageOps, UnidentifiedImageError

from app.core.errors import PayloadTooLarge, UnsupportedMedia
from app.core.i18n import register_messages

log = logging.getLogger(__name__)

try:
    pillow_heif.register_heif_opener(thumbnails=False)
    HEIF_AVAILABLE = True
except (ImportError, OSError) as _heif_error:
    HEIF_AVAILABLE = False
    log.warning(
        "HEIC/HEIF uploads are disabled: the pillow-heif native library could not be loaded (%s)",
        type(_heif_error).__name__,
    )

__all__ = [
    "ACCEPTED_UPLOAD_FORMATS",
    "HEIF_AVAILABLE",
    "MAX_PIXELS",
    "LoadedImage",
    "decode_image",
    "decode_rgba",
    "encode_jpeg",
    "encode_png",
    "encode_webp",
    "load_upload",
    "make_thumbnail",
    "sniff_format",
]

#: Hard pixel limit (decompression-bomb guard), 80 megapixels.
MAX_PIXELS = 80_000_000
#: Smallest accepted side of an uploaded photo.
MIN_UPLOAD_SIDE = 32
#: Formats accepted by :func:`load_upload` (sniffed names).
ACCEPTED_UPLOAD_FORMATS: tuple[str, ...] = ("jpeg", "png", "webp", "heif", "avif")

_MIME = {
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "heif": "image/heic",
    "avif": "image/avif",
}
# Pillow plugin names allowed to decode each sniffed format.
_PIL_FORMATS = {
    "jpeg": ("JPEG", "MPO"),
    "png": ("PNG",),
    "webp": ("WEBP",),
    "heif": ("HEIF",),
    "avif": ("AVIF", "HEIF"),
}
_HEIF_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"hevm", b"hevs", b"mif1", b"msf1", b"mif2"}
_AVIF_BRANDS = {b"avif", b"avis"}

_EXIF_ORIENTATION = 0x0112
_EXIF_MAKE = 0x010F
_EXIF_MODEL = 0x0110
_EXIF_IFD = 0x8769
_EXIF_FOCAL_LENGTH = 0x920A
_EXIF_FOCAL_35MM = 0xA405

_TRANSPOSE = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}

register_messages(
    {
        "image.empty": {"en": "The file is empty.", "id": "Berkas kosong."},
        "image.unsupported_format": {
            "en": "Unsupported image format. Please upload a JPEG, PNG, WebP or HEIC photo.",
            "id": "Format gambar tidak didukung. Silakan unggah foto JPEG, PNG, WebP, atau HEIC.",
        },
        "image.corrupt": {
            "en": "The image could not be read. The file may be damaged or incomplete. Please upload it again.",
            "id": "Gambar tidak dapat dibaca. Berkas mungkin rusak atau tidak lengkap. Silakan unggah ulang.",
        },
        "image.heic_unavailable": {
            "en": "HEIC photos cannot be processed right now. Please upload a JPEG, PNG or WebP photo.",
            "id": "Foto HEIC belum dapat diproses saat ini. Silakan unggah foto JPEG, PNG, atau WebP.",
        },
        "image.too_many_pixels": {
            "en": "The image is too large ({megapixels} MP). The maximum is {max_mp} MP.",
            "id": "Gambar terlalu besar ({megapixels} MP). Maksimal {max_mp} MP.",
        },
        "image.too_small": {
            "en": "The image is too small (minimum {min_side} pixels per side).",
            "id": "Gambar terlalu kecil (minimal {min_side} piksel per sisi).",
        },
    }
)


@dataclass
class LoadedImage:
    """Result of :func:`load_upload`: metadata-free RGB pixels plus a small, safe ``meta`` dict."""

    rgb: np.ndarray
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def width(self) -> int:
        return int(self.rgb.shape[1])

    @property
    def height(self) -> int:
        return int(self.rgb.shape[0])


# ---------------------------------------------------------------------------------------------
# sniffing & opening
# ---------------------------------------------------------------------------------------------
def _as_bytes(data: Any) -> bytes:
    if isinstance(data, bytes):
        return data
    if isinstance(data, (bytearray, memoryview)):
        return bytes(data)
    raise TypeError(f"expected bytes, got {type(data).__name__}")


def sniff_format(data: bytes) -> str | None:
    """Identify an image container from its magic bytes.

    Returns ``"jpeg" | "png" | "webp" | "heif" | "avif" | "gif" | "bmp" | "tiff" | "ico" | "psd" | None``.
    """
    head = data[:64]
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        box_size = struct.unpack(">I", head[0:4])[0]
        end = min(len(data), box_size if box_size >= 16 else 16, 4096)
        brands = {head[8:12]} | {data[i : i + 4] for i in range(16, end - 3, 4)}
        if brands & _AVIF_BRANDS:
            return "avif"
        if brands & _HEIF_BRANDS:
            return "heif"
        return None
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:2] == b"BM":
        return "bmp"
    if head[:4] in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
        return "tiff"
    if head[:4] == b"\x00\x00\x01\x00":
        return "ico"
    if head[:4] == b"8BPS":
        return "psd"
    return None


def _unsupported(fmt: str | None) -> UnsupportedMedia:
    return UnsupportedMedia(
        "image.unsupported_format",
        params={"format": (fmt or "unknown").upper()},
        details={"format": fmt, "accepted": list(ACCEPTED_UPLOAD_FORMATS)},
    )


def _corrupt(reason: str) -> UnsupportedMedia:
    # The reason is logged at debug level only; it may contain parser internals.
    log.debug("image decode failed: %s", reason)
    return UnsupportedMedia("image.corrupt")


def _too_many_pixels(width: int, height: int, *, pixels: int | None = None) -> PayloadTooLarge:
    total = pixels if pixels is not None else width * height
    mp = round(total / 1_000_000, 1)
    return PayloadTooLarge(
        "image.too_many_pixels",
        params={"megapixels": mp, "max_mp": MAX_PIXELS // 1_000_000},
        details={"width": width or None, "height": height or None, "pixels": total, "max_pixels": MAX_PIXELS},
    )


def _bomb(exc: BaseException) -> PayloadTooLarge:
    """Map Pillow's ``DecompressionBombError`` ("Image size (N pixels) exceeds ...") to our 413."""
    match = re.search(r"\((\d+) pixels\)", str(exc))
    return _too_many_pixels(0, 0, pixels=int(match.group(1)) if match else MAX_PIXELS + 1)


_DECODE_ERRORS = (OSError, SyntaxError, ValueError, EOFError, struct.error, zlib.error, RuntimeError, IndexError,
                  TypeError, KeyError)


def _open(buf: bytes, fmt: str) -> Image.Image:
    """Open (header only) with only the allowed decoder; enforce the pixel limit before decoding."""
    if fmt == "heif" and not HEIF_AVAILABLE:
        raise UnsupportedMedia("image.heic_unavailable", details={"format": fmt})
    try:
        im = Image.open(io.BytesIO(buf), formats=list(_PIL_FORMATS[fmt]))
    except Image.DecompressionBombError as exc:
        raise _bomb(exc) from None
    except UnidentifiedImageError as exc:
        raise _corrupt(str(exc)) from None
    except MemoryError:
        raise _too_many_pixels(0, 0, pixels=MAX_PIXELS + 1) from None
    except _DECODE_ERRORS as exc:
        raise _corrupt(f"{type(exc).__name__}: {exc}") from None
    w, h = im.size
    if w <= 0 or h <= 0:
        raise _corrupt("zero-sized image")
    if w * h > MAX_PIXELS:
        raise _too_many_pixels(w, h)
    return im


def _load_first_frame(im: Image.Image) -> int:
    frames = int(getattr(im, "n_frames", 1) or 1)
    try:
        if frames > 1:
            im.seek(0)
        im.load()
    except Image.DecompressionBombError as exc:
        raise _bomb(exc) from None
    except MemoryError:
        raise _too_many_pixels(*im.size) from None
    except _DECODE_ERRORS as exc:
        raise _corrupt(f"{type(exc).__name__}: {exc}") from None
    return frames


# ---------------------------------------------------------------------------------------------
# EXIF
# ---------------------------------------------------------------------------------------------
def _to_float(value: Any) -> float | None:
    try:
        if isinstance(value, tuple) and len(value) == 2:
            num, den = value
            f = float(num) / float(den)
        elif isinstance(value, (bytes, bytearray)):
            return None
        else:
            f = float(value)
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def _clean_str(value: Any, limit: int = 64) -> str | None:
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("latin-1", "replace")
    text = "".join(ch for ch in str(value) if ch.isprintable()).replace("\x00", "").strip()
    return text[:limit] or None


def _read_exif(im: Image.Image) -> tuple[dict[str, Any], int]:
    """Return the four camera fields and the orientation (1 when missing/invalid). Never raises."""
    fields: dict[str, Any] = {"FocalLength": None, "FocalLengthIn35mmFilm": None, "Make": None, "Model": None}
    try:
        exif = im.getexif()
    except Exception:  # noqa: BLE001 - malformed EXIF must never fail an upload
        return fields, 1
    orientation = 1
    try:
        raw = exif.get(_EXIF_ORIENTATION)
        if raw is not None and int(raw) in range(1, 9):
            orientation = int(raw)
    except (TypeError, ValueError):
        orientation = 1
    fields["Make"] = _clean_str(exif.get(_EXIF_MAKE))
    fields["Model"] = _clean_str(exif.get(_EXIF_MODEL))
    try:
        sub = exif.get_ifd(_EXIF_IFD)
    except Exception:  # noqa: BLE001
        sub = {}
    focal = _to_float(sub.get(_EXIF_FOCAL_LENGTH, exif.get(_EXIF_FOCAL_LENGTH)))
    if focal is not None and 0.5 <= focal <= 2000:
        fields["FocalLength"] = round(focal, 3)
    f35 = _to_float(sub.get(_EXIF_FOCAL_35MM, exif.get(_EXIF_FOCAL_35MM)))
    if f35 is not None and 4 <= f35 <= 2000:
        fields["FocalLengthIn35mmFilm"] = round(f35, 2)
    return fields, orientation


def _apply_orientation(im: Image.Image, orientation: int) -> Image.Image:
    if orientation == 1:
        return im
    try:
        out = ImageOps.exif_transpose(im)
        if out is not None:
            return out
    except Exception:  # noqa: BLE001 - fall back to the plain transpose table
        pass
    method = _TRANSPOSE.get(orientation)
    return im.transpose(method) if method is not None else im


# ---------------------------------------------------------------------------------------------
# pixel conversion
# ---------------------------------------------------------------------------------------------
_SRGB_PROFILE = ImageCms.createProfile("sRGB")


def _icc_to_srgb(im: Image.Image, icc: bytes | None) -> tuple[Image.Image, bool]:
    """Convert an RGB/RGBA/CMYK image with an embedded ICC profile to sRGB. Never raises."""
    if not icc or im.mode not in ("RGB", "RGBA", "CMYK"):
        return im, False
    try:
        src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        if im.mode != "CMYK":
            desc = (ImageCms.getProfileDescription(src) or "").lower()
            if "srgb" in desc:
                return im, False
        out_mode = "RGBA" if im.mode == "RGBA" else "RGB"
        converted = ImageCms.profileToProfile(
            im, src, _SRGB_PROFILE, renderingIntent=ImageCms.Intent.PERCEPTUAL, outputMode=out_mode
        )
        return (converted if converted is not None else im), True
    except Exception as exc:  # noqa: BLE001 - a broken profile must not fail the upload
        log.debug("ICC conversion skipped: %s", exc)
        return im, False


def _high_bit_to_u8(arr: np.ndarray) -> np.ndarray:
    a = np.nan_to_num(arr.astype(np.float64))
    if a.size == 0:
        return a.astype(np.uint8)
    hi = float(a.max())
    if np.issubdtype(arr.dtype, np.floating):
        scale = 255.0 if hi <= 1.0 else (255.0 / 65535.0 if hi > 255.0 else 1.0)
    elif hi > 255.0:
        scale = 255.0 / 65535.0
    else:
        scale = 1.0
    return np.clip(np.floor(a * scale + 0.5), 0, 255).astype(np.uint8)


def _to_rgba_or_rgb(im: Image.Image) -> tuple[np.ndarray, bool]:
    """Return ``(array, has_alpha)``: ``HxWx4`` uint8 when the image has transparency else ``HxWx3``."""
    mode = im.mode
    has_trns = "transparency" in im.info
    if mode == "RGB" and not has_trns:
        return np.asarray(im, dtype=np.uint8), False
    if mode in ("RGBA", "RGBa", "LA", "La", "PA") or (mode in ("P", "RGB", "L") and has_trns):
        rgba = im.convert("RGBA")
        arr = np.asarray(rgba, dtype=np.uint8)
        if int(arr[..., 3].min(initial=255)) == 255:
            return np.ascontiguousarray(arr[..., :3]), False
        return arr, True
    if mode in ("I;16", "I;16L", "I;16B", "I;16N", "I", "F"):
        gray = _high_bit_to_u8(np.asarray(im))
        return np.repeat(gray[..., None], 3, axis=2), False
    if mode in ("L", "1", "P", "CMYK", "YCbCr", "LAB", "HSV"):
        return np.asarray(im.convert("RGB"), dtype=np.uint8), False
    rgba = np.asarray(im.convert("RGBA"), dtype=np.uint8)
    if int(rgba[..., 3].min(initial=255)) == 255:
        return np.ascontiguousarray(rgba[..., :3]), False
    return rgba, True


def _composite_on_white(rgba: np.ndarray) -> np.ndarray:
    a = rgba[..., 3:4].astype(np.float32) * np.float32(1.0 / 255.0)
    rgb = rgba[..., :3].astype(np.float32)
    out = rgb * a + np.float32(255.0) * (np.float32(1.0) - a)
    return np.clip(np.floor(out + 0.5), 0, 255).astype(np.uint8)


def _target_size(w: int, h: int, max_side: int) -> tuple[int, int]:
    longest = max(w, h)
    if longest <= max_side:
        return w, h
    s = max_side / float(longest)
    return max(1, int(round(w * s))), max(1, int(round(h * s)))


def _resize_area(arr: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    if (arr.shape[1], arr.shape[0]) == size:
        return arr
    return cv2.resize(arr, size, interpolation=cv2.INTER_AREA)


def _decode(buf: bytes, *, allowed: tuple[str, ...], max_side: int | None, keep_alpha: bool,
            want_meta: bool) -> tuple[np.ndarray, dict[str, Any]]:
    if not buf:
        raise UnsupportedMedia("image.empty")
    fmt = sniff_format(buf)
    if fmt is None or fmt not in allowed:
        raise _unsupported(fmt)
    im = _open(buf, fmt)
    orig_w, orig_h = im.size
    exif_fields, orientation = _read_exif(im) if want_meta else ({}, 1)
    if not want_meta:
        try:
            raw = im.getexif().get(_EXIF_ORIENTATION)
            orientation = int(raw) if raw is not None and int(raw) in range(1, 9) else 1
        except Exception:  # noqa: BLE001
            orientation = 1
    if max_side is not None and fmt == "jpeg" and im.mode in ("RGB", "L", "CMYK", "YCbCr"):
        tw, th = _target_size(orig_w, orig_h, max_side)
        if (tw, th) != (orig_w, orig_h):
            try:
                im.draft(im.mode, (tw, th))  # DCT-domain downscale (1/2, 1/4, 1/8): fast for 48 MP photos
            except Exception:  # noqa: BLE001
                pass
    frames = _load_first_frame(im)
    icc = im.info.get("icc_profile")
    mode = im.mode
    try:
        if mode == "CMYK":
            im, icc_done = _icc_to_srgb(im, icc)
            if im.mode == "CMYK":
                im = im.convert("RGB")
        else:
            icc_done = False
        im = _apply_orientation(im, orientation)
        arr, has_alpha = _to_rgba_or_rgb(im)
    except Image.DecompressionBombError as exc:
        raise _bomb(exc) from None
    except _DECODE_ERRORS as exc:
        raise _corrupt(f"{type(exc).__name__}: {exc}") from None
    if arr.ndim != 3 or arr.shape[0] == 0 or arr.shape[1] == 0:
        raise _corrupt("empty pixel data")

    if has_alpha and not keep_alpha:
        arr = _composite_on_white(arr)
    # Size of the full-resolution image after orientation (the decoded array may be a JPEG draft).
    ow, oh = _oriented(orig_w, orig_h, orientation)
    resized = False
    if max_side is not None:
        size = _target_size(ow, oh, max_side)
        if size != (arr.shape[1], arr.shape[0]):
            arr = _resize_area(arr, size)
        resized = size != (ow, oh)
    if icc and not icc_done and mode in ("RGB", "RGBA", "RGBa", "P", "PA"):
        pil = Image.fromarray(arr, "RGBA" if arr.shape[2] == 4 else "RGB")
        pil, icc_done = _icc_to_srgb(pil, icc)
        arr = np.asarray(pil, dtype=np.uint8)
    arr = np.ascontiguousarray(arr)
    if keep_alpha and arr.shape[2] == 3:
        arr = np.dstack([arr, np.full(arr.shape[:2], 255, dtype=np.uint8)])

    meta: dict[str, Any] = {}
    if want_meta:
        meta = {
            "format": fmt,
            "mime": _MIME[fmt],
            "width": int(arr.shape[1]),
            "height": int(arr.shape[0]),
            "original_width": int(ow),
            "original_height": int(oh),
            "orientation": orientation,
            "mode": mode,
            "had_alpha": bool(has_alpha),
            "frames": frames,
            "resized": resized,
            "icc_converted": bool(icc_done),
            "exif": exif_fields,
        }
    return arr, meta


def _oriented(w: int, h: int, orientation: int) -> tuple[int, int]:
    return (h, w) if orientation in (5, 6, 7, 8) else (w, h)


# ---------------------------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------------------------
def load_upload(data: bytes, *, max_side: int) -> LoadedImage:
    """Validate and decode an uploaded photo (see the module docstring for the full policy).

    :param data: the raw upload bytes.
    :param max_side: longest side of the returned image (downscaled with ``INTER_AREA``, never upscaled).
    :returns: :class:`LoadedImage` with ``rgb`` (HxWx3 uint8, C-contiguous) and ``meta`` =
        ``{format, mime, width, height, original_width, original_height, orientation, mode, had_alpha,
        frames, resized, icc_converted, exif: {FocalLength, FocalLengthIn35mmFilm, Make, Model}}``.
    :raises UnsupportedMedia: empty, unsupported, corrupt/truncated or too small (415).
    :raises PayloadTooLarge: more than ``MAX_UPLOAD_MB`` bytes or more than 80 MP (413).
    """
    if not isinstance(max_side, int) or isinstance(max_side, bool) or max_side < 16:
        raise ValueError("max_side must be an integer ≥ 16")
    buf = _as_bytes(data)
    if not buf:
        raise UnsupportedMedia("image.empty")
    try:
        from app.core.config import get_settings

        settings = get_settings()
        if len(buf) > settings.max_upload_bytes:
            raise PayloadTooLarge("payload_too_large", params={"max_mb": settings.MAX_UPLOAD_MB},
                                  details={"bytes": len(buf), "max_bytes": settings.max_upload_bytes})
    except PayloadTooLarge:
        raise
    except Exception:  # noqa: BLE001 - settings unavailable: the router enforces the byte limit
        pass
    rgb, meta = _decode(buf, allowed=ACCEPTED_UPLOAD_FORMATS, max_side=max_side, keep_alpha=False, want_meta=True)
    ow, oh = meta["original_width"], meta["original_height"]
    if min(ow, oh) < MIN_UPLOAD_SIDE:
        raise UnsupportedMedia("image.too_small", params={"min_side": MIN_UPLOAD_SIDE},
                               details={"width": ow, "height": oh})
    return LoadedImage(rgb=rgb, meta=meta)


def decode_image(data: bytes) -> np.ndarray:
    """Decode an image (JPEG/PNG/WebP/HEIF/AVIF) to ``HxWx3`` uint8 RGB at full size.

    EXIF orientation is applied, ICC profiles converted to sRGB and alpha composited on white.
    :raises UnsupportedMedia: / :raises PayloadTooLarge: as :func:`load_upload` (no byte limit here).
    """
    rgb, _ = _decode(_as_bytes(data), allowed=ACCEPTED_UPLOAD_FORMATS, max_side=None, keep_alpha=False,
                     want_meta=False)
    return rgb


def decode_rgba(data: bytes) -> np.ndarray:
    """Decode an image to ``HxWx4`` uint8 RGBA (alpha preserved; opaque images get alpha 255)."""
    rgba, _ = _decode(_as_bytes(data), allowed=ACCEPTED_UPLOAD_FORMATS, max_side=None, keep_alpha=True,
                      want_meta=False)
    return rgba


def _pil_from_array(arr: Any, *, allow_alpha: bool, allow_gray: bool = True,
                    allow_u16: bool = False) -> Image.Image:
    a = np.asarray(arr)
    if a.dtype == bool:
        a = a.astype(np.uint8) * 255
    if a.ndim == 3 and a.shape[2] == 1:
        a = a[..., 0]
    if a.ndim == 2:
        if not allow_gray:
            raise ValueError("expected a color image")
        if a.dtype == np.uint16 and allow_u16:
            # Pillow infers "I;16" from native uint16 (passing the mode explicitly is deprecated in 12.x).
            return Image.fromarray(np.ascontiguousarray(a.astype("<u2", copy=False)))
        if a.dtype != np.uint8:
            raise ValueError(f"expected uint8 pixels, got {a.dtype}")
        return Image.fromarray(np.ascontiguousarray(a), "L")
    if a.ndim != 3 or a.shape[2] not in (3, 4):
        raise ValueError(f"expected HxW, HxWx3 or HxWx4 array, got shape {a.shape}")
    if a.dtype != np.uint8:
        raise ValueError(f"expected uint8 pixels, got {a.dtype}")
    if a.shape[0] == 0 or a.shape[1] == 0:
        raise ValueError("empty image")
    if a.shape[2] == 4:
        if allow_alpha:
            return Image.fromarray(np.ascontiguousarray(a), "RGBA")
        a = _composite_on_white(a)
    return Image.fromarray(np.ascontiguousarray(a), "RGB")


def encode_jpeg(rgb: Any, quality: int = 90) -> bytes:
    """Encode ``HxWx3`` (or gray ``HxW``; RGBA is composited on white) as baseline JPEG without metadata."""
    if not 1 <= int(quality) <= 100:
        raise ValueError("quality must be 1..100")
    im = _pil_from_array(rgb, allow_alpha=False)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=int(quality), optimize=True)
    return buf.getvalue()


def encode_png(arr: Any, compress_level: int = 6) -> bytes:
    """Encode gray (uint8 / uint16 / bool), RGB or RGBA as PNG without metadata."""
    im = _pil_from_array(arr, allow_alpha=True, allow_u16=True)
    buf = io.BytesIO()
    im.save(buf, format="PNG", compress_level=int(compress_level))
    return buf.getvalue()


def encode_webp(rgb: Any, quality: int = 85) -> bytes:
    """Encode RGB (or RGBA, alpha kept) as lossy WebP without metadata."""
    if not 1 <= int(quality) <= 100:
        raise ValueError("quality must be 1..100")
    im = _pil_from_array(rgb, allow_alpha=True)
    buf = io.BytesIO()
    im.save(buf, format="WEBP", quality=int(quality), method=4)
    return buf.getvalue()


def make_thumbnail(rgb: Any, max_side: int = 384) -> np.ndarray:
    """Downscale (``INTER_AREA``, aspect preserved, never upscaled) so the longest side is ≤ ``max_side``."""
    a = np.asarray(rgb)
    if a.ndim not in (2, 3) or a.shape[0] == 0 or a.shape[1] == 0:
        raise ValueError(f"expected an image array, got shape {a.shape}")
    if not isinstance(max_side, int) or max_side < 1:
        raise ValueError("max_side must be a positive integer")
    size = _target_size(a.shape[1], a.shape[0], max_side)
    if size == (a.shape[1], a.shape[0]):
        return a.copy()
    return _resize_area(np.ascontiguousarray(a), size)
