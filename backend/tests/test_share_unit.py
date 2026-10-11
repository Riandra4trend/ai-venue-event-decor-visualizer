"""B7 unit tests: text cleaning, vote summary math, signed-URL expiry, link status/expiry rules, QR codes,
JSON parsing helpers and the bilingual registration of every error code the package raises."""

from __future__ import annotations

import ast
import io
from datetime import timedelta
from pathlib import Path
from string import Formatter
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from PIL import Image

from app.core.config import BACKEND_DIR
from app.core.errors import ValidationFailed
from app.core.i18n import load_message_modules, messages_snapshot, t
from app.core.timeutil import utcnow
from app.db.models import ShareLink
from app.services.share.common import (
    URL_TTL_BUCKET_SEC,
    area_previews,
    clean_text,
    excerpt,
    localized,
    scene_palette,
    share_url_expiry,
    share_url_ttl,
    string_ids,
)
from app.services.share.links import link_status, qr_png, resolve_expiry
from app.services.share.votes import VoteRow, rating_average, summarize


# ---------------------------------------------------------------------------------------------
# text
# ---------------------------------------------------------------------------------------------
def test_clean_text_multiline():
    raw = "  Hai\r\n\r\n\r\n\r\nbunga\tmerah\u0000\u0007 ‮evil‬\r\n emoji 👨‍👩‍👧  "
    assert clean_text(raw) == "Hai\n\nbunga merah evil\n emoji 👨‍👩‍👧"
    assert clean_text("é") == "é"  # NFC
    assert clean_text("a b") == "a\nb"
    assert clean_text(" \u0000 \n\t") == ""


def test_clean_text_single_line_and_excerpt():
    assert clean_text("  Ibu \n\t Sari⁦ ", multiline=False) == "Ibu Sari"
    assert clean_text("﻿Ayu", multiline=False) == "Ayu"
    assert excerpt("one\ntwo   three") == "one two three"
    long = "x" * 300
    assert excerpt(long, 50) == "x" * 49 + "…" and len(excerpt(long, 50)) == 50
    huge = "a" * 60_000
    assert clean_text(huge) is huge  # left to the length validation


# ---------------------------------------------------------------------------------------------
# votes
# ---------------------------------------------------------------------------------------------
def _scene(scene_id: str, label: str, status: str = "client_visible") -> SimpleNamespace:
    return SimpleNamespace(id=scene_id, label=label, name=f"Option {label}", status=status)


def _row(scene: str, voter: str, *, preferred: bool = False, rating: int | None = None, name: str | None = None,
         role: str = "couple") -> VoteRow:
    return VoteRow(scene_id=scene, voter_id=voter, name=name or voter, role=role, preferred=preferred, rating=rating,
                   share_link_id="L1", share_link_label="Family")


@pytest.mark.parametrize(
    ("ratings", "expected"),
    [([], None), ([5], 5.0), ([4, 5], 4.5), ([5, 4, 4], 4.33), ([5, 5, 4], 4.67), ([1, 2], 1.5), ([3, 4, 4, 4], 3.75),
     ([1, 1, 2], 1.33), ([2, 2, 1], 1.67)],
)
def test_rating_average_rounds_half_up(ratings, expected):
    assert rating_average(ratings) == expected


def test_rating_average_half_up_not_bankers():
    # 0.125 → banker's rounding would give 0.12; half-up gives 0.13 (scaled: 1,1,1,1,1,1,1,2 / 8 = 1.125)
    assert rating_average([1, 1, 1, 1, 1, 1, 1, 2]) == 1.13


