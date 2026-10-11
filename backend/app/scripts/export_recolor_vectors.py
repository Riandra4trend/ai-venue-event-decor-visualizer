"""Export cross-language recolor test vectors: ``python -m app.scripts.export_recolor_vectors [out] [--check]``.

Writes ``frontend/src/lib/recolor/__fixtures__/vectors.json`` (default): small images with masks, targets,
strengths and detail factors, plus the exact uint8 output of the canonical ``app.imaging.recolor``
(``recolor`` for one layer, ``recolor_many`` for several). ``frontend/src/lib/recolor/vectors.test.ts``
runs the frontend CPU recolor on every vector and requires a max abs difference ≤ 2/255 (ARCHITECTURE
§2.12); ``backend/tests/test_contract_foundation.py`` checks that the committed file is current.

Coverage: random / gradient / extreme (black, white, primaries, secondaries, near-black/white) / flat /
dark / bright images; binary, feathered, soft-disc, speckle, full, empty and sub-threshold masks (the
0.5 threshold is probed with 127 vs 128); black, white, saturated and mid-tone targets; strengths 0..1
(and out-of-range values, which are clamped); detail 0, 0.5, 1, 1.6; multi-layer overlaps; RGBA input
whose alpha must pass through unchanged.

``--check`` exits with code 1 (and writes nothing) when the file is missing or out of date.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import numpy as np

from app.core.config import REPO_DIR
from app.imaging.color import hex_to_oklab
from app.imaging.recolor import oklab_lightness_u8, recolor, recolor_many

DEFAULT_OUT = REPO_DIR / "frontend" / "src" / "lib" / "recolor" / "__fixtures__" / "vectors.json"
W, H = 16, 12


# ---------------------------------------------------------------------------------------------
# images
# ---------------------------------------------------------------------------------------------
def _images() -> dict[str, np.ndarray]:
    rng = np.random.default_rng(20261005)
    yy, xx = np.mgrid[0:H, 0:W]
    random_img = rng.integers(0, 256, size=(H, W, 3), dtype=np.uint8)
    gradient = np.stack(
        [xx * 255 // (W - 1), yy * 255 // (H - 1), (xx + yy) * 255 // (W + H - 2)], axis=-1
    ).astype(np.uint8)
    extremes = rng.integers(0, 256, size=(H, W, 3), dtype=np.uint8)
    specials = [
        (0, 0, 0), (255, 255, 255), (255, 0, 0), (0, 255, 0), (0, 0, 255), (0, 255, 255), (255, 0, 255),
        (255, 255, 0), (128, 128, 128), (1, 1, 1), (254, 254, 254), (179, 0, 27), (212, 175, 55),
        (10, 10, 10), (245, 245, 245), (0, 0, 1),
    ]
    for i, color in enumerate(specials):
        extremes[i // W * 2, i % W] = color  # rows 0 and 2
        extremes[H - 1 - (i // W) * 2, (W - 1 - i) % W] = color  # mirrored at the bottom
    flat = np.zeros((H, W, 3), dtype=np.uint8)
    flat[...] = (139, 90, 43)
    dark = rng.integers(0, 41, size=(H, W, 3), dtype=np.uint8)
    bright = rng.integers(215, 256, size=(H, W, 3), dtype=np.uint8)
    return {
        "random": random_img,
        "gradient": gradient,
        "extremes": extremes,
        "flat": flat,
        "dark": dark,
        "bright": bright,
    }


# ---------------------------------------------------------------------------------------------
# masks
# ---------------------------------------------------------------------------------------------
def _masks() -> dict[str, np.ndarray]:
    rng = np.random.default_rng(7)
    yy, xx = np.mgrid[0:H, 0:W]
    rect = np.zeros((H, W), dtype=np.uint8)
    rect[2:9, 3:12] = 255
    feather_h = np.clip(np.round(xx / (W - 1) * 255), 0, 255).astype(np.uint8)
    dist = np.sqrt((xx - 7.5) ** 2 + (yy - 5.5) ** 2)
    disc = np.clip(np.round((6.0 - dist) / 4.0 * 255), 0, 255).astype(np.uint8)
    speckle = (rng.random((H, W)) > 0.5).astype(np.uint8) * 255
    full = np.full((H, W), 255, dtype=np.uint8)
    empty = np.zeros((H, W), dtype=np.uint8)
    faint = np.clip(np.round(xx / (W - 1) * 127), 0, 127).astype(np.uint8)  # feathered, but never ≥ 0.5
    threshold = np.where((xx + yy) % 2 == 0, 127, 128).astype(np.uint8)  # only the 128s are "selected"
    threshold[:, :4] = 0
    band = np.zeros((H, W), dtype=np.uint8)
    band[5:12, :] = np.clip(np.round((yy[5:12, :] - 4) / 7 * 255), 0, 255).astype(np.uint8)
    return {
        "rect": rect,
        "feather_h": feather_h,
        "disc": disc,
        "speckle": speckle,
        "full": full,
        "empty": empty,
        "faint": faint,
        "threshold": threshold,
        "band": band,
    }


#: (name, image, [(mask, hex, strength), ...], detail, with_alpha)
_CASES: list[tuple[str, str, list[tuple[str, str, float]], float, bool]] = [
    ("random/rect → brand red", "random", [("rect", "#B3001B", 1.0)], 1.0, False),
    ("gradient/feather → gold", "gradient", [("feather_h", "#D4AF37", 1.0)], 1.0, False),
    ("extremes/full → black", "extremes", [("full", "#000000", 1.0)], 1.0, False),
    ("extremes/full → white", "extremes", [("full", "#FFFFFF", 1.0)], 1.0, False),
    ("extremes/disc → pure red (gamut clip)", "extremes", [("disc", "#FF0000", 1.0)], 1.0, False),
    ("extremes/speckle → pure blue, detail 1.6", "extremes", [("speckle", "#0000FF", 1.0)], 1.6, False),
    ("random/full → cyan, detail 0 (flat)", "random", [("full", "#00FFFF", 1.0)], 0.0, False),
    ("dark/full → ivory", "dark", [("full", "#FFFFF0", 1.0)], 1.0, False),
    ("bright/full → navy", "bright", [("full", "#1A237E", 1.0)], 1.0, False),
    ("flat/rect → magenta, half strength", "flat", [("rect", "#FF00FF", 0.5)], 1.0, False),
    ("gradient/disc → green, strength 0.25, detail 0.5", "gradient", [("disc", "#00FF00", 0.25)], 0.5, False),
    ("random/band → yellow, strength 0.75", "random", [("band", "#FFFF00", 0.75)], 1.0, False),
    ("random/threshold 127 vs 128 → gray", "random", [("threshold", "#808080", 1.0)], 1.0, False),
    ("random/faint (no pixel ≥ 0.5) → no-op", "random", [("faint", "#B3001B", 1.0)], 1.0, False),
    ("random/empty → no-op", "random", [("empty", "#2E7D32", 1.0)], 1.0, False),
    ("random/rect strength 0 → no-op", "random", [("rect", "#2E7D32", 0.0)], 1.0, False),
    ("random/rect strength 1.5 → clamped to 1", "random", [("rect", "#F4C2C2", 1.5)], 1.0, False),
    ("random/rect strength -0.3 → clamped to 0", "random", [("rect", "#F4C2C2", -0.3)], 1.0, False),
    ("rgba random/disc → blush (alpha passes through)", "random", [("disc", "#F4C2C2", 1.0)], 1.0, True),
    (
        "recolor_many: overlapping rect + disc + band",
        "random",
        [("rect", "#B3001B", 1.0), ("disc", "#2E7D32", 0.6), ("band", "#D4AF37", 0.8)],
        1.0,
        False,
    ),
    (
        "recolor_many: extremes, full black then feathered white, detail 0.5",
        "extremes",
        [("full", "#000000", 0.7), ("feather_h", "#FFFFFF", 1.0)],
        0.5,
        False,
    ),
    (
        "recolor_many: no-op layer between two layers",
        "gradient",
        [("speckle", "#0000FF", 1.0), ("faint", "#FF0000", 1.0), ("rect", "#FFFF00", 0.4)],
        1.0,
        False,
    ),
]


def build_vectors() -> dict[str, Any]:
    """Every vector with its expected backend output (deterministic)."""
    images = _images()
    masks = _masks()
    alpha = np.clip(np.round(np.linspace(0, 255, W * H)), 0, 255).astype(np.uint8).reshape(H, W)
    vectors: list[dict[str, Any]] = []
    targets: set[str] = set()
    for name, image_name, layers, detail, with_alpha in _CASES:
        rgb = images[image_name]
        src = np.dstack([rgb, alpha]) if with_alpha else rgb
        items = [(masks[m], hexc, strength) for m, hexc, strength in layers]
        out = recolor(src, *items[0], detail=detail) if len(items) == 1 else recolor_many(src, items, detail=detail)
        lightness = oklab_lightness_u8(rgb)
        lmeans: list[float | None] = []
        for mask_name, hexc, _ in layers:
            sel = masks[mask_name] >= 128
            lmeans.append(round(float(lightness[sel].mean(dtype=np.float64)), 7) if sel.any() else None)
            targets.add(hexc)
        vectors.append(
            {
                "name": name,
                "width": W,
                "height": H,
                "rgb": rgb.reshape(-1).tolist(),
                "alpha": alpha.reshape(-1).tolist() if with_alpha else None,
                "detail": detail,
                "layers": [
                    {"mask": masks[m].reshape(-1).tolist(), "hex": hexc, "strength": strength}
                    for m, hexc, strength in layers
                ],
                "lmeans": lmeans,
                "expected": out[..., :3].reshape(-1).tolist(),
            }
        )
    return {
        "_comment": (
            "Generated by backend/app/scripts/export_recolor_vectors.py from app/imaging/recolor.py "
            "(canonical formula, ARCHITECTURE §2.12). Do not edit; re-run the script."
        ),
        "tolerance": 2,
        "targets": {h: [round(float(v), 9) for v in hex_to_oklab(h)] for h in sorted(targets)},
        "vectors": vectors,
    }


def render(data: dict[str, Any]) -> str:
    """Compact, stable text form: one vector per line."""
    head = {k: v for k, v in data.items() if k != "vectors"}
    lines = ["{"]
    for key, value in head.items():
        lines.append(f"  {json.dumps(key)}: {json.dumps(value, ensure_ascii=False, separators=(',', ':'))},")
    lines.append('  "vectors": [')
    body = [
        "    " + json.dumps(v, ensure_ascii=False, separators=(",", ":")) for v in data["vectors"]
    ]
    lines.append(",\n".join(body))
    lines.append("  ]")
    lines.append("}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export recolor test vectors for the frontend parity test")
    parser.add_argument("out", nargs="?", default=str(DEFAULT_OUT), help="output file")
    parser.add_argument("--check", action="store_true", help="only verify that the file is up to date")
    args = parser.parse_args(argv)

    out = Path(args.out)
    text = render(build_vectors())
    if args.check:
        current = out.read_text(encoding="utf-8") if out.is_file() else None
        if current != text:
            print(f"{out} is out of date; run: python -m app.scripts.export_recolor_vectors", file=sys.stderr)
            return 1
        print(f"{out} is up to date")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, out)
    print(f"wrote {out} ({len(_CASES)} vectors)")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
