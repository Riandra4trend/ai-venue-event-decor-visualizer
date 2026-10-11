"""Shared helpers of the B8 (quotes) test-suite — ORM factories for rows owned by other packages, a small PDF
text extractor — plus the check that every error code / message of package B8 is bilingual."""

from __future__ import annotations

import ast
import base64
import io
import zlib
from pathlib import Path
from string import Formatter
from types import SimpleNamespace
from typing import Any

import numpy as np
from conftest import API, orm_event, orm_item, orm_photo, orm_scene, orm_venue

BACKEND_DIR = Path(__file__).resolve().parents[1]
B8_SOURCES = [
    BACKEND_DIR / "app" / "api" / "routers" / "quotes.py",
    BACKEND_DIR / "app" / "jobs" / "handlers" / "quotes.py",
    *sorted((BACKEND_DIR / "app" / "services" / "quotes").glob("*.py")),
]
_ERROR_CLASSES = {
    "AppError", "BadRequest", "Unauthorized", "Forbidden", "NotFound", "Conflict", "Gone", "ValidationFailed",
    "PayloadTooLarge", "UnsupportedMedia", "RateLimited", "ProviderUnavailable", "JobFailure",
}


# ---------------------------------------------------------------------------------------------
# PDF text (reportlab output: Flate or ASCII85+Flate content streams, ASCII-readable TTF subsets)
# ---------------------------------------------------------------------------------------------
def _streams(pdf: bytes):
    pos = 0
    while True:
        i = pdf.find(b"stream", pos)
        if i < 0:
            return
        if not pdf[max(0, i - 40):i].rstrip().endswith(b">>"):  # "endstream", "/BaseFont /…Bitstream…"
            pos = i + 6
            continue
        start = i + 6
        if pdf[start:start + 2] == b"\r\n":
            start += 2
        elif pdf[start:start + 1] in (b"\n", b"\r"):
            start += 1
        end = pdf.find(b"endstream", start)
        if end < 0:
            return
        yield pdf[start:end]
        pos = end + 9


def _inflate(raw: bytes) -> bytes | None:
    stripped = raw.strip()
    if stripped.endswith(b"~>"):
        try:
            return zlib.decompress(base64.a85decode(stripped[:-2]))
        except Exception:
            pass
    try:
        return zlib.decompress(raw)
    except Exception:
        return None


_ESC = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12}


def _unescape(s: bytes) -> str:
    out = bytearray()
    i = 0
    while i < len(s):
        c = s[i]
        if c == 0x5C and i + 1 < len(s):
            j, digits = i + 1, b""
            while j < len(s) and len(digits) < 3 and 0x30 <= s[j] <= 0x37:
                digits += s[j:j + 1]
                j += 1
            if digits:
                out.append(int(digits, 8) & 0xFF)
                i = j
                continue
            out.append(_ESC.get(s[i + 1], s[i + 1]))
            i += 2
            continue
        out.append(c)
        i += 1
    return out.decode("latin-1")


def _literal_strings(data: bytes) -> list[str]:
    out, i, n = [], 0, len(data)
    while i < n:
        if data[i] == 0x28:  # "("
            depth, j, buf = 1, i + 1, bytearray()
            while j < n:
                ch = data[j]
                if ch == 0x5C:
                    buf += data[j:j + 2]
                    j += 2
                    continue
                if ch == 0x28:
                    depth += 1
                elif ch == 0x29:
                    depth -= 1
                    if depth == 0:
                        break
                buf.append(ch)
                j += 1
            out.append(_unescape(bytes(buf)))
            i = j + 1
            continue
        i += 1
    return out


def pdf_text(pdf: bytes) -> str:
    """All text shown on the pages of a reportlab PDF (one string per text run, newline-separated)."""
    chunks: list[str] = []
    for raw in _streams(pdf):
        data = _inflate(raw)
        if data is None or not data.isascii() or b"BT" not in data or b"Tf" not in data:
            continue
        chunks.extend(_literal_strings(data))
    return "\n".join(chunks)


def pdf_image_count(pdf: bytes) -> int:
    return pdf.count(b"/Subtype /Image")


