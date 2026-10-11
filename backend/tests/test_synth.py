"""tests/synth.py — deterministic synthetic venues and decor items with ground truth (ARCHITECTURE §7)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest

import synth
from synth import ITEM_BACKGROUNDS, ITEM_KINDS, VENUE_LABELS, synth_item, synth_venue

ITEM_SIZE = 384  # small renders keep the suite fast; geometry is resolution independent


# ---------------------------------------------------------------------------------------------
# venues
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("variant", ["ballroom", "garden"])
def test_venue_is_deterministic_and_seed_dependent(variant: str) -> None:
    a_rgb, a_masks = synth_venue(480, 360, seed=3, variant=variant)
    b_rgb, b_masks = synth_venue(480, 360, seed=3, variant=variant)
    assert np.array_equal(a_rgb, b_rgb)
    assert a_masks.keys() == b_masks.keys() and all(np.array_equal(a_masks[k], b_masks[k]) for k in a_masks)
    c_rgb, _ = synth_venue(480, 360, seed=4, variant=variant)
    assert not np.array_equal(a_rgb, c_rgb)


def test_venue_returns_independent_copies() -> None:
    rgb, masks = synth_venue(320, 240, seed=0)
    rgb[:] = 0
    masks["floor"][:] = 0
    again, masks2 = synth_venue(320, 240, seed=0)
    assert again.any() and masks2["floor"].any()


@pytest.mark.parametrize(("variant", "seed"), [("ballroom", 0), ("ballroom", 5), ("garden", 1)])
def test_venue_masks_are_consistent(variant: str, seed: int) -> None:
    rgb, masks, info = synth_venue(640, 480, seed=seed, variant=variant, return_camera=True)
    assert rgb.shape == (480, 640, 3) and rgb.dtype == np.uint8
    assert set(masks) <= set(VENUE_LABELS)
    total = np.zeros((480, 640), np.int32)
    for label, m in masks.items():
        assert m.shape == (480, 640) and m.dtype == np.uint8, label
        assert set(np.unique(m)) <= {0, 255} and m.any(), label
        total += m > 0
    assert total.max() == 1  # mutually exclusive
    if variant == "ballroom":
        assert total.min() == 1  # every pixel of a closed room has a label
        assert {"ceiling", "wall", "floor", "carpet", "aisle", "stage", "backdrop", "pelaminan", "pillar", "window",
                "table", "chair"} <= set(masks)
    else:
        assert {"floor", "aisle", "stage", "backdrop", "table", "chair", "other"} <= set(masks)
        sky = total == 0
        assert sky[:20].all() and not sky[-20:].any()  # unlabeled sky at the top only
    cam = info["camera"]
    assert (cam.width, cam.height) == (640, 480) and cam.calibrated
    assert info["camera_dict"]["width"] == 640 and set(info["gt"]) >= {"aisle", "stage", "tables", "backdrop", "room"}
    assert info["depth_m"].shape == (480, 640) and info["depth_m"].dtype == np.float32
    # the floor is ground: depth of floor pixels matches the ground-plane model
    from app.imaging.geometry import ground_point

    ys, xs = np.nonzero(masks["aisle"])
    k = len(ys) // 2
    _, z = ground_point(xs[k] + 0.5, ys[k] + 0.5, cam)  # type: ignore[misc]
    assert z == pytest.approx(float(info["depth_m"][ys[k], xs[k]]), rel=1e-4)
    # instances carry their own masks inside the label masks
    for inst in info["instances"]["table"]:
        assert not (inst["mask"] & ~masks["table"]).any()
    assert 0.0 < info["visible_fraction"]["stage"] <= 1.0


def test_venue_roll_and_validation() -> None:
    rgb, masks, info = synth_venue(320, 240, seed=0, roll_deg=5.0, return_camera=True)
    assert info["camera"].roll_deg == 5.0 and rgb.shape == (240, 320, 3)
    flat, _ = synth_venue(320, 240, seed=0)
    assert not np.array_equal(rgb, flat)
    with pytest.raises(ValueError):
        synth_venue(32, 240)
    with pytest.raises(ValueError):
        synth_venue(320, 240, variant="beach")


def test_venue_fixture_matches_module(synth_venue: Any) -> None:
    rgb, masks = synth_venue(320, 240, seed=2)
    ref, ref_masks = synth.synth_venue(320, 240, seed=2)
    assert np.array_equal(rgb, ref) and masks.keys() == ref_masks.keys()


# ---------------------------------------------------------------------------------------------
# items
# ---------------------------------------------------------------------------------------------
def _holes(alpha: np.ndarray) -> int:
    """Background regions fully enclosed by the item (not connected to the image border)."""
    bg = (alpha == 0).astype(np.uint8)
    n, labels = cv2.connectedComponents(bg, connectivity=4)
    border = set(np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]])))
    return sum(1 for i in range(1, n) if i not in border and np.count_nonzero(labels == i) >= 20)


@pytest.mark.parametrize("kind", ITEM_KINDS)
@pytest.mark.parametrize("background", ITEM_BACKGROUNDS)
def test_item_shapes_alpha_and_info(kind: str, background: str) -> None:
    rgb, alpha, info = synth_item(kind, ITEM_SIZE, seed=0, background=background, return_info=True)
    assert rgb.shape == (ITEM_SIZE, ITEM_SIZE, 3) and rgb.dtype == np.uint8
    assert alpha.shape == (ITEM_SIZE, ITEM_SIZE) and alpha.dtype == np.uint8
    assert set(np.unique(alpha)) == {0, 255}
    cover = np.count_nonzero(alpha) / alpha.size
    assert 0.03 < cover < 0.6
    x, y, w, h = info["bbox_px"]
    assert x > 2 and y > 2 and x + w < ITEM_SIZE - 2 and y + h < ITEM_SIZE - 2  # never touches the border
    assert info["bbox"] == pytest.approx([x / ITEM_SIZE, y / ITEM_SIZE, w / ITEM_SIZE, h / ITEM_SIZE])
    assert info["kind"] == kind and info["background"] == background
    assert info["category"] == {"backdrop_panel": "backdrop"}.get(kind, kind)
    size = info["real_size"]
    assert size["width_m"] == pytest.approx(w / info["pixels_per_meter"], abs=0.01)
    assert all(c["hex"].startswith("#") and len(c["hex"]) == 7 for c in info["colors"])
    assert info["materials"] and info["style"]


@pytest.mark.parametrize("kind", ITEM_KINDS)
def test_item_is_deterministic_and_independent_of_background(kind: str) -> None:
    a_rgb, a_alpha = synth_item(kind, ITEM_SIZE, seed=1, background="plain")
    b_rgb, b_alpha = synth_item(kind, ITEM_SIZE, seed=1, background="plain")
    assert np.array_equal(a_rgb, b_rgb) and np.array_equal(a_alpha, b_alpha)
    c_rgb, c_alpha = synth_item(kind, ITEM_SIZE, seed=1, background="cluttered")
    assert np.array_equal(a_alpha, c_alpha)  # same item, other background
    inner = cv2.erode(a_alpha, np.ones((5, 5), np.uint8)) > 0
    assert np.abs(a_rgb[inner].astype(int) - c_rgb[inner].astype(int)).mean() < 12  # item pixels agree
    outer = cv2.dilate(a_alpha, np.ones((9, 9), np.uint8)) == 0
    assert np.abs(a_rgb[outer].astype(int) - c_rgb[outer].astype(int)).mean() > 15  # backgrounds differ
    d_rgb, d_alpha = synth_item(kind, ITEM_SIZE, seed=2, background="plain")
    assert not np.array_equal(a_alpha, d_alpha)


def test_item_real_sizes_are_plausible() -> None:
    ranges = {"arch": ((2.0, 3.4), (2.1, 3.1)), "flower_stand": ((0.4, 1.0), (1.1, 2.0)),
              "centerpiece": ((0.35, 1.0), (0.2, 0.6)), "backdrop_panel": ((0.9, 2.3), (1.8, 2.9)),
              "chair": ((0.35, 0.5), (0.85, 1.0))}
    for kind, ((w0, w1), (h0, h1)) in ranges.items():
        for seed in (0, 3):
            size = synth_item(kind, ITEM_SIZE, seed=seed, return_info=True)[2]["real_size"]
            assert w0 <= size["width_m"] <= w1, (kind, seed, size)
            assert h0 <= size["height_m"] <= h1, (kind, seed, size)
            assert size["depth_m"] > 0


def test_items_have_real_openings_and_thin_parts() -> None:
    _, arch, info = synth_item("arch", ITEM_SIZE, seed=0, return_info=True)
    assert info["has_hole"]
    x, y, w, h = info["bbox_px"]
    assert arch[y + h // 2, x + w // 2] == 0  # the passage under the arch is see-through
    mid = (arch[y + h // 2, x : x + w] > 0).astype(np.int8)
    assert np.count_nonzero(np.diff(mid) == 1) + mid[0] >= 2  # left and right side are separate at mid-height
    top = arch[y : y + h // 3, x + w // 2]
    assert top.any()  # … and joined over the top
    _, chair, info = synth_item("chair", ITEM_SIZE, seed=0, return_info=True)
    assert _holes(chair) >= 6  # gaps between spindles and under the seat
    _, stand, info = synth_item("flower_stand", ITEM_SIZE, seed=0, return_info=True)
    x, y, w, h = info["bbox_px"]
    stem_rows = stand[y + int(h * 0.62) : y + int(h * 0.8)]
    widths = (stem_rows > 0).sum(axis=1)
    assert widths.max() <= 10 and widths.min() >= 1  # a thin, continuous stem
    _, panel, info = synth_item("backdrop_panel", ITEM_SIZE, seed=1, return_info=True)
    assert info["style"] == "moongate backdrop panel" and info["has_hole"] and _holes(panel) >= 1


def test_cluttered_backgrounds_are_harder() -> None:
    def background_texture(rgb: np.ndarray, alpha: np.ndarray) -> float:
        lap = cv2.Laplacian(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float64), cv2.CV_64F)
        bg = cv2.dilate(alpha, np.ones((7, 7), np.uint8)) == 0
        return float(np.abs(lap[bg]).mean())

    for kind in ITEM_KINDS:
        plain = background_texture(*synth_item(kind, ITEM_SIZE, seed=0, background="plain"))
        cluttered = background_texture(*synth_item(kind, ITEM_SIZE, seed=0, background="cluttered"))
        assert cluttered > plain * 1.3, kind


def test_alpha_matches_rendered_edges() -> None:
    """Pixels just outside the alpha show the background, just inside show the item (pixel-accurate)."""
    rgb_a, alpha = synth_item("chair", ITEM_SIZE, seed=0, background="plain")
    rgb_b, _ = synth_item("chair", ITEM_SIZE, seed=0, background="gradient")
    diff = np.abs(rgb_a.astype(int) - rgb_b.astype(int)).sum(axis=2)
    inside = cv2.erode(alpha, np.ones((3, 3), np.uint8)) > 0
    outside = cv2.dilate(alpha, np.ones((3, 3), np.uint8)) == 0
    assert np.median(diff[inside]) < np.median(diff[outside])


def test_item_size_argument_and_validation() -> None:
    rgb, alpha = synth_item("chair", (320, 200), seed=0)
    assert rgb.shape == (200, 320, 3) and alpha.shape == (200, 320)
    with pytest.raises(ValueError):
        synth_item("sofa")
    with pytest.raises(ValueError):
        synth_item("chair", background="beach")
    with pytest.raises(ValueError):
        synth_item("chair", 32)


def test_item_fixture(synth_item: Any) -> None:
    rgb, alpha = synth_item("centerpiece", size=ITEM_SIZE)
    assert rgb.shape == (ITEM_SIZE, ITEM_SIZE, 3) and alpha.any()


# ---------------------------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------------------------
def test_cli_writes_samples(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "samples & more"
    assert synth.main([str(out), "--seeds", "1", "--size", "160", "120", "--item-size", "128"]) == 0
    files = {p.name for p in out.iterdir()}
    assert {"venue_ballroom_0.png", "venue_ballroom_0_masks.png", "venue_garden_0.png"} <= files
    for kind in ITEM_KINDS:
        for background in ITEM_BACKGROUNDS:
            assert f"item_{kind}_0_{background}.png" in files and f"item_{kind}_0_{background}_alpha.png" in files
    preview = cv2.imdecode(np.fromfile(str(out / "item_chair_0_plain_alpha.png"), np.uint8), cv2.IMREAD_COLOR)
    assert preview.shape == (128, 256, 3)  # cut-out on a checkerboard next to the matte
    assert "wrote samples" in capsys.readouterr().out
