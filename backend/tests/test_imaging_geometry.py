"""app.imaging.geometry — single-view ground-plane camera model (ARCHITECTURE §2.12, DV-FR-12)."""

from __future__ import annotations

import math

import cv2
import numpy as np
import pytest

from app.ai.base import CameraModel
from app.imaging.geometry import (
    calibrate_from_floor_distance,
    calibrate_from_vertical,
    camera_from_exif,
    ground_area_m2,
    ground_point,
    object_pixel_height,
    pixels_per_meter_at,
    project_ground,
    project_point,
    unroll,
    zone_size,
)


def _cam(**kw: float) -> CameraModel:
    base = {"width": 1600, "height": 1200, "f35_mm": 26.0, "horizon_v": 0.45, "camera_height_m": 1.55}
    base.update(kw)
    return CameraModel(**base)  # type: ignore[arg-type]


def _rel(a: float, b: float) -> float:
    return abs(a - b) / abs(b)


# ---------------------------------------------------------------------------------------------
# camera model basics
# ---------------------------------------------------------------------------------------------
def test_camera_model_derived_values_and_validation() -> None:
    cam = _cam()
    assert cam.focal_px == pytest.approx(1600 * 26 / 36)
    assert cam.cx == 800 and cam.cy == 600 and cam.horizon_px == pytest.approx(540)
    assert cam.to_dict() == {"f35_mm": 26.0, "horizon_v": 0.45, "camera_height_m": 1.55, "roll_deg": 0.0,
                             "calibrated": False, "source": "default"}
    assert cam.scaled_to(800, 600).focal_px == pytest.approx(cam.focal_px / 2)
    assert cam.scaled_to(1600, 1200) is cam
    with pytest.raises(ValueError):
        cam.scaled_to(1600, 900)  # different aspect ratio
    for bad in ({"width": 0}, {"f35_mm": 0.5}, {"horizon_v": 3.0}, {"camera_height_m": 0.0}, {"roll_deg": 120.0},
                {"f35_mm": float("nan")}):
        with pytest.raises(ValueError):
            _cam(**bad)  # type: ignore[arg-type]
    restored = CameraModel.from_dict({"f35_mm": "28", "horizon_v": None, "camera_height_m": "junk", "roll_deg": 500,
                                      "calibrated": True, "source": "user"}, 1600, 1200)
    assert restored.f35_mm == 28.0 and restored.horizon_v == 0.5 and restored.camera_height_m == 1.5
    assert restored.roll_deg == 0.0 and restored.calibrated is True and restored.source == "user"
    assert CameraModel.from_dict(None, 10, 10).source == "default"


@pytest.mark.parametrize("roll", [0.0, 4.0, -7.5])
def test_unroll_inverts_roll(roll: float) -> None:
    cam = _cam(roll_deg=roll)
    rng = np.random.default_rng(1)
    u, v = rng.uniform(0, 1600, 50), rng.uniform(0, 1200, 50)
    uu, vv = unroll(u, v, cam)
    from app.imaging.geometry import _reroll

    ru, rv = _reroll(uu, vv, cam)
    assert np.allclose(ru, u) and np.allclose(rv, v)


# ---------------------------------------------------------------------------------------------
# projection ↔ ground point
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("roll", [0.0, 3.0, -6.0])
def test_project_ground_round_trip(roll: float) -> None:
    cam = _cam(roll_deg=roll)
    rng = np.random.default_rng(2)
    for x, z in zip(rng.uniform(-5, 5, 200), rng.uniform(2.5, 40, 200)):
        uv = project_ground(x, z, cam)
        assert uv is not None
        g = ground_point(*uv, cam)
        assert g is not None
        assert g[0] == pytest.approx(x, abs=1e-9 * max(1, abs(x)) + 1e-9)
        assert g[1] == pytest.approx(z, rel=1e-9)


def test_ground_point_formula_and_horizon() -> None:
    cam = _cam()
    f, h, vh = cam.focal_px, cam.camera_height_m, cam.horizon_px
    u, v = 1000.0, 900.0
    x, z = ground_point(u, v, cam)  # type: ignore[misc]
    assert z == pytest.approx(f * h / (v - vh))
    assert x == pytest.approx((u - cam.cx) * z / f)
    assert ground_point(800, vh - 10, cam) is None  # above the horizon
    assert ground_point(800, vh + 0.01 * cam.height, cam) is None  # within 1 % of H below it
    assert ground_point(800, vh + 0.011 * cam.height, cam) is not None
    assert project_point(0, 0, -1.0, cam) is None and project_point(0, 0, 0.0, cam) is None
    # elevated plane (a stage top 0.6 m high)
    xs, zs = ground_point(u, v, cam, elevation_m=0.6)  # type: ignore[misc]
    assert zs == pytest.approx(f * (h - 0.6) / (v - vh))
    assert ground_point(u, v, cam, elevation_m=2.0) is None  # plane above the camera


