"""app.imaging.label: "AI preview" badge and XMP provenance (ARCHITECTURE §2.12, §5.8, DV-FR-70/73)."""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
from datetime import UTC, datetime

import numpy as np
import pytest
from PIL import Image

from app.imaging.io import decode_image, encode_jpeg, encode_png, encode_webp
from app.imaging.label import (
    AI_PREVIEW,
    AR_PREVIEW,
    DIGITAL_SOURCE_TYPE_AI,
    apply_label,
    build_xmp,
    embed_provenance,
    read_provenance,
)


def _badge_region(original: np.ndarray, labeled: np.ndarray) -> tuple[int, int, int, int]:
    changed = np.any(original != labeled, axis=2)
    ys, xs = np.nonzero(changed)
    assert ys.size, "the label did not change any pixel"
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _luminance(rgb: np.ndarray) -> np.ndarray:
    c = rgb.astype(np.float64) / 255.0
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * lin[..., 0] + 0.7152 * lin[..., 1] + 0.0722 * lin[..., 2]


def _contrast(l1: float, l2: float) -> float:
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


# ---------------------------------------------------------------------------------------------
# apply_label
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("value", [255, 0, 128])
def test_label_geometry_and_placement(value: int) -> None:
    img = np.full((768, 1024, 3), value, np.uint8)
    out = apply_label(img)
    assert out.shape == img.shape and out.dtype == np.uint8 and out is not img
    assert (img == value).all()  # input untouched
    x0, y0, x1, y1 = _badge_region(img, out)
    short = 768
    badge_h = y1 - y0
    assert abs(badge_h - round(0.032 * short)) <= 2  # ≈ 3.2 % of the short side
    margin = round(0.015 * short)
    assert abs((768 - y1) - margin) <= 2 and abs((1024 - x1) - margin) <= 2  # bottom-right, 1.5 % margin
    assert x0 > 1024 * 0.6 and y0 > 768 * 0.9  # only the corner is touched


def test_label_min_height_on_small_images() -> None:
    img = np.full((300, 400, 3), 200, np.uint8)
    x0, y0, x1, y1 = _badge_region(img, apply_label(img))
    assert y1 - y0 >= 18 - 1  # min 18 px


@pytest.mark.parametrize(("bg", "name"), [(255, "white"), (0, "black"), (127, "gray")])
def test_label_is_legible_on_any_background(bg: int, name: str) -> None:
    img = np.full((720, 1280, 3), bg, np.uint8)
    out = apply_label(img)
    x0, y0, x1, y1 = _badge_region(img, out)
    badge = out[y0:y1, x0:x1]
    lum = _luminance(badge)
    text = lum >= np.percentile(lum, 97)  # the white glyph strokes
    plate = lum <= np.percentile(lum, 40)  # the dark badge plate
    assert text.sum() > 20
    ratio = _contrast(float(lum[text].mean()), float(lum[plate].mean()))
    assert ratio >= 4.5, f"text/badge contrast {ratio:.1f} on {name}"
    # the badge stands out from its surroundings on every background (dark plate or light rim)
    surround = _luminance(img[y0:y1, max(0, x0 - 40) : x0 - 2])
    assert abs(float(lum.mean()) - float(surround.mean())) > 0.03 or lum.max() - surround.max() > 0.1


def test_label_on_busy_photo() -> None:
    rng = np.random.default_rng(0)
    img = (rng.random((600, 800, 3)) * 255).astype(np.uint8)
    out = apply_label(img)
    x0, y0, x1, y1 = _badge_region(img, out)
    lum = _luminance(out[y0:y1, x0:x1])
    text = lum >= np.percentile(lum, 97)
    plate = lum <= np.percentile(lum, 40)
    assert _contrast(float(lum[text].mean()), float(lum[plate].mean())) >= 4.5


def test_ar_preview_text_differs() -> None:
    img = np.full((480, 640, 3), 90, np.uint8)
    ai, ar = apply_label(img), apply_label(img, AR_PREVIEW)
    assert not np.array_equal(ai, ar)
    assert np.array_equal(apply_label(img, AI_PREVIEW), ai)
    assert np.array_equal(apply_label(img, ""), ai)  # empty → default text


