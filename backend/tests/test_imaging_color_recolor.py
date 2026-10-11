"""app.imaging.color + app.imaging.recolor — OKLab, palettes, color names and the canonical instant recolor
formula shared with the frontend (ARCHITECTURE §2.12, DV-FR-25)."""

from __future__ import annotations

import numpy as np
import pytest

from app.imaging.color import (
    NAMED_COLORS,
    color_name,
    delta_e,
    extract_palette,
    hex_to_oklab,
    hex_to_rgb,
    is_hex,
    linear_to_srgb,
    normalize_hex,
    oklab_to_hex,
    oklab_to_rgb,
    oklab_to_srgb,
    palette_names,
    rgb_to_hex,
    rgb_to_oklab,
    srgb_to_linear,
    srgb_to_oklab,
)
from app.imaging.recolor import mask_alpha, oklab_lightness_u8, recolor, recolor_many


# ---------------------------------------------------------------------------------------------
# reference implementation of the §2.12 formula (float64, per pixel, no shortcuts)
# ---------------------------------------------------------------------------------------------
def reference_recolor(rgb: np.ndarray, layers: list[tuple[np.ndarray, str, float]], detail: float = 1.0) -> np.ndarray:
    base = rgb[..., :3].astype(np.float64)
    lab_l = rgb_to_oklab(srgb_to_linear(base / 255.0))[..., 0]
    out = base.copy()
    for mask, hexc, strength in layers:
        a = mask.astype(np.float64) / 255.0 if mask.dtype == np.uint8 else mask.astype(np.float64)
        sel = a >= 0.5
        if strength <= 0 or not sel.any():
            continue
        lmean = lab_l[sel].mean()
        lt, at, bt = hex_to_oklab(hexc)
        lp = np.clip(lt + (lab_l - lmean) * detail, 0, 1)
        lab = np.stack([lp, np.full_like(lp, at), np.full_like(lp, bt)], axis=-1)
        rec = linear_to_srgb(np.clip(oklab_to_rgb(lab), 0, 1)) * 255.0
        m = (a * strength)[..., None]
        out = out * (1 - m) + rec * m
    return np.clip(np.floor(out + 0.5), 0, 255).astype(np.uint8)


def _lightness(rgb: np.ndarray) -> np.ndarray:
    return rgb_to_oklab(srgb_to_linear(rgb.astype(np.float64) / 255.0))[..., 0]


# ---------------------------------------------------------------------------------------------
# hex helpers
# ---------------------------------------------------------------------------------------------
def test_hex_helpers() -> None:
    assert hex_to_rgb("#B3001B") == (179, 0, 27)
    assert hex_to_rgb("#fff") == (255, 255, 255)
    assert hex_to_rgb("b3001b") == (179, 0, 27)  # lenient without '#'
    assert normalize_hex(" #abc ") == "#AABBCC"
    assert rgb_to_hex((179, 0, 27)) == "#B3001B"
    assert rgb_to_hex(np.array([12.4, 12.5, 300.0])) == "#0C0DFF"  # rounded half up, clamped
    assert rgb_to_hex((-5, 0, 0)) == "#000000"
    assert is_hex("#B3001B") and is_hex("#abc") and not is_hex("B3001B") and not is_hex("#12345")
    assert not is_hex(None) and not is_hex(123)
    for bad in ("#12", "#GGGGGG", "", "red", None, 7):
        with pytest.raises(ValueError):
            normalize_hex(bad)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        rgb_to_hex((1, 2))
    with pytest.raises(ValueError):
        rgb_to_hex((1, 2, float("nan")))


# ---------------------------------------------------------------------------------------------
# transfer functions & OKLab
# ---------------------------------------------------------------------------------------------
def test_oklab_round_trip_below_1e4() -> None:
    rng = np.random.default_rng(0)
    rgb = rng.random((200_000, 3))
    assert np.abs(oklab_to_rgb(rgb_to_oklab(rgb)) - rgb).max() < 1e-4
    lab = rgb_to_oklab(rgb)
    assert np.abs(rgb_to_oklab(oklab_to_rgb(lab)) - lab).max() < 1e-4
    rgb32 = rgb.astype(np.float32)
    back32 = oklab_to_rgb(rgb_to_oklab(rgb32))
    assert back32.dtype == np.float32 and np.abs(back32 - rgb32).max() < 1e-4
    # sRGB transfer round trip and gamma-encoded helpers
    assert np.abs(linear_to_srgb(srgb_to_linear(rgb)) - rgb).max() < 1e-9
    assert np.abs(oklab_to_srgb(srgb_to_oklab(rgb)) - rgb).max() < 1e-4