def test_summarize_counts_orders_and_leaders():
    scenes = [_scene("a", "A"), _scene("c", "C"), _scene("e", "E")]
    rows = [
        _row("a", "v1", preferred=True, rating=5, name="Ayu"),
        _row("a", "v2", rating=4, name="budi"),
        _row("a", "v3", preferred=True, rating=4, name="Ibu Sari", role="parent"),
        _row("c", "v2", preferred=True, rating=4, name="budi"),
        _row("c", "v4", name="Empty vote"),  # neither preferred nor rating: ignored
        _row("x", "v1", preferred=True, rating=1),  # scene not listed: ignored
    ]
    result = summarize(scenes, rows, registered_voters=7)
    a, c, e = result["scenes"]
    assert (a["preferred_count"], a["rating_avg"], a["rating_count"]) == (2, 4.33, 3)
    assert [v["name"] for v in a["voters"]] == ["Ayu", "Ibu Sari", "budi"]
    assert a["voters"][1] == {"name": "Ibu Sari", "role": "parent", "preferred": True, "rating": 4}
    assert (c["preferred_count"], c["rating_avg"], c["rating_count"]) == (1, 4.0, 1)
    assert e == {"scene_id": "e", "label": "E", "name": "Option E", "preferred_count": 0, "rating_avg": None,
                 "rating_count": 0, "voters": []}
    assert result["totals"] == {"voters": 3, "registered_voters": 7, "preferred_votes": 3, "ratings": 4,
                                "leading_scene_ids": ["a"]}
    assert "status" not in a and "voter_id" not in a["voters"][0]

    vendor = summarize(scenes, rows, registered_voters=7, vendor=True)
    assert vendor["scenes"][0]["status"] == "client_visible"
    assert vendor["scenes"][0]["voters"][0]["voter_id"] == "v1"
    assert vendor["scenes"][0]["voters"][0]["share_link_label"] == "Family"


def test_summarize_ties_and_empty():
    scenes = [_scene("a", "A"), _scene("b", "B"), _scene("c", "C")]
    tie = summarize(scenes, [_row("a", "v1", preferred=True, rating=4), _row("c", "v2", preferred=True, rating=4)],
                    registered_voters=2)
    assert tie["totals"]["leading_scene_ids"] == ["a", "c"]
    rating_breaks_tie = summarize(
        scenes, [_row("a", "v1", preferred=True, rating=3), _row("c", "v2", preferred=True, rating=5)],
        registered_voters=2)
    assert rating_breaks_tie["totals"]["leading_scene_ids"] == ["c"]
    ratings_only = summarize(scenes, [_row("b", "v1", rating=2), _row("c", "v2", rating=5)], registered_voters=2)
    assert ratings_only["totals"]["leading_scene_ids"] == ["c"]
    empty = summarize(scenes, [], registered_voters=0)
    assert empty["totals"] == {"voters": 0, "registered_voters": 0, "preferred_votes": 0, "ratings": 0,
                               "leading_scene_ids": []}
    unknown_role = summarize(scenes, [_row("a", "v1", preferred=True, role="alien")], registered_voters=1)
    assert unknown_role["scenes"][0]["voters"][0]["role"] == "other"


