"""Color utilities (ARCHITECTURE §2.12): hex parsing, sRGB transfer, OKLab, palettes, color names.

Conventions
-----------
* All array functions are vectorized NumPy and accept any shape ``(..., 3)``; channel values are floats
  in ``0..1`` (integer arrays are converted to float *without* rescaling — pass ``rgb / 255``).
* ``rgb_to_oklab`` / ``oklab_to_rgb`` work on **linear** sRGB (Björn Ottosson's
  ``linear_srgb_to_oklab``), exactly as used by the canonical recolor formula
  ``lab = oklab(linear(rgb / 255))``. Use :func:`srgb_to_oklab` / :func:`oklab_to_srgb` for
  gamma-encoded (display) sRGB.
* ``float32`` inputs stay ``float32`` (fast path for images); everything else is computed in ``float64``.
* Inputs are never mutated.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from functools import lru_cache
from typing import Any

import numpy as np

__all__ = [
    "NAMED_COLORS",
    "color_name",
    "delta_e",
    "extract_palette",
    "hex_to_oklab",
    "hex_to_rgb",
    "is_hex",
    "linear_to_srgb",
    "normalize_hex",
    "oklab_to_hex",
    "oklab_to_rgb",
    "oklab_to_srgb",
    "palette_names",
    "rgb_to_hex",
    "rgb_to_oklab",
    "srgb_to_linear",
    "srgb_to_oklab",
]

_HEX_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")

# Björn Ottosson's OKLab matrices (https://bottosson.github.io/posts/oklab/), copied verbatim from the
# architecture contract so the backend and the frontend (src/lib/recolor) share bit-identical constants.
_M1 = np.array(
    [
        [0.4122214708, 0.5363325363, 0.0514459929],
        [0.2119034982, 0.6806995451, 0.1073969566],
        [0.0883024619, 0.2817188376, 0.6299787005],
    ],
    dtype=np.float64,
)
_M2 = np.array(
    [
        [0.2104542553, 0.7936177850, -0.0040720468],
        [1.9779984951, -2.4285922050, 0.4505937099],
        [0.0259040371, 0.7827717662, -0.8086757660],
    ],
    dtype=np.float64,
)
_M2_INV = np.array(
    [
        [1.0, 0.3963377774, 0.2158037573],
        [1.0, -0.1055613458, -0.0638541728],
        [1.0, -0.0894841775, -1.2914855480],
    ],
    dtype=np.float64,
)
_M1_INV = np.array(
    [
        [4.0767416621, -3.3077115913, 0.2309699292],
        [-1.2684380046, 2.6097574011, -0.3413193965],
        [-0.0041960863, -0.7034186147, 1.7076147010],
    ],
    dtype=np.float64,
)


# ---------------------------------------------------------------------------------------------
# hex helpers
# ---------------------------------------------------------------------------------------------
def is_hex(s: Any) -> bool:
    """True for ``"#RGB"`` or ``"#RRGGBB"`` (case-insensitive, leading ``#`` required)."""
    return isinstance(s, str) and bool(_HEX_RE.match(s.strip()))


def normalize_hex(s: Any) -> str:
    """Return the canonical ``"#RRGGBB"`` (upper-case) form of a hex color.

    Accepts ``"#RGB"``, ``"#RRGGBB"`` and, leniently, the same without ``#``.
    :raises ValueError: for anything else.
    """
    if not isinstance(s, str):
        raise ValueError(f"hex color must be a string, got {type(s).__name__}")
    text = s.strip()
    if not text.startswith("#"):
        text = "#" + text
    if not _HEX_RE.match(text):
        raise ValueError(f"invalid hex color {s!r}")
    digits = text[1:]
    if len(digits) == 3:
        digits = "".join(c * 2 for c in digits)
    return "#" + digits.upper()


def hex_to_rgb(s: str) -> tuple[int, int, int]:
    """``"#B3001B"`` → ``(179, 0, 27)``. :raises ValueError: on invalid input."""
    digits = normalize_hex(s)[1:]
    return int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16)


def rgb_to_hex(rgb: Sequence[float] | np.ndarray) -> str:
    """``(179, 0, 27)`` → ``"#B3001B"``. Values are 0..255 (floats are rounded, out-of-range clamped)."""
    arr = np.asarray(rgb, dtype=np.float64).reshape(-1)
    if arr.size != 3 or not np.all(np.isfinite(arr)):
        raise ValueError(f"expected 3 finite channel values, got {rgb!r}")
    vals = np.clip(np.floor(arr + 0.5), 0, 255).astype(int)
    return "#{:02X}{:02X}{:02X}".format(*vals)