def test_oklab_known_values() -> None:
    white = rgb_to_oklab(np.array([1.0, 1.0, 1.0]))
    assert abs(white[0] - 1.0) < 1e-6 and abs(white[1]) < 1e-6 and abs(white[2]) < 1e-6
    assert np.allclose(rgb_to_oklab(np.zeros(3)), 0.0)
    # Björn Ottosson's reference values for linear sRGB primaries
    assert np.allclose(rgb_to_oklab(np.array([1.0, 0.0, 0.0])), [0.627955, 0.224863, 0.125846], atol=1e-5)
    assert np.allclose(rgb_to_oklab(np.array([0.0, 1.0, 0.0])), [0.866440, -0.233888, 0.179498], atol=1e-5)
    assert np.allclose(rgb_to_oklab(np.array([0.0, 0.0, 1.0])), [0.452014, -0.032457, -0.311528], atol=1e-5)
    # gray has zero chroma; lightness is monotonic
    grays = rgb_to_oklab(np.linspace(0, 1, 11)[:, None].repeat(3, axis=1))
    assert np.allclose(grays[:, 1:], 0.0, atol=1e-6)
    assert np.all(np.diff(grays[:, 0]) > 0)


def test_srgb_transfer_matches_formula() -> None:
    c = np.array([0.0, 0.02, 0.04045, 0.05, 0.5, 1.0])
    expected = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    assert np.allclose(srgb_to_linear(c), expected)
    lin = np.array([0.0, 0.001, 0.0031308, 0.01, 0.5, 1.0])
    expected = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * lin ** (1 / 2.4) - 0.055)
    assert np.allclose(linear_to_srgb(lin), expected)


def test_oklab_shape_validation_and_no_mutation() -> None:
    arr = np.full((4, 5, 3), 0.25)
    before = arr.copy()
    out = rgb_to_oklab(arr)
    assert out.shape == (4, 5, 3) and np.array_equal(arr, before)
    with pytest.raises(ValueError):
        rgb_to_oklab(np.zeros((4, 2)))
    with pytest.raises(ValueError):
        oklab_to_rgb(np.float64(1.0))


def test_hex_oklab_helpers_and_delta_e() -> None:
    for hexc in ("#B3001B", "#D4AF37", "#FFFFFF", "#000000", "#2E7D32", "#40E0D0"):
        assert oklab_to_hex(hex_to_oklab(hexc)) == hexc
    assert delta_e("#B3001B", "#B3001B") == 0.0
    assert delta_e("#FFFFFF", "#000000") == pytest.approx(1.0, abs=1e-6)
    assert delta_e("#B3001B", "#B3001C") < 0.01 < delta_e("#B3001B", "#0000FF")


# ---------------------------------------------------------------------------------------------
# palettes & names
# ---------------------------------------------------------------------------------------------
def test_extract_palette_two_colors() -> None:
    img = np.zeros((40, 60, 3), np.uint8)
    img[:, :45] = (179, 0, 27)
    img[:, 45:] = (212, 175, 55)
    pal = extract_palette(img, k=5)
    assert [p["hex"] for p in pal] == ["#B3001B", "#D4AF37"]
    assert pal[0]["fraction"] == pytest.approx(0.75, abs=1e-3) and pal[1]["fraction"] == pytest.approx(0.25, abs=1e-3)
    assert abs(sum(p["fraction"] for p in pal) - 1.0) < 1e-3