def test_pixels_per_meter_and_object_height() -> None:
    cam = _cam()
    for z in (3.0, 7.5, 20.0):
        _, v_base = project_ground(0.0, z, cam)  # type: ignore[misc]
        ppm = pixels_per_meter_at(v_base, cam)
        assert ppm == pytest.approx((v_base - cam.horizon_px) / cam.camera_height_m)
        assert ppm == pytest.approx(cam.focal_px / z)  # 1 m at depth z spans f/z pixels
        _, v_top = project_point(0.0, 2.2, z, cam)  # type: ignore[misc]
        assert object_pixel_height(2.2, v_base, cam) == pytest.approx(v_base - v_top)
    assert pixels_per_meter_at(cam.horizon_px - 5, cam) == 0.0
    assert object_pixel_height(2.0, cam.horizon_px, cam) == 0.0


def test_ground_area_of_projected_rectangle() -> None:
    cam = _cam()
    corners = [(-2.0, 5.0), (2.0, 5.0), (2.0, 9.0), (-2.0, 9.0)]  # 16 m² on the floor
    pts = np.array([project_ground(x, z, cam) for x, z in corners], np.float64)
    mask = np.zeros((cam.height, cam.width), np.uint8)
    cv2.fillPoly(mask, [np.round((pts - 0.5) * 16).astype(np.int32)], 255, lineType=cv2.LINE_8, shift=4)
    assert ground_area_m2(mask, cam) == pytest.approx(16.0, rel=0.03)
    # a mask at a different resolution (same aspect) gives the same area
    half = cv2.resize(mask, (800, 600), interpolation=cv2.INTER_NEAREST)
    assert ground_area_m2(half, cam) == pytest.approx(16.0, rel=0.04)
    assert ground_area_m2(np.zeros_like(mask), cam) == 0.0
    sky = np.zeros_like(mask)
    sky[:500] = 255
    assert ground_area_m2(sky, cam) == 0.0  # above the horizon: no floor


# ---------------------------------------------------------------------------------------------
# calibration
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("roll", [0.0, 2.5])
def test_calibrate_from_floor_distance_recovers_camera_height(roll: float) -> None:
    true = _cam(camera_height_m=1.62, roll_deg=roll)
    guess = _cam(camera_height_m=1.5, roll_deg=roll)
    a, b = (-1.0, 6.0), (2.0, 10.0)  # 5 m apart on the floor
    p1, p2 = project_ground(*a, true), project_ground(*b, true)
    cal = calibrate_from_floor_distance(p1, p2, 5.0, guess)  # type: ignore[arg-type]
    assert cal.camera_height_m == pytest.approx(1.62, rel=1e-9)
    assert cal.calibrated is True and cal.source == "user"
    assert (cal.f35_mm, cal.horizon_v, cal.roll_deg) == (guess.f35_mm, guess.horizon_v, guess.roll_deg)
    g1, g2 = ground_point(*p1, cal), ground_point(*p2, cal)  # type: ignore[misc]
    assert math.dist(g1, g2) == pytest.approx(5.0, rel=1e-9)  # type: ignore[arg-type]


def test_calibrate_from_vertical_recovers_camera_height() -> None:
    true = _cam(camera_height_m=1.48)
    guess = _cam(camera_height_m=1.7)
    base = project_point(1.0, 0.0, 7.0, true)
    top = project_point(1.0, 2.2, 7.0, true)
    cal = calibrate_from_vertical(base, top, 2.2, guess)  # type: ignore[arg-type]
    assert cal.camera_height_m == pytest.approx(1.48, rel=1e-9)
    assert cal.calibrated and cal.source == "user"
    v_b, v_t = base[1], top[1]  # type: ignore[index]
    assert cal.camera_height_m == pytest.approx(2.2 * (v_b - guess.horizon_px) / (v_b - v_t))


def test_calibration_errors() -> None:
    cam = _cam()
    below = project_ground(0.0, 6.0, cam)
    above = (800.0, cam.horizon_px - 50)
    with pytest.raises(ValueError):
        calibrate_from_floor_distance(below, above, 3.0, cam)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        calibrate_from_floor_distance(below, below, 3.0, cam)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        calibrate_from_floor_distance(below, project_ground(1.0, 6.0, cam), 0.0, cam)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        calibrate_from_floor_distance(below, project_ground(1.0, 6.0, cam), 1e6, cam)  # implausible height
    with pytest.raises(ValueError):
        calibrate_from_floor_distance(("a", 1), below, 2.0, cam)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        calibrate_from_vertical(below, (below[0], below[1] + 20), 2.0, cam)  # type: ignore[index]  # top below base
    with pytest.raises(ValueError):
        calibrate_from_vertical(above, (800.0, 10.0), 2.0, cam)
    with pytest.raises(ValueError):
        calibrate_from_vertical(below, (800.0, 10.0), float("nan"), cam)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------------------------
