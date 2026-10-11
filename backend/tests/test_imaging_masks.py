"""app.imaging.masks — canonical 0/255 masks and helpers (ARCHITECTURE §2.12)."""

from __future__ import annotations

import io
import struct
import zlib

import numpy as np
import pytest
from PIL import Image

from app.core.errors import PayloadTooLarge, UnsupportedMedia
from app.imaging.masks import (
    bbox_norm,
    coverage,
    dilate,
    encode_mask,
    feather,
    load_mask,
    mask_intersection,
    mask_subtract,
    mask_union,
    polygon_to_mask,
    resize_mask,
    to_binary,
)


def _png(arr: np.ndarray, mode: str | None = None) -> bytes:
    buf = io.BytesIO()
    (Image.fromarray(arr, mode) if mode else Image.fromarray(arr)).save(buf, format="PNG")
    return buf.getvalue()


def _square(h: int = 20, w: int = 30) -> np.ndarray:
    m = np.zeros((h, w), np.uint8)
    m[5:15, 10:20] = 255
    return m


# ---------------------------------------------------------------------------------------------
# to_binary
# ---------------------------------------------------------------------------------------------
def test_to_binary_variants() -> None:
    expected = np.array([[0, 255, 255, 0]], np.uint8)
    assert np.array_equal(to_binary(np.array([[False, True, True, False]])), expected)
    assert np.array_equal(to_binary(np.array([[0, 1, 1, 0]], np.uint8)), expected)  # 0/1 masks
    assert np.array_equal(to_binary(np.array([[0, 200, 128, 127]], np.uint8)), np.array([[0, 255, 255, 0]], np.uint8))
    assert np.array_equal(to_binary(np.array([[0.0, 0.7, 0.5, 0.49]])), np.array([[0, 255, 255, 0]], np.uint8))
    assert np.array_equal(to_binary(np.array([[0.0, 200.0, np.nan, 127.0]])), np.array([[0, 255, 0, 0]], np.uint8))
    assert np.array_equal(to_binary(np.array([[0, 255]], np.uint8)[..., None]), np.array([[0, 255]], np.uint8))
    rgba = np.zeros((1, 2, 4), np.uint8)
    rgba[0, 1, 3] = 255
    assert np.array_equal(to_binary(rgba), np.array([[0, 255]], np.uint8))  # alpha channel
    out = to_binary(np.zeros((3, 3), np.int64))
    assert out.dtype == np.uint8 and not out.any()
    with pytest.raises(ValueError):
        to_binary(np.zeros((2, 2, 2)))
    with pytest.raises(ValueError):
        to_binary(np.zeros(5))
    with pytest.raises(ValueError):
        to_binary(np.array([["a"]]))


def test_to_binary_does_not_mutate() -> None:
    m = np.array([[0, 200]], np.uint8)
    to_binary(m)
    assert m.tolist() == [[0, 200]]


# ---------------------------------------------------------------------------------------------
# load / encode / resize
# ---------------------------------------------------------------------------------------------
def test_encode_mask_load_mask_round_trip() -> None:
    m = _square()
    data = encode_mask(m)
    with Image.open(io.BytesIO(data)) as im:
        assert im.format == "PNG" and im.mode == "L" and im.size == (30, 20)
    assert np.array_equal(load_mask(data, (30, 20)), m)
    assert np.array_equal(load_mask(encode_mask(m > 0), (30, 20)), m)
    with pytest.raises(ValueError):
        encode_mask(np.zeros((0, 4), np.uint8))


def test_load_mask_thresholds_gray_values() -> None:
    gray = np.array([[0, 100, 127, 128, 200, 255]], np.uint8)
    assert load_mask(_png(gray), (6, 1)).tolist() == [[0, 0, 0, 255, 255, 255]]


def test_load_mask_resizes_with_nearest() -> None:
    small = np.zeros((2, 2), np.uint8)
    small[0, 1] = 255
    out = load_mask(_png(small), (4, 4))
    assert out.tolist() == [[0, 0, 255, 255], [0, 0, 255, 255], [0, 0, 0, 0], [0, 0, 0, 0]]
    assert set(np.unique(load_mask(_png(_square(40, 60)), (31, 17)))) <= {0, 255}