def test_extract_palette_mask_alpha_and_determinism() -> None:
    rng = np.random.default_rng(1)
    img = (rng.random((80, 80, 3)) * 255).astype(np.uint8)
    img[:40] = (20, 120, 40)
    mask = np.zeros((80, 80), np.uint8)
    mask[:40] = 255
    pal = extract_palette(img, k=4, mask=mask)
    assert len(pal) == 1 and pal[0]["hex"] == "#147828" and pal[0]["fraction"] == 1.0
    assert extract_palette(img, k=4, mask=mask.astype(bool)) == pal
    assert extract_palette(img, k=4, mask=mask.astype(np.float32) / 255) == pal
    rgba = np.dstack([img, np.where(mask > 0, 255, 0).astype(np.uint8)])
    assert extract_palette(rgba, k=4) == pal  # transparent pixels ignored
    assert extract_palette(img, k=5) == extract_palette(img, k=5)  # deterministic
    assert extract_palette(img, k=5, seed=1) == extract_palette(img, k=5, seed=1)
    assert extract_palette(img, mask=np.zeros((80, 80), np.uint8)) == []
    noisy = extract_palette(img, k=6)
    assert 1 <= len(noisy) <= 6 and all(is_hex(p["hex"]) for p in noisy)
    assert noisy == sorted(noisy, key=lambda p: -p["fraction"])


def test_extract_palette_validation() -> None:
    img = np.zeros((10, 10, 3), np.uint8)
    for bad in (0, 17, 2.5, True):
        with pytest.raises(ValueError):
            extract_palette(img, k=bad)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        extract_palette(np.zeros((10, 10)), k=3)
    with pytest.raises(ValueError):
        extract_palette(img, mask=np.zeros((5, 5)))
    floats = np.full((10, 10, 3), 0.5, np.float32)
    assert extract_palette(floats, k=2)[0]["hex"] == "#808080"


@pytest.mark.parametrize(
    ("hexc", "en", "id_"),
    [
        ("#B3001B", "rose red", "merah mawar"),
        ("#FFFFFF", "white", "putih"),
        ("#FDFDFD", "white", "putih"),
        ("#D4AF37", "gold", "emas"),
        ("#008000", "green", "hijau"),
        ("#000000", "black", "hitam"),
        ("#FF0000", "red", "merah"),
        ("#C0C0C0", "silver", "perak"),
    ],
)
def test_color_name_en_id(hexc: str, en: str, id_: str) -> None:
    assert color_name(hexc, "en") == en
    assert color_name(hexc, "id") == id_
    assert color_name(hexc, "id-ID") == id_
    assert color_name(hexc, "") == en


def test_color_names_table_and_helpers() -> None:
    assert len(NAMED_COLORS) >= 40
    assert all(is_hex(h) and en and id_ for h, en, id_ in NAMED_COLORS)
    assert palette_names(["#FFFFFF", "#D4AF37"], "id") == ["putih", "emas"]
    with pytest.raises(ValueError):
        color_name("nope", "en")


# ---------------------------------------------------------------------------------------------
# recolor: the canonical formula
# ---------------------------------------------------------------------------------------------
# Frontend reference vectors (frontend/src/lib/recolor/cpu.test.ts) — both implementations must agree.
_PIXELS = np.array([[200, 30, 60], [128, 128, 128], [10, 200, 90], [255, 255, 255], [0, 0, 0], [90, 60, 30]],
                   np.uint8).reshape(2, 3, 3)
_MASK_A = np.array([255, 255, 0, 0, 128, 64], np.uint8).reshape(2, 3)
_MASK_B = np.array([0, 255, 255, 0, 0, 255], np.uint8).reshape(2, 3)


def _assert_close(actual: np.ndarray, expected: list[list[int]], tol: int = 1) -> None:
    diff = np.abs(actual.reshape(-1, 3).astype(int) - np.asarray(expected))
    assert diff.max() <= tol, f"max diff {diff.max()}:\n{actual.reshape(-1, 3).tolist()}"


def test_recolor_matches_frontend_reference_vectors() -> None:
    _assert_close(recolor(_PIXELS, _MASK_A, "#B3001B"),
                  [[236, 77, 75], [255, 98, 94], [10, 200, 90], [255, 255, 255], [23, 0, 0], [113, 46, 30]])
    _assert_close(recolor(_PIXELS, _MASK_A, "#B3001B", strength=0.5, detail=0.5),
                  [[204, 39, 56], [173, 94, 94], [10, 200, 90], [255, 255, 255], [28, 0, 0], [101, 53, 30]])
    _assert_close(recolor_many(_PIXELS, [(_MASK_A, "#B3001B", 1.0), (_MASK_B, "#2E7D32", 0.6)]),
                  [[236, 77, 75], [135, 120, 73], [61, 184, 94], [255, 255, 255], [23, 0, 0], [45, 61, 12]])
    lmean = float(_lightness(_PIXELS)[_MASK_A >= 128].mean())
    assert lmean == pytest.approx(0.379470419, abs=1e-6)