# zone sizes on the synthetic venues (ground truth from tests/synth.py)
# ---------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def venues() -> list[tuple[str, int, np.ndarray, dict, dict]]:
    import synth

    out = []
    for variant, seed in (("ballroom", 0), ("ballroom", 1), ("ballroom", 2), ("garden", 0), ("garden", 1)):
        rgb, masks, info = synth.synth_venue(960, 720, seed=seed, variant=variant, return_camera=True)
        out.append((variant, seed, rgb, masks, info))
    return out


def test_zone_size_aisle_matches_ground_truth(venues: list) -> None:
    for variant, seed, _rgb, masks, info in venues:
        gt = info["gt"]["aisle"]
        size = zone_size(masks["aisle"], "aisle", info["camera"])
        assert size["method"] == "ground_plane"
        assert _rel(size["length_m"], gt["length_m"]) < 0.10, (variant, seed, size, gt)
        assert _rel(size["width_m"], gt["width_m"]) < 0.10, (variant, seed, size, gt)
        assert _rel(size["area_m2"], gt["length_m"] * gt["width_m"]) < 0.10
        assert 0.4 <= size["confidence"] <= 1.0


def test_zone_size_stage_and_backdrop_match_ground_truth(venues: list) -> None:
    for variant, seed, _rgb, masks, info in venues:
        cam, gt = info["camera"], info["gt"]
        bd = gt["backdrop"]
        backdrop = zone_size(masks["backdrop"], "backdrop", cam, elevation_m=bd["bottom_m"])
        assert _rel(backdrop["width_m"], bd["width_m"]) < 0.10, (variant, seed, backdrop, bd)
        assert _rel(backdrop["height_m"], bd["height_m"]) < 0.10, (variant, seed, backdrop, bd)
        if variant != "ballroom":
            continue  # garden stages are mostly hidden behind the guest tables (a lower bound only)
        st = gt["stage"]
        stage = zone_size(masks["stage"], "stage", cam, elevation_m=st["height_m"])
        assert _rel(stage["width_m"], st["width_m"]) < 0.10, (seed, stage, st)
        assert _rel(stage["depth_m"], st["depth_m"]) < 0.15, (seed, stage, st)
        assert stage["height_m"] == pytest.approx(st["height_m"], abs=0.01)
        assert stage["area_m2"] == pytest.approx(stage["width_m"] * stage["depth_m"], rel=0.02)
        assumed = zone_size(masks["stage"], "stage", cam)  # elevation not given → 0.6 m assumed
        assert assumed["height_m"] == 0.6 and assumed["confidence"] < stage["confidence"]
        assert _rel(assumed["width_m"], st["width_m"]) < 0.10
        pel = gt["pelaminan"]
        sofa = zone_size(masks["pelaminan"], "pelaminan", cam, elevation_m=st["height_m"])
        assert _rel(sofa["width_m"], pel["width_m"]) < 0.10, (seed, sofa, pel)
        assert _rel(sofa["height_m"], pel["height_m"]) < 0.10, (seed, sofa, pel)


def test_zone_size_tables_and_pillars(venues: list) -> None:
    checked_tables = checked_pillars = 0
    for variant, seed, _rgb, _masks, info in venues:
        cam = info["camera"]
        for inst in info["instances"].get("table", []):
            if not inst["base_visible"]:
                continue
            size = zone_size(inst["mask"], "table", cam)
            assert _rel(size["width_m"], 2 * inst["params"]["r"]) < 0.10, (variant, seed, size)
            checked_tables += 1
        for inst in info["instances"].get("pillar", []):
            if not inst["base_visible"]:
                continue
            size = zone_size(inst["mask"], "pillar", cam)
            assert _rel(size["width_m"], 2 * inst["params"]["r"]) < 0.15, (variant, seed, size)
            assert _rel(size["height_m"], info["gt"]["room"]["ceiling_height_m"]) < 0.10, (variant, seed, size)
            checked_pillars += 1
    assert checked_tables >= 5 and checked_pillars >= 2