# ---------------------------------------------------------------------------------------------
# signed URLs, links
# ---------------------------------------------------------------------------------------------
def test_share_url_expiry_covers_a_session_and_is_bucketed():
    now = 1_790_000_123
    expiry = share_url_expiry(now)
    assert expiry % URL_TTL_BUCKET_SEC == 0
    assert 12 * 3600 <= expiry - now < 13 * 3600
    # every second of the same hour gives the same expiry → identical URLs
    hour_start = (now // 3600) * 3600
    assert {share_url_expiry(hour_start + s) for s in (1, 600, 3599)} == {share_url_expiry(hour_start + 1)}
    assert share_url_ttl(now) == expiry - now


def test_link_status_and_expiry_resolution():
    now = utcnow()
    link = ShareLink(token="t" * 43, event_id="e", org_id="o")
    assert link_status(link, now) == "active"
    link.expires_at = now - timedelta(seconds=1)
    assert link_status(link, now) == "expired"
    link.revoked_at = now
    assert link_status(link, now) == "revoked"

    assert resolve_expiry(None, None, now=now) is None
    assert resolve_expiry(7, None, now=now) == now + timedelta(days=7)
    at = now + timedelta(days=365, hours=23)
    assert resolve_expiry(None, at, now=now) == at
    for bad in (now, now - timedelta(days=1), now + timedelta(days=367)):
        with pytest.raises(ValidationFailed) as info:
            resolve_expiry(None, bad, now=now)
        assert info.value.code == "share.invalid_expiry" and info.value.params == {"max_days": 365}
    naive = (now + timedelta(days=2)).replace(tzinfo=None)
    assert resolve_expiry(None, naive, now=now) == now + timedelta(days=2)


@pytest.mark.parametrize("size", [128, 333, 512, 1024])
def test_qr_png_round_trip(size):
    data = "https://decor.example.id/s/" + "Ab3_-" * 9
    png = qr_png(data, size)
    image = Image.open(io.BytesIO(png))
    assert image.format == "PNG" and image.size[0] == image.size[1] <= size
    decoded, _points, _ = cv2.QRCodeDetector().detectAndDecode(np.array(image.convert("L")))
    assert decoded == data


# ---------------------------------------------------------------------------------------------
# JSON helpers
# ---------------------------------------------------------------------------------------------
def test_json_helpers_are_defensive():
    data = {"area_previews": {"p1": {"image_id": "i1"}, "p2": "i2", "p3": {"image_id": None}, 4: {"image_id": "x"},
                              "p5": ["i5"]}}
    assert area_previews(data) == {"p1": "i1", "p2": "i2"}
    assert area_previews(None) == {} and area_previews({"area_previews": []}) == {}
    assert scene_palette({"palette": ["b3001b", "#fff", "nope", "#FFFFFF"]}) == ["#B3001B", "#FFFFFF"]
    assert scene_palette({"palette": []}, [{"hex": "#123456"}, {"hex": "zzz"}]) == ["#123456"]
    assert scene_palette(None) == []
    assert string_ids(["a", "a", 3, None, "", "b"]) == ["a", "b"]
    assert localized({"en": "Red", "id": "Merah"}, "id") == "Merah"
    assert localized({"en": "Red", "id": ""}, "id") == "Red"
    assert localized({}, "en") is None and localized(None, "en") is None and localized("Plain", "en") == "Plain"


# ---------------------------------------------------------------------------------------------
# i18n
# ---------------------------------------------------------------------------------------------
_ERROR_CLASSES = {"AppError", "BadRequest", "Unauthorized", "Forbidden", "NotFound", "Conflict", "Gone",
                  "ValidationFailed", "PayloadTooLarge", "UnsupportedMedia", "RateLimited", "ProviderUnavailable"}
_SOURCES = [BACKEND_DIR / "app" / "api" / "routers" / "share.py", *(BACKEND_DIR / "app" / "services" / "share")
            .glob("*.py")]


def _raised_codes() -> set[str]:
    codes: set[str] = set()
    for path in _SOURCES:
        for node in ast.walk(ast.parse(Path(path).read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
            if name in _ERROR_CLASSES and node.args and isinstance(node.args[0], ast.Constant):
                codes.add(str(node.args[0].value))
    return codes


def test_every_share_error_code_is_bilingual():
    load_message_modules()
    catalogue = messages_snapshot()
    codes = _raised_codes()
    assert {"share.pin_invalid", "share.pin_locked", "share.too_many_voters", "share.no_proposal",
            "share.link_not_found", "share.scene_not_found", "share.image_not_found"} <= codes
    for code in sorted(codes):
        assert code in catalogue, code
        texts = catalogue[code]
        assert texts.get("en") and texts.get("id"), code
        fields = {loc: sorted({f for _, f, _, _ in Formatter().parse(text) if f}) for loc, text in texts.items()}
        assert fields["en"] == fields["id"], code
    # stale-credential codes are recognisable by the frontend (voter / session / pin)
    for code in ("share.pin_invalid", "share.pin_locked", "share.pin_required", "share.session_invalid",
                 "share.voter_required"):
        assert any(word in code for word in ("voter", "session", "pin"))
    assert t("share.change_request_version", "en", text="x") == "Change request: x"
    assert t("share.change_request_version", "id", text="x") == "Permintaan perubahan: x"