@pytest.mark.parametrize("hexc", ["#B3001B", "#D4AF37", "#FFFFFF", "#000000", "#0000FF", "#2E7D32"])
@pytest.mark.parametrize(("strength", "detail"), [(1.0, 1.0), (0.6, 0.5), (1.0, 1.7), (0.3, 0.0)])
def test_recolor_matches_float64_reference(hexc: str, strength: float, detail: float) -> None:
    rng = np.random.default_rng(7)
    img = (rng.random((60, 80, 3)) * 255).astype(np.uint8)
    mask = (rng.random((60, 80)) * 255).astype(np.uint8)
    got = recolor(img, mask, hexc, strength=strength, detail=detail)
    want = reference_recolor(img, [(mask, hexc, strength)], detail)
    assert np.abs(got.astype(int) - want.astype(int)).max() <= 1


def test_recolor_zero_mask_or_strength_is_identity_copy() -> None:
    rng = np.random.default_rng(2)
    img = (rng.random((30, 40, 3)) * 255).astype(np.uint8)
    out = recolor(img, np.zeros((30, 40), np.uint8), "#B3001B")
    assert np.array_equal(out, img) and out is not img
    assert np.array_equal(recolor(img, np.full((30, 40), 255, np.uint8), "#B3001B", strength=0.0), img)
    soft = np.full((30, 40), 127, np.uint8)  # nothing ≥ 0.5 → no Lmean → layer is a no-op
    assert np.array_equal(recolor(img, soft, "#B3001B"), img)
    assert np.array_equal(recolor_many(img, []), img)


def test_recolor_uniform_region_becomes_target_color() -> None:
    for gray in (40, 128, 230):
        img = np.full((20, 20, 3), gray, np.uint8)
        for hexc in ("#B3001B", "#D4AF37", "#2E7D32", "#FFFFFF", "#000000", "#40E0D0"):
            out = recolor(img, np.full((20, 20), 255, np.uint8), hexc)
            assert np.abs(out.astype(int) - np.array(hex_to_rgb(hexc))).max() <= 1, (gray, hexc)


def test_recolor_preserves_shading() -> None:
    # a shaded gray "drape": lightness varies across the region; recolor keeps the variation (k = 1)
    yy, xx = np.mgrid[0:64, 0:96]
    shade = (120 + 45 * np.sin(xx / 6.0) * np.cos(yy / 9.0)).astype(np.uint8)
    img = np.dstack([shade, shade, shade])
    mask = np.full((64, 96), 255, np.uint8)
    l_in = _lightness(img)
    # a muted target stays inside the sRGB gamut over the whole shading range: L' = Lt + (L − Lmean) exactly
    out = recolor(img, mask, "#9CAF88")
    l_out = _lightness(out)
    assert l_out.std() == pytest.approx(l_in.std(), rel=0.03)
    assert np.abs((l_out - l_out.mean()) - (l_in - l_in.mean())).max() < 0.01
    assert l_out.mean() == pytest.approx(hex_to_oklab("#9CAF88")[0], abs=0.01)
    lab_out = rgb_to_oklab(srgb_to_linear(out.astype(np.float64) / 255.0))
    target = hex_to_oklab("#9CAF88")
    assert np.abs(lab_out[..., 1:] - target[1:]).max() < 0.01  # constant hue/chroma of the target
    # a saturated target is gamut-clipped in the shadows but still follows the original shading
    red = _lightness(recolor(img, mask, "#B3001B"))
    assert np.corrcoef(l_in.ravel(), red.ravel())[0, 1] > 0.98
    assert red.mean() == pytest.approx(hex_to_oklab("#B3001B")[0], abs=0.03)
    flat = recolor(img, mask, "#9CAF88", detail=0.0)  # k = 0 → flat color
    assert _lightness(flat).std() < 0.003
    strong = recolor(img, mask, "#9CAF88", detail=1.5)
    assert _lightness(strong).std() == pytest.approx(1.5 * l_in.std(), rel=0.05)


