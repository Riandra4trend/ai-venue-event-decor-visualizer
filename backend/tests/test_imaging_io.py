"""app.imaging.io: upload validation/decoding and encoders (ARCHITECTURE §2.12)."""

from __future__ import annotations

import io
import struct
import zlib

import numpy as np
import pytest
from PIL import Image

from app.core.errors import PayloadTooLarge, UnsupportedMedia
from app.imaging.io import (
    MAX_PIXELS,
    MIN_UPLOAD_SIDE,
    LoadedImage,
    decode_image,
    decode_rgba,
    encode_jpeg,
    encode_png,
    encode_webp,
    load_upload,
    make_thumbnail,
    sniff_format,
)

# Pillow transposes that *undo* each EXIF orientation (the stored image is the display image with the
# inverse applied, so a correct decoder must return the display image again).
_STORE = {
    1: None,
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_90,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_270,
}


def _display_image(w: int = 96, h: int = 64) -> np.ndarray:
    """Asymmetric test pattern: blue background, red block top-left, green block bottom-left."""
    img = np.zeros((h, w, 3), np.uint8)
    img[:] = (20, 40, 220)
    img[: h // 4, : w // 4] = (230, 20, 20)
    img[-h // 4 :, : w // 5] = (20, 210, 40)
    return img


def _encode(pil: Image.Image, fmt: str, **kw: object) -> bytes:
    buf = io.BytesIO()
    pil.save(buf, format=fmt, **kw)
    return buf.getvalue()


def _png_header(width: int, height: int) -> bytes:
    """A syntactically valid PNG whose header claims ``width × height`` (pixel data is tiny/garbage)."""
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)

    return sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"\x00" * 16)) + chunk(b"IEND", b"")


def _close(a: np.ndarray, b: np.ndarray, tol: float = 12.0) -> bool:
    return a.shape == b.shape and float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean()) < tol


# ---------------------------------------------------------------------------------------------
# format sniffing
# ---------------------------------------------------------------------------------------------
def test_sniff_format_by_magic_bytes() -> None:
    pil = Image.fromarray(_display_image())
    assert sniff_format(_encode(pil, "JPEG")) == "jpeg"
    assert sniff_format(_encode(pil, "PNG")) == "png"
    assert sniff_format(_encode(pil, "WEBP")) == "webp"
    assert sniff_format(_encode(pil, "GIF")) == "gif"
    assert sniff_format(_encode(pil, "BMP")) == "bmp"
    assert sniff_format(_encode(pil, "TIFF")) == "tiff"
    assert sniff_format(b"") is None
    assert sniff_format(b"not an image at all") is None


# ---------------------------------------------------------------------------------------------
# load_upload: happy paths
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_load_upload_basic_formats(fmt: str) -> None:
    src = _display_image(200, 120)
    loaded = load_upload(_encode(Image.fromarray(src), fmt, **({"quality": 95} if fmt != "PNG" else {})), max_side=2048)
    assert isinstance(loaded, LoadedImage)
    assert loaded.rgb.dtype == np.uint8 and loaded.rgb.shape == (120, 200, 3)
    assert loaded.rgb.flags["C_CONTIGUOUS"]
    assert loaded.width == 200 and loaded.height == 120
    assert _close(loaded.rgb, src)
    meta = loaded.meta
    assert meta["format"] == fmt.lower().replace("jpeg", "jpeg")
    assert meta["mime"].startswith("image/")
    assert meta["width"] == 200 and meta["height"] == 120
    assert meta["resized"] is False
    assert set(meta["exif"]) == {"FocalLength", "FocalLengthIn35mmFilm", "Make", "Model"}


def test_load_upload_accepts_bytearray_and_memoryview() -> None:
    data = _encode(Image.fromarray(_display_image()), "PNG")
    assert load_upload(bytearray(data), max_side=512).rgb.shape == (64, 96, 3)
    assert load_upload(memoryview(data), max_side=512).rgb.shape == (64, 96, 3)