def test_load_mask_transparent_strokes_and_rgb() -> None:
    rgba = np.zeros((10, 10, 4), np.uint8)
    rgba[2:5, 2:5] = (255, 255, 255, 255)  # white stroke
    rgba[6:8, 6:8] = (255, 255, 255, 60)  # faint stroke → below threshold
    out = load_mask(_png(rgba, "RGBA"), (10, 10))
    assert out[3, 3] == 255 and out[7, 7] == 0 and out[0, 0] == 0
    rgb = np.zeros((10, 10, 3), np.uint8)
    rgb[1:3, 1:3] = 255
    assert load_mask(_png(rgb), (10, 10))[1:3, 1:3].all()


def test_load_mask_jpeg_and_16bit() -> None:
    m = _square()
    buf = io.BytesIO()
    Image.fromarray(m).save(buf, format="JPEG", quality=95)
    loaded = load_mask(buf.getvalue(), (30, 20))
    assert np.count_nonzero(loaded != m) <= 6  # lossy edges only
    m16 = m.astype(np.uint16) * 257
    assert np.array_equal(load_mask(_png(m16), (30, 20)), m)


def test_load_mask_rejections() -> None:
    with pytest.raises(UnsupportedMedia) as exc:
        load_mask(b"", (10, 10))
    assert exc.value.code == "image.empty"
    with pytest.raises(UnsupportedMedia) as exc:
        load_mask(b"definitely not a png", (10, 10))
    assert exc.value.code == "image.unsupported_format"
    buf = io.BytesIO()
    Image.new("L", (10, 10)).save(buf, format="GIF")
    with pytest.raises(UnsupportedMedia):
        load_mask(buf.getvalue(), (10, 10))
    with pytest.raises(UnsupportedMedia) as exc:
        load_mask(_png(_square())[:60], (30, 20))
    assert exc.value.code == "image.corrupt"
    for bad in ((0, 10), (10, -1), ("a", 3), (10,)):
        with pytest.raises(ValueError):
            load_mask(_png(_square()), bad)  # type: ignore[arg-type]


def test_load_mask_rejects_bombs() -> None:
    ihdr = struct.pack(">IIBBBBB", 30_000, 30_000, 8, 0, 0, 0, 0)

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)

    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"\x00")) + chunk(b"IEND", b"")
    with pytest.raises(PayloadTooLarge):
        load_mask(data, (100, 100))


def test_resize_mask() -> None:
    m = _square()
    same = resize_mask(m, (30, 20))
    assert np.array_equal(same, m) and same is not m
    up = resize_mask(m, (60, 40))
    assert up.shape == (40, 60) and coverage(up) == pytest.approx(coverage(m))
    assert set(np.unique(resize_mask(m, (7, 5)))) <= {0, 255}


# ---------------------------------------------------------------------------------------------
# feather / bbox / polygons / morphology / set ops
# ---------------------------------------------------------------------------------------------
def test_feather() -> None:
    m = np.zeros((41, 41), np.uint8)
    m[10:31, 10:31] = 255
    hard = feather(m, 0)
    assert hard.dtype == np.float32 and set(np.unique(hard)) == {0.0, 1.0}
    soft = feather(m, 6)
    assert soft.dtype == np.float32 and soft.shape == m.shape
    assert 0.0 <= soft.min() and soft.max() <= 1.0
    assert soft[20, 20] > 0.99 and soft[0, 0] < 0.01
    assert 0.3 < soft[20, 10] < 0.7  # the old edge is about half
    assert soft[20, 8] > 0.0 and soft[20, 8] < soft[20, 12]
    # already feathered input is respected (not thresholded)
    ramp = np.tile(np.linspace(0, 255, 11).astype(np.uint8), (3, 1))
    assert np.allclose(feather(ramp, 0)[0], np.linspace(0, 255, 11).astype(np.uint8) / 255.0, atol=1e-6)
    assert np.allclose(feather(np.array([[0.0, 0.25, 1.0]]), 0), [[0.0, 0.25, 1.0]])
    assert feather(np.array([[False, True]]), 0).tolist() == [[0.0, 1.0]]
    with pytest.raises(ValueError):
        feather(m, float("inf"))
    with pytest.raises(ValueError):
        feather(np.zeros((2, 2, 3)), 2)


def test_bbox_norm() -> None:
    m = np.zeros((10, 10), np.uint8)
    m[0, 0] = 255
    assert bbox_norm(m) == [0.0, 0.0, 0.1, 0.1]
    assert bbox_norm(_square()) == pytest.approx([10 / 30, 5 / 20, 10 / 30, 10 / 20])
    assert bbox_norm(np.zeros((5, 5), np.uint8)) == [0.0, 0.0, 0.0, 0.0]
    assert bbox_norm(np.ones((4, 8), bool)) == [0.0, 0.0, 1.0, 1.0]