def test_recolor_strength_blends_linearly() -> None:
    rng = np.random.default_rng(3)
    img = (rng.random((40, 50, 3)) * 255).astype(np.uint8)
    mask = np.full((40, 50), 255, np.uint8)
    full = recolor(img, mask, "#2E7D32").astype(np.float64)
    half = recolor(img, mask, "#2E7D32", strength=0.5).astype(np.float64)
    assert np.abs(half - (img * 0.5 + full * 0.5)).max() <= 1.0
    assert np.array_equal(recolor(img, mask, "#2E7D32", strength=7.0), recolor(img, mask, "#2E7D32", strength=1.0))
    assert np.array_equal(recolor(img, mask, "#2E7D32", strength=-1.0), img)  # clamped to 0


def test_recolor_feathered_mask() -> None:
    img = np.full((10, 40, 3), 120, np.uint8)
    mask = np.zeros((10, 40), np.uint8)
    mask[:, 10:30] = 255
    mask[:, 8:10] = 128  # soft edge ≥ 0.5: blended about halfway (and counts for Lmean)
    mask[:, 6:8] = 64  # soft edge < 0.5: blended a quarter (does not count for Lmean)
    out = recolor(img, mask, "#0000FF").astype(int)
    target = np.array(hex_to_rgb("#0000FF"))
    assert np.abs(out[:, 15] - target).max() <= 1
    assert np.array_equal(out[:, :6], np.full((10, 6, 3), 120))
    quarter = img[0, 0] * (1 - 64 / 255) + target * (64 / 255)
    assert np.abs(out[0, 7] - quarter).max() <= 1.5
    half = img[0, 0] * (1 - 128 / 255) + target * (128 / 255)
    assert np.abs(out[0, 9] - half).max() <= 1.5
    # pixels with mask < 0.5 do not influence Lmean: adding a dark soft rim changes nothing inside
    img2 = img.copy()
    img2[:, 6:8] = 0
    assert np.array_equal(recolor(img2, mask, "#0000FF")[:, 10:30], recolor(img, mask, "#0000FF")[:, 10:30])


def test_recolor_mask_dtypes_are_equivalent() -> None:
    rng = np.random.default_rng(4)
    img = (rng.random((24, 32, 3)) * 255).astype(np.uint8)
    m8 = np.zeros((24, 32), np.uint8)
    m8[5:20, 4:28] = 255
    ref = recolor(img, m8, "#D4AF37")
    assert np.array_equal(recolor(img, m8 > 0, "#D4AF37"), ref)
    assert np.array_equal(recolor(img, (m8 > 0).astype(np.float32), "#D4AF37"), ref)
    assert np.array_equal(recolor(img, m8.astype(np.float64), "#D4AF37"), ref)  # 0..255 floats
    assert np.array_equal(recolor(img, m8.astype(np.uint16) * 257, "#D4AF37"), ref)
    assert np.array_equal(recolor(img, m8[..., None], "#D4AF37"), ref)
    assert np.array_equal(recolor(img, m8, "D4AF37"), ref)  # '#' optional


def test_recolor_many_composites_in_order_with_original_shading() -> None:
    rng = np.random.default_rng(5)
    img = (rng.random((40, 60, 3)) * 255).astype(np.uint8)
    a = np.zeros((40, 60), np.uint8)
    a[:, :40] = 255
    b = np.zeros((40, 60), np.uint8)
    b[:, 20:] = 255
    layers = [(a, "#B3001B", 1.0), (b, "#2E7D32", 0.7)]
    out = recolor_many(img, layers)
    assert np.abs(out.astype(int) - reference_recolor(img, layers).astype(int)).max() <= 1
    # where the second layer is fully opaque only it is visible; shading came from the original image
    solo_b = recolor(img, b, "#2E7D32")
    full_b = recolor_many(img, [(a, "#B3001B", 1.0), (b, "#2E7D32", 1.0)])
    assert np.abs(full_b[:, 20:].astype(int) - solo_b[:, 20:].astype(int)).max() <= 1
    # mapping form
    assert np.array_equal(recolor_many(img, [{"mask": a, "hex": "#B3001B"}, {"mask": b, "hex": "#2E7D32", "strength": 0.7}]),
                          out)