@pytest.mark.parametrize("orientation", range(1, 9))
def test_load_upload_applies_exif_orientation(orientation: int) -> None:
    display = _display_image(96, 64)
    pil = Image.fromarray(display)
    method = _STORE[orientation]
    stored = pil if method is None else pil.transpose(method)
    exif = Image.Exif()
    exif[0x0112] = orientation
    data = _encode(stored, "JPEG", quality=95, exif=exif)
    loaded = load_upload(data, max_side=2048)
    assert loaded.meta["orientation"] == orientation
    assert loaded.rgb.shape == display.shape, f"orientation {orientation}: shape {loaded.rgb.shape}"
    assert _close(loaded.rgb, display), f"orientation {orientation} not applied correctly"
    # the red block must be in the top-left corner of the returned image
    assert loaded.rgb[3, 3, 0] > 180 and loaded.rgb[3, 3, 2] < 80


def test_load_upload_orientation_with_resize_uses_rotated_size() -> None:
    display = np.zeros((400, 1000, 3), np.uint8)
    display[:, :500] = (250, 0, 0)
    exif = Image.Exif()
    exif[0x0112] = 6
    data = _encode(Image.fromarray(display).transpose(Image.Transpose.ROTATE_90), "JPEG", quality=92, exif=exif)
    loaded = load_upload(data, max_side=500)
    assert loaded.rgb.shape == (200, 500, 3)
    assert loaded.meta["original_width"] == 1000 and loaded.meta["original_height"] == 400
    assert loaded.meta["resized"] is True
    assert loaded.rgb[100, 50, 0] > 200 and loaded.rgb[100, 450, 0] < 60


def test_load_upload_resizes_to_max_side_keeping_aspect() -> None:
    rng = np.random.default_rng(1)
    big = (rng.random((900, 1600, 3)) * 255).astype(np.uint8)
    for fmt in ("JPEG", "PNG"):
        loaded = load_upload(_encode(Image.fromarray(big), fmt), max_side=800)
        assert loaded.rgb.shape == (450, 800, 3)
        assert loaded.meta["resized"] is True
        assert loaded.meta["width"] == 800 and loaded.meta["original_width"] == 1600
    small = load_upload(_encode(Image.fromarray(big[:100, :150]), "PNG"), max_side=800)
    assert small.rgb.shape == (100, 150, 3) and small.meta["resized"] is False  # never upscaled


def test_load_upload_resize_matches_inter_area() -> None:
    import cv2

    rng = np.random.default_rng(2)
    src = (rng.random((300, 400, 3)) * 255).astype(np.uint8)
    loaded = load_upload(_encode(Image.fromarray(src), "PNG"), max_side=200)
    expected = cv2.resize(src, (200, 150), interpolation=cv2.INTER_AREA)
    assert np.array_equal(loaded.rgb, expected)


@pytest.mark.parametrize(
    "mode",
    ["CMYK", "P", "P_trns", "LA", "L", "1", "I;16", "RGBA"],
)
def test_load_upload_pixel_modes_become_rgb(mode: str) -> None:
    rgb = _display_image(80, 60)
    base = Image.fromarray(rgb)
    if mode == "CMYK":
        pil, fmt = base.convert("CMYK"), "JPEG"
    elif mode == "I;16":
        pil, fmt = Image.fromarray(np.asarray(base.convert("L"), dtype=np.uint16) * 257), "PNG"
        assert pil.mode == "I;16"
    elif mode == "LA":
        la = np.dstack([np.asarray(base.convert("L")), np.full((60, 80), 128, np.uint8)])
        pil, fmt = Image.fromarray(la, "LA"), "PNG"
    elif mode in ("P", "P_trns"):
        pil, fmt = base.convert("P", palette=Image.Palette.ADAPTIVE, colors=16), "PNG"
        if mode == "P_trns":
            pil.info["transparency"] = 255  # an unused index: declared transparency, fully opaque pixels
    else:
        pil, fmt = base.convert(mode), "PNG"
    loaded = load_upload(_encode(pil, fmt), max_side=1024)
    assert loaded.rgb.shape == (60, 80, 3) and loaded.rgb.dtype == np.uint8
    assert loaded.meta["mode"] in (mode, "RGBA", "P", "LA")
    if mode in ("CMYK", "P", "P_trns"):
        assert _close(loaded.rgb, rgb, tol=20)
    if mode in ("L", "I;16"):
        gray = np.asarray(base.convert("L"))
        assert np.abs(loaded.rgb[..., 0].astype(int) - gray.astype(int)).max() <= 1
        assert np.array_equal(loaded.rgb[..., 0], loaded.rgb[..., 1])


