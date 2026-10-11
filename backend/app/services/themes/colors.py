"""Color helpers of the theme studio (OKLab distances, light/dark/pastel adjustments, palette roles)."""

from __future__ import annotations

from typing import Any

import numpy as np

from app.imaging.color import delta_e, hex_to_oklab, normalize_hex, oklab_to_hex

#: Two palette colors closer than this (OKLab ΔE) are treated as the same color (champagne #F7E7CE vs
#: #F3E5AB 0.044, rose red vs lucky red 0.050 are merged; blush vs pink 0.067 are not).
SAME_COLOR_DELTA = 0.05
#: A negated color ("tanpa emas") removes palette colors closer than this (antique gold 0.039, mustard
#: 0.024 from gold are removed; camel 0.089 and yellow 0.083 are not).
NEGATION_DELTA = 0.06


def safe_hex(value: Any) -> str | None:
    """``"#b3001b"`` → ``"#B3001B"``; ``None`` for anything invalid."""
    try:
        return normalize_hex(value)
    except (ValueError, TypeError):
        return None


def distance(a: str, b: str) -> float:
    """OKLab ΔE between two hex colors (``inf`` when either is invalid)."""
    ha, hb = safe_hex(a), safe_hex(b)
    if ha is None or hb is None:
        return float("inf")
    return float(delta_e(ha, hb))


def is_near(a: str, b: str, tolerance: float = SAME_COLOR_DELTA) -> bool:
    return distance(a, b) < tolerance


def adjust_hex(hex_color: str, mod: str) -> str:
    """Apply a modifier: ``light`` (lighter), ``dark`` (darker) or ``pastel`` (light + desaturated)."""
    value = safe_hex(hex_color)
    if value is None:
        return hex_color
    lab = np.array(hex_to_oklab(value), dtype=np.float64)
    if mod == "light":
        lab[0] = min(0.96, lab[0] + 0.12)
        lab[1:] *= 0.85
    elif mod == "dark":
        lab[0] = max(0.15, lab[0] - 0.15)
    elif mod == "pastel":
        lab[0] = max(lab[0], 0.86)
        lab[1:] *= 0.45
    else:
        return value
    return oklab_to_hex(lab)


def lightness(hex_color: str) -> float:
    value = safe_hex(hex_color)
    return float(hex_to_oklab(value)[0]) if value else 0.0


def chroma(hex_color: str) -> float:
    value = safe_hex(hex_color)
    if value is None:
        return 0.0
    lab = hex_to_oklab(value)
    return float((lab[1] ** 2 + lab[2] ** 2) ** 0.5)


__all__ = ["NEGATION_DELTA", "SAME_COLOR_DELTA", "adjust_hex", "chroma", "distance", "is_near", "lightness",
           "safe_hex"]