# ---------------------------------------------------------------------------------------------
# images in storage
# ---------------------------------------------------------------------------------------------
def jpeg(color: tuple[int, int, int] = (180, 40, 60), size: tuple[int, int] = (320, 240)) -> bytes:
    from PIL import Image

    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def png(color: tuple[int, int, int] = (40, 120, 60), size: tuple[int, int] = (320, 240)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def store(key: str, data: bytes, content_type: str = "image/jpeg") -> str:
    from app.storage import get_storage

    get_storage().put(key, data, content_type)
    return key


# ---------------------------------------------------------------------------------------------
# ORM factories (rows of other packages; the caller commits)
# ---------------------------------------------------------------------------------------------
def make_item(db: Any, org_id: str, name: str = "Red Rose Arch", *, rule: str = "per_placement",
              params: dict[str, Any] | None = None, unit: str = "pcs", price: int = 2_500_000,
              stock: int | None = None, category: str = "arch", **fields: Any) -> Any:
    return orm_item(db, org_id, name=name, category=category, unit_price=price, quantity_rule=rule,
                    quantity_params=dict(params or {}), unit=unit, stock_qty=stock, **fields)


def make_variant(db: Any, item: Any, name: str = "Merah", *, price: int | None = None, stock: int | None = None,
                 **fields: Any) -> Any:
    from app.db.models import CatalogVariant

    variant = CatalogVariant(item_id=item.id, name=name, unit_price=price, stock_qty=stock, **fields)
    db.add(variant)
    db.flush()
    return variant


def make_zone(db: Any, photo: Any, label: str, *, bbox: list[float] | None = None, size: dict[str, Any] | None = None,
              mask_key: str | None = None) -> Any:
    from app.db.models import Zone

    zone = Zone(photo_id=photo.id, label=label, mask_key=mask_key or f"orgs/x/zones/{label}-{photo.id}.png",
                bbox=list(bbox or [0.0, 0.0, 1.0, 1.0]), size=dict(size or {}), source="manual")
    db.add(zone)
    db.flush()
    return zone


def place(db: Any, scene: Any, item: Any, *, photo: Any | None = None, uv: tuple[float, float] = (0.5, 0.8),
          quantity: int = 1, variant: Any | None = None, position: list[float] | None = None,
          zone: Any | None = None, anchor: str | None = None, sort_order: int = 0) -> Any:
    from app.db.models import PlacedItem

    if photo is not None:
        placed = PlacedItem(scene_id=scene.id, catalog_item_id=item.id, variant_id=variant.id if variant else None,
                            space="photo", photo_id=photo.id, zone_id=zone.id if zone else None,
                            position=list(position or uv), rotation=[0.0], scale=[1.0, 1.0, 1.0],
                            quantity=quantity, sort_order=sort_order)
    else:
        placed = PlacedItem(scene_id=scene.id, catalog_item_id=item.id, variant_id=variant.id if variant else None,
                            space="venue3d", zone_id=zone.id if zone else None, anchor=anchor,
                            position=list(position or [0.0, 0.0, 0.0]), quantity=quantity, sort_order=sort_order)
    db.add(placed)
    db.flush()
    return placed


def make_brief(db: Any, org_id: str, scene: Any, structured: dict[str, Any]) -> Any:
    from app.db.models import DesignBrief

    brief = DesignBrief(org_id=org_id, event_id=scene.event_id, scene_id=scene.id, structured=structured,
                        source="manual")
    db.add(brief)
    db.flush()
    scene.brief_id = brief.id
    return brief


def set_measurements(scene: Any, **values: Any) -> None:
    data = dict(scene.data or {})
    data["measurements"] = {**dict(data.get("measurements") or {}), **values}
    scene.data = data


def approve(db: Any, event: Any, scene: Any) -> None:
    scene.status = "approved"
    event.approved_scene_id = scene.id
    db.flush()


def make_world(db: Any, org_id: str, *, guest_count: int = 300, approved: bool = True,
               dims: dict[str, Any] | None = None, shots: tuple[str, ...] = ("aisle", "pelaminan"),
               **event_fields: Any) -> SimpleNamespace:
    """Venue (+ photos), client, event and option A of *org_id* (approved by default)."""
    venue = orm_venue(db, org_id, dimensions=dict(dims or {}))
    photos = {
        shot: orm_photo(db, venue, org_id, shot_type=shot, sort_order=index, width=1024, height=768)
        for index, shot in enumerate(shots)
    }
    event = orm_event(db, org_id, venue, guest_count=guest_count, **event_fields)
    scene = orm_scene(db, event)
    if approved:
        approve(db, event, scene)
    return SimpleNamespace(venue=venue, photos=photos, event=event, scene=scene)


def create_bom(client: Any, actor: Any, event_id: str, scene_id: str | None = None, **headers: str) -> Any:
    body = {"scene_id": scene_id} if scene_id else None
    return client.post(f"{API}/events/{event_id}/bom", json=body, headers={**actor.headers, **headers})


def line_of(bom: dict[str, Any], description: str) -> dict[str, Any]:
    matches = [line for line in bom["lines"] if line["description"] == description]
    assert len(matches) == 1, [line["description"] for line in bom["lines"]]
    return matches[0]


def rgb(width: int = 320, height: int = 240, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.integers(0, 255, size=(height, width, 3), dtype=np.uint8)


# ---------------------------------------------------------------------------------------------
# contract: every B8 code and message is bilingual
# ---------------------------------------------------------------------------------------------
_MESSAGE_PREFIXES = ("bom.formula.", "bom.warning.", "bom.arrangements.", "bom.density.", "bom.measurement.",
                     "setup.pos.", "setup.origin.", "setup.checklist.", "proposal.template.", "pdf.", "quotes.area.")


def _raised_codes(source: str) -> set[str]:
    codes: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith(_MESSAGE_PREFIXES) \
                and not node.value.endswith("."):
            codes.add(node.value)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):  # missing_code="…" defaults
            for arg, default in zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True):
                if arg.arg == "missing_code" and isinstance(default, ast.Constant):
                    codes.add(default.value)
        if not isinstance(node, ast.Call):
            continue
        for kw in node.keywords:
            if kw.arg == "missing_code" and isinstance(kw.value, ast.Constant):
                codes.add(kw.value.value)
        func = node.func
        name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
        if name in _ERROR_CLASSES and node.args and isinstance(node.args[0], ast.Constant) \
                and isinstance(node.args[0].value, str):
            codes.add(node.args[0].value)
        if name in ("t", "_warning", "warn_once", "formula_text") and node.args \
                and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            codes.add(node.args[0].value)
        if name == "Conflict" or name == "NotFound":
            for kw in node.keywords:
                if kw.arg == "message_key" and isinstance(kw.value, ast.Constant):
                    codes.add(kw.value.value)
    return codes