# ---------------------------------------------------------------------------------------------
# transfer functions & OKLab
# ---------------------------------------------------------------------------------------------
def _as_float(arr: Any) -> np.ndarray:
    a = np.asarray(arr)
    if a.dtype == np.float32 or a.dtype == np.float64:
        return a
    return a.astype(np.float64)


def _check_last3(a: np.ndarray, name: str) -> None:
    if a.ndim == 0 or a.shape[-1] != 3:
        raise ValueError(f"{name}: expected an array with last dimension 3, got shape {a.shape}")


def srgb_to_linear(arr: Any) -> np.ndarray:
    """sRGB (gamma-encoded, 0..1) → linear light. Vectorized; any shape."""
    c = _as_float(arr)
    hi = ((np.maximum(c, 0.04045) + 0.055) / 1.055) ** c.dtype.type(2.4)
    return np.where(c <= 0.04045, c / 12.92, hi)


def linear_to_srgb(arr: Any) -> np.ndarray:
    """Linear light (0..1) → sRGB gamma-encoded. Vectorized; any shape (not clamped)."""
    c = _as_float(arr)
    hi = 1.055 * np.maximum(c, 0.0031308) ** c.dtype.type(1.0 / 2.4) - 0.055
    return np.where(c <= 0.0031308, 12.92 * c, hi)


def rgb_to_oklab(arr: Any) -> np.ndarray:
    """**Linear** sRGB ``(..., 3)`` → OKLab ``(..., 3)`` (L in 0..1)."""
    c = _as_float(arr)
    _check_last3(c, "rgb_to_oklab")
    dt = c.dtype
    lms = c @ _M1.T.astype(dt)
    lms_ = np.cbrt(lms)
    return lms_ @ _M2.T.astype(dt)


def oklab_to_rgb(arr: Any) -> np.ndarray:
    """OKLab ``(..., 3)`` → **linear** sRGB ``(..., 3)`` (not clamped; may be out of gamut)."""
    lab = _as_float(arr)
    _check_last3(lab, "oklab_to_rgb")
    dt = lab.dtype
    lms_ = lab @ _M2_INV.T.astype(dt)
    lms = lms_ * lms_ * lms_
    return lms @ _M1_INV.T.astype(dt)


def srgb_to_oklab(arr: Any) -> np.ndarray:
    """Gamma-encoded sRGB (0..1) → OKLab."""
    return rgb_to_oklab(srgb_to_linear(arr))


def oklab_to_srgb(arr: Any) -> np.ndarray:
    """OKLab → gamma-encoded sRGB, clamped to 0..1 in linear light first (gamut clip)."""
    lin = np.clip(oklab_to_rgb(arr), 0.0, 1.0)
    return np.clip(linear_to_srgb(lin), 0.0, 1.0)


def hex_to_oklab(s: str) -> np.ndarray:
    """Hex color → OKLab vector (float64, shape (3,))."""
    rgb = np.asarray(hex_to_rgb(s), dtype=np.float64) / 255.0
    return srgb_to_oklab(rgb)


def oklab_to_hex(lab: Sequence[float] | np.ndarray) -> str:
    """OKLab vector → hex (gamut-clipped)."""
    return rgb_to_hex(oklab_to_srgb(np.asarray(lab, dtype=np.float64).reshape(3)) * 255.0)


def delta_e(a: Any, b: Any) -> float:
    """Euclidean OKLab distance between two colors (hex strings or OKLab vectors). ~0.02 ≈ just noticeable."""
    la = hex_to_oklab(a) if isinstance(a, str) else np.asarray(a, dtype=np.float64).reshape(3)
    lb = hex_to_oklab(b) if isinstance(b, str) else np.asarray(b, dtype=np.float64).reshape(3)
    return float(np.linalg.norm(la - lb))


# ---------------------------------------------------------------------------------------------
# palette extraction (weighted k-means in OKLab)
# ---------------------------------------------------------------------------------------------
def _select_pixels(rgb: Any, mask: Any) -> np.ndarray:
    img = np.asarray(rgb)
    if img.ndim != 3 or img.shape[2] not in (3, 4):
        raise ValueError(f"extract_palette: expected HxWx3 (or HxWx4) image, got shape {img.shape}")
    if img.dtype != np.uint8:
        if np.issubdtype(img.dtype, np.floating):
            img = np.clip(np.nan_to_num(img) * (255.0 if float(np.nanmax(img, initial=0)) <= 1.0 else 1.0), 0, 255)
            img = np.floor(img + 0.5).astype(np.uint8)
        else:
            img = np.clip(img, 0, 255).astype(np.uint8)
    h, w = img.shape[:2]
    sel = np.ones((h, w), dtype=bool)
    if img.shape[2] == 4:
        sel &= img[..., 3] >= 128  # ignore transparent pixels of cut-outs
    if mask is not None:
        m = np.asarray(mask)
        if m.ndim == 3 and m.shape[2] == 1:
            m = m[..., 0]
        if m.shape != (h, w):
            raise ValueError(f"extract_palette: mask shape {m.shape} does not match image {(h, w)}")
        if m.dtype == bool:
            sel &= m
        elif np.issubdtype(m.dtype, np.floating):
            sel &= np.nan_to_num(m) >= (0.5 if float(np.nanmax(m, initial=0)) <= 1.0 else 127.5)
        else:
            sel &= m > 127
    return img[..., :3][sel]