def test_recolor_rgba_alpha_passthrough_and_input_untouched() -> None:
    rng = np.random.default_rng(6)
    rgba = (rng.random((20, 30, 4)) * 255).astype(np.uint8)
    before = rgba.copy()
    mask = np.zeros((20, 30), np.uint8)
    mask[5:15, 5:25] = 255
    out = recolor(rgba, mask, "#B3001B")
    assert out.shape == (20, 30, 4)
    assert np.array_equal(out[..., 3], rgba[..., 3])
    assert np.array_equal(out[..., :3], recolor(np.ascontiguousarray(rgba[..., :3]), mask, "#B3001B"))
    assert np.array_equal(rgba, before)


def test_recolor_validation() -> None:
    img = np.zeros((10, 10, 3), np.uint8)
    mask = np.full((10, 10), 255, np.uint8)
    with pytest.raises(ValueError):
        recolor(img.astype(np.float32), mask, "#FFFFFF")
    with pytest.raises(ValueError):
        recolor(np.zeros((10, 10), np.uint8), mask, "#FFFFFF")
    with pytest.raises(ValueError):
        recolor(np.zeros((0, 10, 3), np.uint8), np.zeros((0, 10), np.uint8), "#FFFFFF")
    with pytest.raises(ValueError):
        recolor(img, np.zeros((5, 10), np.uint8), "#FFFFFF")
    with pytest.raises(ValueError):
        recolor(img, mask, "#XYZ")
    with pytest.raises(ValueError):
        recolor(img, mask, "#FFFFFF", strength=float("nan"))
    with pytest.raises(ValueError):
        recolor(img, mask, "#FFFFFF", detail=-1.0)
    with pytest.raises(ValueError):
        recolor_many(img, [(mask,)])
    with pytest.raises(ValueError):
        recolor_many(img, [(mask, "#FFFFFF", 1.0), (mask, "#nothex", 1.0)])  # validated before any work
    with pytest.raises(ValueError):
        mask_alpha(np.zeros((10, 10), np.complex64), (10, 10))


def test_mask_alpha_normalization() -> None:
    assert mask_alpha(np.array([[0, 255]], np.uint8), (1, 2)).tolist() == [[0.0, 1.0]]
    assert mask_alpha(np.array([[False, True]]), (1, 2)).tolist() == [[0.0, 1.0]]
    assert mask_alpha(np.array([[0.0, 0.5]]), (1, 2)).tolist() == [[0.0, 0.5]]
    assert mask_alpha(np.array([[0.0, 127.5]]), (1, 2)).tolist() == [[0.0, 0.5]]
    assert mask_alpha(np.array([[np.nan, 300]], np.float64), (1, 2)).tolist() == [[0.0, 1.0]]
    assert mask_alpha(np.array([[-5, 500]], np.int32), (1, 2)).tolist() == [[0.0, 1.0]]


def test_oklab_lightness_u8_matches_color_module() -> None:
    rng = np.random.default_rng(8)
    px = (rng.random((50, 3)) * 255).astype(np.uint8)
    assert np.abs(oklab_lightness_u8(px) - _lightness(px)).max() < 1e-5


def test_recolor_large_photo_with_several_layers() -> None:
    """A photo with three large overlapping layers (the instant-recolor endpoint's typical request)."""
    rng = np.random.default_rng(9)
    img = (rng.random((768, 1024, 3)) * 255).astype(np.uint8)
    walls = np.zeros((768, 1024), np.uint8)
    walls[:350] = 255
    carpet = np.zeros((768, 1024), np.uint8)
    carpet[450:] = 255
    drape = np.zeros((768, 1024), np.float32)
    drape[100:600, 150:850] = 0.8
    layers = [(walls, "#E6E6FA", 1.0), (carpet, "#B3001B", 0.9), (drape, "#D4AF37", 1.0)]
    out = recolor_many(img, layers)
    assert out.shape == img.shape and out.dtype == np.uint8
    want = reference_recolor(img, layers)
    assert np.abs(out.astype(int) - want.astype(int)).max() <= 1
    assert np.array_equal(out[380:440, :150], img[380:440, :150])  # outside every layer: untouched
    assert np.array_equal(out[380:440, 850:], img[380:440, 850:])