def test_load_upload_composites_alpha_on_white() -> None:
    rgba = np.zeros((40, 50, 4), np.uint8)
    rgba[..., :3] = (10, 20, 30)
    rgba[:20, :, 3] = 0  # transparent → white
    rgba[20:, :, 3] = 255  # opaque
    loaded = load_upload(_encode(Image.fromarray(rgba, "RGBA"), "PNG"), max_side=256)
    assert loaded.meta["had_alpha"] is True
    assert (loaded.rgb[:20] == 255).all()
    assert (loaded.rgb[20:] == (10, 20, 30)).all()
    half = rgba.copy()
    half[..., 3] = 128
    out = load_upload(_encode(Image.fromarray(half, "RGBA"), "PNG"), max_side=256).rgb
    expected = np.floor(np.array([10, 20, 30]) * (128 / 255) + 255 * (1 - 128 / 255) + 0.5)
    assert np.abs(out[0, 0].astype(int) - expected.astype(int)).max() <= 1


def test_load_upload_extracts_camera_exif_and_strips_gps() -> None:
    exif = Image.Exif()
    exif[0x010F] = "Apple"
    exif[0x0110] = "iPhone 15 Pro"
    exif[0x0131] = "Secret Editing Software"
    sub = exif.get_ifd(0x8769)
    sub[0x920A] = 6.86
    sub[0xA405] = 24
    gps = exif.get_ifd(0x8825)
    gps[1], gps[2], gps[3], gps[4] = "S", (6.0, 12.0, 30.0), "E", (106.0, 49.0, 0.0)
    data = _encode(Image.fromarray(_display_image(120, 90)), "JPEG", quality=90, exif=exif.tobytes())
    with Image.open(io.BytesIO(data)) as im:
        assert dict(im.getexif().get_ifd(0x8825))  # the source really carries GPS
    loaded = load_upload(data, max_side=1024)
    assert loaded.meta["exif"] == {"FocalLength": 6.86, "FocalLengthIn35mmFilm": 24.0, "Make": "Apple",
                                   "Model": "iPhone 15 Pro"}
    # nothing else survives: the meta is a small safe dict and re-encoding writes no metadata at all
    flat = repr(loaded.meta)
    assert "Secret" not in flat and "106" not in flat
    reencoded = encode_jpeg(loaded.rgb)
    with Image.open(io.BytesIO(reencoded)) as im:
        assert not im.getexif()
        assert "exif" not in im.info and "icc_profile" not in im.info


def test_load_upload_handles_malformed_exif_values() -> None:
    exif = Image.Exif()
    exif[0x0112] = 42  # invalid orientation → ignored
    exif[0x010F] = "Can\x00on\x07"
    sub = exif.get_ifd(0x8769)
    sub[0x920A] = 0.0  # implausible focal length → dropped
    loaded = load_upload(_encode(Image.fromarray(_display_image()), "JPEG", exif=exif.tobytes()), max_side=256)
    assert loaded.meta["orientation"] == 1
    assert loaded.meta["exif"]["FocalLength"] is None
    assert loaded.meta["exif"]["Make"] == "Canon"