def _kmeans_weighted(points: np.ndarray, weights: np.ndarray, k: int, rng: np.random.Generator,
                     iters: int = 40) -> tuple[np.ndarray, np.ndarray]:
    """Deterministic weighted Lloyd k-means with k-means++ seeding. Returns (centers, labels)."""
    n = points.shape[0]
    centers = np.empty((k, points.shape[1]), dtype=np.float64)
    # k-means++: first center = heaviest point (deterministic), then D²-weighted sampling.
    first = int(np.argmax(weights))
    centers[0] = points[first]
    d2 = np.sum((points - centers[0]) ** 2, axis=1)
    for i in range(1, k):
        prob = d2 * weights
        total = prob.sum()
        if total <= 0:
            centers[i:] = centers[0]
            break
        idx = int(rng.choice(n, p=prob / total))
        centers[i] = points[idx]
        d2 = np.minimum(d2, np.sum((points - centers[i]) ** 2, axis=1))
    labels = np.zeros(n, dtype=np.int64)
    for _ in range(iters):
        dists = np.sum((points[:, None, :] - centers[None, :, :]) ** 2, axis=2)
        labels = np.argmin(dists, axis=1)
        new = centers.copy()
        for j in range(k):
            sel = labels == j
            wsum = weights[sel].sum()
            if wsum > 0:
                new[j] = (points[sel] * weights[sel, None]).sum(axis=0) / wsum
        shift = float(np.max(np.abs(new - centers)))
        centers = new
        if shift < 1e-6:
            break
    return centers, labels


def extract_palette(
    rgb: Any,
    k: int = 5,
    mask: Any = None,
    *,
    max_samples: int = 20000,
    seed: int = 0,
    merge_delta: float = 0.03,
) -> list[dict[str, Any]]:
    """Dominant colors of an image (or of the masked region) via k-means in OKLab.

    :param rgb: ``HxWx3`` uint8 image (``HxWx4`` RGBA: transparent pixels are ignored).
    :param k: number of clusters (1..16). Fewer colors are returned when the region has fewer
        distinct colors or near-identical clusters are merged (OKLab distance < ``merge_delta``).
    :param mask: optional ``HxW`` mask (uint8 0/255, bool or float 0..1) selecting the pixels to use.
    :returns: ``[{"hex": "#RRGGBB", "fraction": 0.42}, ...]`` sorted by fraction (descending);
        fractions sum to ~1. Empty list when no pixel is selected. Deterministic for a given ``seed``.
    """
    if not isinstance(k, (int, np.integer)) or isinstance(k, bool) or not 1 <= int(k) <= 16:
        raise ValueError("k must be an integer between 1 and 16")
    k = int(k)
    pixels = _select_pixels(rgb, mask)
    n = pixels.shape[0]
    if n == 0:
        return []
    rng = np.random.default_rng(seed)
    if n > max_samples:
        idx = rng.choice(n, size=max_samples, replace=False)
        idx.sort()
        pixels = pixels[idx]
    # Collapse identical colors so k-means runs on (color, count) pairs: exact and fast.
    packed = (pixels[:, 0].astype(np.int64) << 16) | (pixels[:, 1].astype(np.int64) << 8) | pixels[:, 2]
    uniq, counts = np.unique(packed, return_counts=True)
    colors = np.stack([(uniq >> 16) & 255, (uniq >> 8) & 255, uniq & 255], axis=1).astype(np.float64)
    lab = srgb_to_oklab(colors / 255.0)
    weights = counts.astype(np.float64)
    kk = min(k, lab.shape[0])
    centers, labels = _kmeans_weighted(lab, weights, kk, rng)
    mass = np.array([weights[labels == j].sum() for j in range(kk)], dtype=np.float64)
    # Merge near-duplicate clusters (largest absorbs smaller ones).
    clusters = [(centers[j], mass[j]) for j in range(kk) if mass[j] > 0]
    clusters.sort(key=lambda c: -c[1])
    merged: list[list[Any]] = []
    for center, m in clusters:
        for target in merged:
            if np.linalg.norm(target[0] - center) < merge_delta:
                total = target[1] + m
                target[0] = (target[0] * target[1] + center * m) / total
                target[1] = total
                break
        else:
            merged.append([center.copy(), m])
    total_mass = sum(m for _, m in merged)
    merged.sort(key=lambda c: -c[1])
    return [
        {"hex": oklab_to_hex(center), "fraction": round(float(m / total_mass), 4)}
        for center, m in merged
    ]