def test_polygon_to_mask() -> None:
    square = polygon_to_mask([[0.25, 0.25], [0.75, 0.25], [0.75, 0.75], [0.25, 0.75]], (100, 80))
    assert square.shape == (80, 100) and set(np.unique(square)) == {0, 255}
    # every pixel whose centre lies inside is set; boundary pixels may be included (closed polygon, ≤ 1 px)
    assert square[20:60, 25:75].all()
    assert not square[:19].any() and not square[61:].any() and not square[:, :24].any() and not square[:, 76:].any()
    assert 50 * 40 <= np.count_nonzero(square) <= 52 * 42
    assert bbox_norm(square) == pytest.approx([0.25, 0.25, 0.5, 0.5], abs=0.02)
    # several polygons: the inner ring becomes a hole (even-odd)
    outer = [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]
    inner = [[0.4, 0.4], [0.6, 0.4], [0.6, 0.6], [0.4, 0.6]]
    holed = polygon_to_mask([outer, inner], (100, 100))
    assert holed[50, 50] == 0 and holed[20, 20] == 255
    assert coverage(holed) == pytest.approx(0.64 - 0.04, abs=0.03)
    ragged = polygon_to_mask([outer, [[0.4, 0.4], [0.6, 0.4], [0.5, 0.6]]], (100, 100))
    assert ragged[45, 50] == 0
    # coordinates outside 0..1 are clipped by the raster
    big = polygon_to_mask([[-1, -1], [2, -1], [2, 2], [-1, 2]], (20, 10))
    assert big.all()
    with pytest.raises(ValueError):
        polygon_to_mask([[0, 0], [1, 1]], (10, 10))
    with pytest.raises(ValueError):
        polygon_to_mask([[0, 0], [1, np.nan], [0, 1]], (10, 10))
    with pytest.raises(ValueError):
        polygon_to_mask([[[[0, 0]]]], (10, 10))
    with pytest.raises(ValueError):
        polygon_to_mask([[0, 0], [1, 0], [1, 1]], (0, 10))


def test_dilate_and_erode() -> None:
    m = np.zeros((11, 11), np.uint8)
    m[5, 5] = 255
    grown = dilate(m, 2)
    ys, xs = np.nonzero(grown)
    assert grown[5, 3] == grown[5, 7] == grown[3, 5] == grown[7, 5] == 255  # ±2 along the axes
    assert grown[4, 4] == grown[6, 6] == 255
    assert grown[3, 3] == 0  # elliptical kernel: the 5×5 corners stay off
    assert np.abs(ys - 5).max() == 2 and np.abs(xs - 5).max() == 2
    assert grown[m > 0].all()
    assert np.array_equal(dilate(m, 0), m)
    block = np.zeros((20, 20), np.uint8)
    block[5:15, 5:15] = 255
    shrunk = dilate(block, -2)
    assert shrunk[7:13, 7:13].all()  # 2 px eroded from every side
    assert not shrunk[5:20, 5].any() and not shrunk[5, 5:20].any() and not shrunk[14].any()
    assert not (shrunk & ~block).any()
    full = np.full((6, 6), 255, np.uint8)
    assert dilate(full, -1).all()  # image borders do not erode


def test_set_operations_and_coverage() -> None:
    a = np.zeros((4, 4), np.uint8)
    a[:2] = 255
    b = np.zeros((4, 4), bool)
    b[:, :2] = True
    assert coverage(mask_union([a, b])) == pytest.approx(0.75)
    assert coverage(mask_intersection(a, b)) == pytest.approx(0.25)
    assert coverage(mask_subtract(a, b)) == pytest.approx(0.25)
    assert mask_union([], shape=(3, 5)).shape == (3, 5)
    with pytest.raises(ValueError):
        mask_union([])
    with pytest.raises(ValueError):
        mask_union([a, np.zeros((3, 3), np.uint8)])
    with pytest.raises(ValueError):
        mask_intersection(a, np.zeros((3, 3)))
    with pytest.raises(ValueError):
        mask_subtract(a, np.zeros((3, 3)))
    assert coverage(np.zeros((0, 0), np.uint8)) == 0.0
    assert coverage(a) == 0.5
    u = mask_union([a])
    assert u is not a and np.array_equal(u, a)