def test_zone_size_ceiling(venues: list) -> None:
    for variant, seed, _rgb, masks, info in venues:
        if variant != "ballroom":
            continue
        cam, room = info["camera"], info["gt"]["room"]
        known = zone_size(masks["ceiling"], "ceiling", cam, venue_dimensions={"ceiling_height_m": room["ceiling_height_m"]})
        assert _rel(known["width_m"], room["width_m"]) < 0.10, (seed, known, room)
        assert known["height_m"] == pytest.approx(room["ceiling_height_m"], abs=0.01)
        floor = np.maximum(np.maximum(masks["floor"], masks["carpet"]), masks["aisle"])
        from_floor = zone_size(masks["ceiling"], "ceiling", cam, floor_mask=floor)
        assert _rel(from_floor["width_m"], room["width_m"]) < 0.10
        assert from_floor["confidence"] < known["confidence"]
        dims = zone_size(masks["ceiling"], "ceiling", cam, venue_dimensions={"floor_area_m2": 480.0})
        assert dims == {"area_m2": 480.0, "confidence": 0.3, "method": "manual"}
        wl = zone_size(masks["ceiling"], "ceiling", cam, venue_dimensions={"width_m": 20, "length_m": 30})
        assert wl["area_m2"] == 600.0 and wl["method"] == "manual"
        nothing = zone_size(masks["ceiling"], "ceiling", cam)
        assert set(nothing) == {"confidence", "method"} and nothing["confidence"] < 0.1


def test_zone_size_confidence_and_resolution_independence(venues: list) -> None:
    _variant, _seed, _rgb, masks, info = venues[0]
    cam = info["camera"]
    calibrated = zone_size(masks["aisle"], "aisle", cam)
    uncal = zone_size(masks["aisle"], "aisle", cam.replace(calibrated=False))
    assert uncal["confidence"] < calibrated["confidence"]
    assert uncal["length_m"] == calibrated["length_m"]
    small = cv2.resize(masks["aisle"], (480, 360), interpolation=cv2.INTER_NEAREST)
    half = zone_size(small, "aisle", cam)
    assert _rel(half["length_m"], calibrated["length_m"]) < 0.05
    with pytest.raises(ValueError):
        zone_size(np.zeros((100, 300), np.uint8) + 255, "aisle", cam)  # aspect ratio mismatch
    assert zone_size(np.zeros((720, 960), np.uint8), "aisle", cam) == {"confidence": 0.0, "method": "ground_plane"}
    other = zone_size(masks["backdrop"], "other", cam)
    assert other["confidence"] <= 0.3 and "width_m" in other
    for key in ("width_m", "length_m", "area_m2"):
        value = calibrated[key]
        assert value == round(value, 2)


def test_zone_size_scales_with_camera_height(venues: list) -> None:
    _variant, _seed, _rgb, masks, info = venues[1]
    cam = info["camera"]
    a = zone_size(masks["aisle"], "aisle", cam)
    b = zone_size(masks["aisle"], "aisle", cam.replace(camera_height_m=cam.camera_height_m * 2))
    assert b["length_m"] == pytest.approx(2 * a["length_m"], rel=0.01)
    assert b["area_m2"] == pytest.approx(4 * a["area_m2"], rel=0.02)


# ---------------------------------------------------------------------------------------------
# EXIF → camera
# ---------------------------------------------------------------------------------------------
def test_camera_from_exif() -> None:
    cam = camera_from_exif({"FocalLengthIn35mmFilm": 24, "FocalLength": 6.86}, 4032, 3024)
    assert cam.f35_mm == 24 and cam.source == "exif" and cam.width == 4032 and not cam.calibrated
    assert camera_from_exif({"FocalLength": 50}, 6000, 4000).f35_mm == pytest.approx(75.0)  # APS-C crop
    assert camera_from_exif({"FocalLength": (35, 1)}, 600, 400).f35_mm == pytest.approx(52.5)
    phone = camera_from_exif({"FocalLength": 6.86}, 4032, 3024)  # sensor size unknown → default
    assert phone.f35_mm == 26.0 and phone.source == "default"
    assert camera_from_exif({}, 100, 100).source == "default"
    assert camera_from_exif(None, 100, 100).f35_mm == 26.0
    assert camera_from_exif({"focal_length_35mm": 28}, 100, 100).f35_mm == 28
    assert camera_from_exif({"FocalLengthIn35mmFilm": 900}, 100, 100).source == "default"  # implausible
    assert camera_from_exif({"FocalLengthIn35mmFilm": "abc", "FocalLength": (1, 0)}, 100, 100).source == "default"
    defaults = camera_from_exif({}, 100, 100)
    assert (defaults.horizon_v, defaults.camera_height_m, defaults.roll_deg) == (0.5, 1.5, 0.0)