# ---------------------------------------------------------------------------------------------
# color names (EN + ID)
# ---------------------------------------------------------------------------------------------
#: (hex, English name, Indonesian name) — decor-oriented vocabulary.
NAMED_COLORS: tuple[tuple[str, str, str], ...] = (
    ("#FFFFFF", "white", "putih"),
    ("#FFFFF0", "ivory", "gading"),
    ("#FFFDD0", "cream", "krem"),
    ("#F5F5DC", "beige", "beige"),
    ("#FAF0E6", "linen", "linen"),
    ("#F7E7CE", "champagne", "sampanye"),
    ("#D4AF37", "gold", "emas"),
    ("#FFD700", "bright gold", "kuning emas"),
    ("#B76E79", "rose gold", "rose gold"),
    ("#C0C0C0", "silver", "perak"),
    ("#D3D3D3", "light gray", "abu-abu muda"),
    ("#808080", "gray", "abu-abu"),
    ("#36454F", "charcoal", "abu-abu arang"),
    ("#000000", "black", "hitam"),
    ("#FF0000", "red", "merah"),
    ("#B3001B", "rose red", "merah mawar"),
    ("#DC143C", "crimson", "merah tua"),
    ("#800000", "maroon", "merah marun"),
    ("#800020", "burgundy", "burgundi"),
    ("#FFC0CB", "pink", "merah muda"),
    ("#F4C2C2", "baby pink", "merah muda pucat"),
    ("#DCAE96", "dusty pink", "merah muda kusam"),
    ("#FF69B4", "hot pink", "pink terang"),
    ("#FF00FF", "magenta", "magenta"),
    ("#800080", "purple", "ungu"),
    ("#E6E6FA", "lavender", "lavender"),
    ("#C8A2C8", "lilac", "ungu muda"),
    ("#8F00FF", "violet", "violet"),
    ("#000080", "navy", "biru dongker"),
    ("#0000FF", "blue", "biru"),
    ("#4169E1", "royal blue", "biru royal"),
    ("#87CEEB", "sky blue", "biru langit"),
    ("#ADD8E6", "light blue", "biru muda"),
    ("#40E0D0", "turquoise", "toska"),
    ("#008080", "teal", "hijau kebiruan"),
    ("#98FF98", "mint", "hijau mint"),
    ("#9CAF88", "sage", "hijau sage"),
    ("#90EE90", "light green", "hijau muda"),
    ("#008000", "green", "hijau"),
    ("#50C878", "emerald", "hijau zamrud"),
    ("#808000", "olive", "hijau zaitun"),
    ("#228B22", "forest green", "hijau hutan"),
    ("#013220", "dark green", "hijau tua"),
    ("#FFFF00", "yellow", "kuning"),
    ("#E1AD01", "mustard", "kuning mustard"),
    ("#FFA500", "orange", "oranye"),
    ("#FFDAB9", "peach", "persik"),
    ("#FBCEB1", "apricot", "aprikot"),
    ("#FF7F50", "coral", "koral"),
    ("#E2725B", "terracotta", "terakota"),
    ("#A52A2A", "brown", "cokelat"),
    ("#7B3F00", "chocolate", "cokelat tua"),
    ("#D2B48C", "tan", "cokelat muda"),
    ("#C19A6B", "camel", "cokelat camel"),
    ("#B87333", "copper", "tembaga"),
    ("#CD7F32", "bronze", "perunggu"),
    ("#E3BC9A", "nude", "nude"),
    ("#483C32", "taupe", "taupe"),
)


@lru_cache(maxsize=1)
def _named_lab() -> np.ndarray:
    return np.stack([hex_to_oklab(h) for h, _, _ in NAMED_COLORS])


def color_name(hex_color: str, locale: str = "en") -> str:
    """Nearest named color (OKLab distance) in ``locale`` (``"id"`` → Indonesian, anything else → English).

    ``color_name("#B3001B", "id")`` → ``"merah mawar"``. :raises ValueError: for an invalid hex.
    """
    lab = hex_to_oklab(hex_color)
    idx = int(np.argmin(np.sum((_named_lab() - lab) ** 2, axis=1)))
    _, en, id_ = NAMED_COLORS[idx]
    loc = (locale or "en").strip().lower().replace("_", "-").split("-", 1)[0]
    return id_ if loc in ("id", "in", "ind") else en


def palette_names(hexes: Iterable[str], locale: str = "en") -> list[str]:
    """Convenience: :func:`color_name` for each hex."""
    return [color_name(h, locale) for h in hexes]