def test_label_tiny_and_rgba_images() -> None:
    tiny = np.full((24, 30, 3), 50, np.uint8)
    out = apply_label(tiny)
    assert out.shape == tiny.shape and not np.array_equal(out, tiny)
    one = apply_label(np.zeros((1, 1, 3), np.uint8))
    assert one.shape == (1, 1, 3)
    rgba = np.zeros((200, 300, 4), np.uint8)  # fully transparent
    lab = apply_label(rgba)
    assert lab.shape == (200, 300, 4)
    x0, y0, x1, y1 = _badge_region(rgba[..., :3], lab[..., :3])
    assert lab[y0 + (y1 - y0) // 2, x0 + (x1 - x0) // 2, 3] > 150  # badge made (mostly) opaque
    assert (lab[:100, :100, 3] == 0).all()


def test_label_unicode_text_is_printable() -> None:
    img = np.full((400, 600, 3), 30, np.uint8)
    assert not np.array_equal(apply_label(img, "AI preview \u2014 draft…"), img)


def test_label_validation() -> None:
    with pytest.raises(ValueError):
        apply_label(np.zeros((10, 10), np.uint8))
    with pytest.raises(ValueError):
        apply_label(np.zeros((10, 10, 3), np.float32))
    with pytest.raises(ValueError):
        apply_label(np.zeros((0, 10, 3), np.uint8))


# ---------------------------------------------------------------------------------------------
# provenance
# ---------------------------------------------------------------------------------------------
_META = {
    "generator": "Decor Visualizer",
    "model": "qwen-image-edit-2511",
    "mode": "catalog",
    "created": "2026-10-05T08:30:00Z",
    "image_id": "a1b2c3",
    "seed": 42,
}


def _image() -> np.ndarray:
    yy, xx = np.mgrid[0:60, 0:80]
    return np.dstack([xx * 3, yy * 4, (xx + yy) * 2]).astype(np.uint8)


@pytest.mark.parametrize("fmt", ["png", "jpeg", "webp"])
def test_provenance_round_trip(fmt: str) -> None:
    img = _image()
    data = {"png": encode_png, "jpeg": encode_jpeg, "webp": encode_webp}[fmt](img)
    out = embed_provenance(data, fmt, _META)
    prov = read_provenance(out)
    assert prov is not None
    assert prov["digital_source_type"] == DIGITAL_SOURCE_TYPE_AI
    assert prov["digital_source_type"] == "http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia"
    assert prov["creator_tool"] == "Decor Visualizer" and prov["generator"] == "Decor Visualizer"
    assert prov["model"] == "qwen-image-edit-2511" and prov["mode"] == "catalog"
    assert prov["create_date"] == "2026-10-05T08:30:00Z" == prov["created"]
    assert prov["image_id"] == "a1b2c3" and prov["seed"] == "42"
    assert prov["label"] == "AI preview"
    # pixels untouched and the file still opens everywhere
    assert np.array_equal(decode_image(out), decode_image(data))
    with Image.open(io.BytesIO(out)) as im:
        im.load()
        assert im.size == (80, 60)
        assert "xmp" in im.info or "XML:com.adobe.xmp" in im.info
    assert read_provenance(data) is None


def test_provenance_png_chunk_and_jpeg_segment_layout() -> None:
    png = embed_provenance(encode_png(_image()), "png", _META)
    assert png.index(b"iTXt") < png.index(b"IDAT")
    assert b"XML:com.adobe.xmp\x00" in png
    jpeg = embed_provenance(encode_jpeg(_image()), "jpg", _META)
    app1 = jpeg.index(b"\xff\xe1")
    assert jpeg[app1 + 4 : app1 + 4 + 29] == b"http://ns.adobe.com/xap/1.0/\x00"
    assert jpeg.index(b"JFIF") < app1 < jpeg.index(b"\xff\xda")  # after JFIF APP0, before the scan


def test_provenance_replaces_existing_packet() -> None:
    for fmt, enc in (("png", encode_png), ("jpeg", encode_jpeg), ("webp", encode_webp)):
        once = embed_provenance(enc(_image()), fmt, _META)
        twice = embed_provenance(once, fmt, {**_META, "mode": "recolor"})
        assert twice.count(b"<x:xmpmeta") == 1
        assert read_provenance(twice)["mode"] == "recolor"


def test_provenance_jpeg_keeps_exif_first() -> None:
    exif = Image.Exif()
    exif[0x010F] = "Cam"
    buf = io.BytesIO()
    Image.fromarray(_image()).save(buf, format="JPEG", exif=exif.tobytes())
    out = embed_provenance(buf.getvalue(), "jpeg", _META)
    assert out.index(b"Exif\x00") < out.index(b"http://ns.adobe.com/xap/1.0/")
    with Image.open(io.BytesIO(out)) as im:
        assert im.getexif()[0x010F] == "Cam"


def test_provenance_escapes_and_defaults() -> None:
    meta = {"model": 'A&B <x> "q" ü', "notes": {"zones": ["wall", "floor"]}, "flag": True, "skip": None,
            "bad key!": "ignored", "created": datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)}
    out = embed_provenance(encode_png(_image()), None, meta)
    prov = read_provenance(out)
    assert prov["model"] == 'A&B <x> "q" ü'
    assert prov["notes"] == '{"zones":["wall","floor"]}'
    assert prov["flag"] == "true"
    assert "skip" not in prov and "bad key!" not in prov
    assert prov["create_date"] == "2026-01-02T03:04:05Z"
    # the packet is well-formed XML with the IPTC namespace
    packet = build_xmp({"digital_source_type": "compositeWithTrainedAlgorithmicMedia"})
    root = ET.fromstring(packet[packet.index(b"<x:xmpmeta") : packet.index(b"</x:xmpmeta>") + 12])
    desc = root.find(".//{http://www.w3.org/1999/02/22-rdf-syntax-ns#}Description")
    assert desc is not None
    dst = desc.attrib["{http://iptc.org/std/Iptc4xmpExt/2008-02-29/}DigitalSourceType"]
    assert dst == "http://cv.iptc.org/newscodes/digitalsourcetype/compositeWithTrainedAlgorithmicMedia"
    created = desc.attrib["{http://ns.adobe.com/xap/1.0/}CreateDate"]
    assert created.endswith("Z") and datetime.fromisoformat(created.replace("Z", "+00:00")).year >= 2026


def test_provenance_label_field_for_ar_captures() -> None:
    out = embed_provenance(encode_png(_image()), "png", {"label": AR_PREVIEW, "mode": "ar_screenshot"})
    assert read_provenance(out)["label"] == "AR preview"


def test_provenance_rejects_bad_input() -> None:
    png = encode_png(_image())
    with pytest.raises(ValueError):
        embed_provenance(png, "jpeg", _META)  # format mismatch
    with pytest.raises(ValueError):
        embed_provenance(b"GIF89a....", None, _META)
    with pytest.raises(ValueError):
        embed_provenance(png[:30], "png", _META)  # truncated chunk
    with pytest.raises(ValueError):
        embed_provenance(b"\xff\xd8\xff\xe0\x00", "jpeg", _META)
    assert read_provenance(b"no xmp here") is None
    assert read_provenance(b"<x:xmpmeta broken") is None
    assert read_provenance(b"<x:xmpmeta><unclosed></x:xmpmeta>") is None