def test_heic_without_the_native_codec_is_a_clear_415(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.imaging.io as image_io
    from app.core.errors import UnsupportedMedia

    monkeypatch.setattr(image_io, "HEIF_AVAILABLE", False)
    data = struct.pack(">I", 24) + b"ftypheic" + b"\x00\x00\x00\x00" + b"mif1heic" + b"\x00" * 64
    assert sniff_format(data) == "heif"
    with pytest.raises(UnsupportedMedia) as exc:
        load_upload(data, max_side=2048)
    assert exc.value.code == "image.heic_unavailable" and exc.value.status == 415


def test_load_upload_heic() -> None:
    import app.imaging.io as image_io

    if not image_io.HEIF_AVAILABLE:
        pytest.skip("the pillow-heif native library cannot be loaded on this host")
    pillow_heif = pytest.importorskip("pillow_heif")
    if not pillow_heif.libheif_info().get("encoders", {}).get("x265") and not pillow_heif.libheif_info().get("HEIF"):
        pytest.skip("pillow-heif was built without a HEVC encoder; cannot create a HEIC fixture")
    src = _display_image(128, 96)
    try:
        data = _encode(Image.fromarray(src), "HEIF", quality=95)
    except (OSError, KeyError, ValueError) as exc:  # pragma: no cover - depends on the wheel
        pytest.skip(f"HEIC encoding unavailable: {exc}")
    assert sniff_format(data) == "heif"
    loaded = load_upload(data, max_side=2048)
    assert loaded.meta["format"] == "heif" and loaded.meta["mime"] == "image/heic"
    assert loaded.rgb.shape == (96, 128, 3)
    assert _close(loaded.rgb, src, tol=20)


# ---------------------------------------------------------------------------------------------
# load_upload: rejections
# ---------------------------------------------------------------------------------------------
def test_load_upload_rejects_zero_bytes() -> None:
    with pytest.raises(UnsupportedMedia) as exc:
        load_upload(b"", max_side=1024)
    assert exc.value.code == "image.empty" and exc.value.status == 415


@pytest.mark.parametrize("payload", [b"garbage" * 50, b"%PDF-1.7\n...", b"<svg xmlns='http://www.w3.org/2000/svg'/>"])
def test_load_upload_rejects_garbage(payload: bytes) -> None:
    with pytest.raises(UnsupportedMedia) as exc:
        load_upload(payload, max_side=1024)
    assert exc.value.code == "image.unsupported_format"


@pytest.mark.parametrize("fmt", ["GIF", "BMP", "TIFF", "ICO"])
def test_load_upload_rejects_unsupported_containers(fmt: str) -> None:
    data = _encode(Image.fromarray(_display_image(64, 64)), fmt)
    with pytest.raises(UnsupportedMedia) as exc:
        load_upload(data, max_side=1024)
    assert exc.value.code == "image.unsupported_format"
    assert exc.value.details["format"] in ("gif", "bmp", "tiff", "ico")


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_load_upload_rejects_truncated_files(fmt: str) -> None:
    rng = np.random.default_rng(3)
    data = _encode(Image.fromarray((rng.random((256, 256, 3)) * 255).astype(np.uint8)), fmt)
    with pytest.raises(UnsupportedMedia) as exc:
        load_upload(data[: len(data) // 2], max_side=1024)
    assert exc.value.code == "image.corrupt"
    with pytest.raises(UnsupportedMedia):
        load_upload(data[:40], max_side=1024)


def test_load_upload_rejects_decompression_bombs_before_decoding() -> None:
    with pytest.raises(PayloadTooLarge) as exc:
        load_upload(_png_header(20_000, 20_000), max_side=2048)
    assert exc.value.code == "image.too_many_pixels" and exc.value.status == 413
    assert exc.value.params["max_mp"] == MAX_PIXELS // 1_000_000
    side = int(np.ceil(np.sqrt(MAX_PIXELS + 1)))
    with pytest.raises(PayloadTooLarge):
        load_upload(_png_header(side, side), max_side=2048)


def test_load_upload_rejects_tiny_images() -> None:
    data = _encode(Image.new("RGB", (MIN_UPLOAD_SIDE - 1, 200)), "PNG")
    with pytest.raises(UnsupportedMedia) as exc:
        load_upload(data, max_side=1024)
    assert exc.value.code == "image.too_small"


def test_load_upload_enforces_max_upload_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import reset_settings

    monkeypatch.setenv("MAX_UPLOAD_MB", "1")
    reset_settings()
    rng = np.random.default_rng(4)
    noisy = _encode(Image.fromarray((rng.random((800, 800, 3)) * 255).astype(np.uint8)), "PNG")
    assert len(noisy) > 1024 * 1024
    with pytest.raises(PayloadTooLarge) as exc:
        load_upload(noisy, max_side=2048)
    assert exc.value.code == "payload_too_large"


@pytest.mark.parametrize("bad", [0, 8, -5, 3.5, True])
def test_load_upload_validates_max_side(bad: object) -> None:
    with pytest.raises(ValueError):
        load_upload(_encode(Image.fromarray(_display_image()), "PNG"), max_side=bad)  # type: ignore[arg-type]


def test_load_upload_rejects_non_bytes() -> None:
    with pytest.raises(TypeError):
        load_upload("not bytes", max_side=1024)  # type: ignore[arg-type]


def test_upload_errors_are_localized() -> None:
    from app.core.i18n import t

    assert "JPEG" in t("image.unsupported_format", "en") and "JPEG" in t("image.unsupported_format", "id")
    assert t("image.corrupt", "id") != t("image.corrupt", "en")
    assert "80" in t("image.too_many_pixels", "en", megapixels=400, max_mp=80)


# ---------------------------------------------------------------------------------------------
# decode / encode helpers
# ---------------------------------------------------------------------------------------------
def test_decode_image_and_rgba() -> None:
    rgba = np.zeros((30, 40, 4), np.uint8)
    rgba[..., 0] = 200
    rgba[..., 3] = np.linspace(0, 255, 40, dtype=np.uint8)[None, :]
    png = encode_png(rgba)
    out = decode_rgba(png)
    assert out.shape == (30, 40, 4) and np.array_equal(out, rgba)
    rgb = decode_image(png)
    assert rgb.shape == (30, 40, 3)
    assert (rgb[:, 0] == 255).all()  # fully transparent column → white
    opaque = decode_rgba(encode_jpeg(_display_image()))
    assert opaque.shape == (64, 96, 4) and (opaque[..., 3] == 255).all()


def test_decode_image_applies_orientation() -> None:
    exif = Image.Exif()
    exif[0x0112] = 8
    display = _display_image(96, 64)
    data = _encode(Image.fromarray(display).transpose(Image.Transpose.ROTATE_270), "JPEG", quality=95, exif=exif)
    assert _close(decode_image(data), display)


def test_decode_rejects_bad_data() -> None:
    with pytest.raises(UnsupportedMedia):
        decode_image(b"\x89PNG\r\n\x1a\nbroken")
    with pytest.raises(UnsupportedMedia):
        decode_rgba(b"")


def test_encoders_roundtrip_and_write_no_metadata() -> None:
    yy, xx = np.mgrid[0:50, 0:70]
    img = np.dstack([xx * 3, yy * 4, (xx + yy) * 2]).astype(np.uint8)  # smooth: JPEG-friendly
    png = encode_png(img)
    assert np.array_equal(decode_image(png), img)
    jpg = encode_jpeg(img, quality=95)
    assert jpg[:3] == b"\xff\xd8\xff" and _close(decode_image(jpg), img, tol=8)
    webp = encode_webp(img, quality=90)
    assert sniff_format(webp) == "webp" and decode_image(webp).shape == img.shape
    for data in (png, jpg, webp):
        with Image.open(io.BytesIO(data)) as im:
            assert not im.getexif()
            assert "icc_profile" not in im.info


def test_encode_png_gray_bool_and_uint16() -> None:
    gray = np.arange(256, dtype=np.uint8).reshape(16, 16)
    assert np.array_equal(np.asarray(Image.open(io.BytesIO(encode_png(gray)))), gray)
    mask = np.zeros((8, 8), bool)
    mask[2:5, 2:5] = True
    decoded = np.asarray(Image.open(io.BytesIO(encode_png(mask))))
    assert set(np.unique(decoded)) == {0, 255}
    depth = (np.arange(64, dtype=np.uint16) * 1000).reshape(8, 8)
    with Image.open(io.BytesIO(encode_png(depth))) as im:
        assert im.mode.startswith("I")
        assert np.array_equal(np.asarray(im).astype(np.uint16), depth)


def test_encode_jpeg_composites_rgba_and_validates() -> None:
    rgba = np.zeros((10, 10, 4), np.uint8)
    out = decode_image(encode_jpeg(rgba))
    assert out.min() > 245  # transparent → white
    with pytest.raises(ValueError):
        encode_jpeg(np.zeros((10, 10, 3), np.float32))
    with pytest.raises(ValueError):
        encode_jpeg(np.zeros((10, 10, 3), np.uint8), quality=0)
    with pytest.raises(ValueError):
        encode_png(np.zeros((10, 10, 5), np.uint8))
    with pytest.raises(ValueError):
        encode_webp(np.zeros((0, 10, 3), np.uint8))


def test_make_thumbnail() -> None:
    img = np.zeros((300, 1200, 3), np.uint8)
    thumb = make_thumbnail(img, 384)
    assert thumb.shape == (96, 384, 3)
    small = np.zeros((100, 50, 3), np.uint8)
    copy = make_thumbnail(small, 384)
    assert copy.shape == small.shape and copy is not small
    assert make_thumbnail(np.zeros((40, 400), np.uint8), 100).shape == (10, 100)
    with pytest.raises(ValueError):
        make_thumbnail(img, 0)
    with pytest.raises(ValueError):
        make_thumbnail(np.zeros((0, 5, 3), np.uint8))