def test_every_b8_code_and_message_is_bilingual() -> None:
    import app.i18n.quotes  # noqa: F401
    from app.core.i18n import messages_snapshot

    catalogue = messages_snapshot()
    codes: set[str] = set()
    for path in B8_SOURCES:
        codes |= _raised_codes(path.read_text(encoding="utf-8"))
    assert {"bom.final", "bom.no_approved_scene", "quote.not_draft", "setup.no_approved_scene",
            "bom.warning.aisle_default", "bom.formula.per_table"} <= codes
    missing = sorted(c for c in codes if c not in catalogue)
    assert not missing, f"unregistered codes: {missing}"
    from app.i18n.quotes import MESSAGES

    for key, texts in {**{c: catalogue[c] for c in codes}, **MESSAGES}.items():
        assert texts.get("en", "").strip() and texts.get("id", "").strip(), key
        names = {loc: sorted({f for _, f, _, _ in Formatter().parse(texts[loc]) if f}) for loc in ("en", "id")}
        assert names["en"] == names["id"], (key, names)


def test_pdf_text_helper_reads_reportlab_output() -> None:
    from app.services.quotes.pdf import SetupDoc, SetupDocArea, SetupItemRow, build_setup_pdf

    pdf = build_setup_pdf(SetupDoc(
        locale="en", vendor_name="Vendor (Test)", accent=None, event_name="Gala Night", header_rows=[("Date", "x")],
        origin_text="origin", progress_text="progress",
        areas=[SetupDocArea("Aisle", None, None, [SetupItemRow("[ ]", "Arch \\ (tall)", "1", "left")], [])],
    ))
    text = pdf_text(pdf)
    assert pdf.startswith(b"%PDF")
    assert "Gala Night" in text and "Arch \\ (tall)" in text and "Page 1 of 1" in text
