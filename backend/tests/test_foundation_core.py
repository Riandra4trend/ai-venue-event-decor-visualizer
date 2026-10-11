"""Core utilities: enums (vs. the doc), i18n, ids, time, rate limiter, audit, hooks, schemas, DB types."""

from __future__ import annotations

import re
import threading
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from enum import Enum

import pytest
from pydantic import BaseModel, ValidationError

from app.core.audit import audit, to_jsonable
from app.core.config import REPO_DIR
from app.core.enums import ALL_ENUMS, ENUM_LABELS, PROTECTED_ZONE_LABELS, Role, ZoneLabel, enum_label
from app.core.hooks import on_startup, registered_hooks, run_startup_hooks, unregister_hook
from app.core.i18n import (
    labels,
    load_message_modules,
    match_locale,
    normalize_locale,
    parse_accept_language,
    register_messages,
    t,
)
from app.core.ids import is_id, new_id, new_numeric_code, new_token, slugify
from app.core.ratelimit import RateLimiter
from app.core.timeutil import ensure_utc, get_zone, is_valid_timezone, parse_iso, to_iso, today_in, utcnow
from app.db.models import AuditLog, Job, OrgCounter, Organization
from app.db.session import session_scope
from app.schemas.common import HexColor, I18nText, OrgSettings, Quat, Vec2, Vec3


# ---------------------------------------------------------------------------------------------
# enums
# ---------------------------------------------------------------------------------------------
def _doc_enums() -> dict[str, list[str]]:
    text = (REPO_DIR / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    section = text[text.index("### 2.4 Enums") : text.index("### 2.5 Errors")]
    section = re.sub(r"\(structure-protected[^)]*\)", "", section)
    entries: dict[str, list[str]] = {}
    for chunk in re.split(r"\n\* ", section)[1:]:
        flat = " ".join(line.strip() for line in chunk.splitlines())
        for part in flat.split(" ; "):
            name, _, values = part.partition(":")
            entries[name.strip()] = [v.strip() for v in values.split(",") if v.strip()]
    return entries


def test_enums_match_architecture_doc():
    doc = _doc_enums()
    assert set(doc) == set(ALL_ENUMS)
    for name, values in doc.items():
        assert [m.value for m in ALL_ENUMS[name]] == values, name


def test_every_enum_value_has_bilingual_labels():
    for name, enum_cls in ALL_ENUMS.items():
        assert set(ENUM_LABELS[name]) == {m.value for m in enum_cls}, name
        for value, entry in ENUM_LABELS[name].items():
            assert entry["en"].strip() and entry["id"].strip(), (name, value)
    assert enum_label("Role", "owner", "id") == "Pemilik"
    assert enum_label(Role, "owner", "en") == "Owner"
    assert enum_label("Role", "unknown") == "unknown"


def test_enum_behaviour():
    assert Role.owner == "owner" and Role.OWNER is Role.owner
    assert Role("designer") is Role.designer
    assert Role.has("crew") and not Role.has("admin")
    assert ZoneLabel.values()[:3] == ["wall", "ceiling", "floor"]
    assert PROTECTED_ZONE_LABELS == {"wall", "ceiling", "window", "door", "pillar"}
    with pytest.raises(AttributeError):
        _ = Role.ADMIN


# ---------------------------------------------------------------------------------------------
# i18n
# ---------------------------------------------------------------------------------------------
def test_translation_fallbacks_and_params():
    register_messages({"test.greeting": {"en": "Hello {name}", "id": "Halo {name}"}, "test.only_en": {"en": "Only"}})
    assert t("test.greeting", "id", name="Ayu") == "Halo Ayu"
    assert t("test.greeting", "en-US", name="Ayu") == "Hello Ayu"
    assert t("test.only_en", "id") == "Only"
    assert t("test.missing.key", "id") == "test.missing.key"
    assert t("test.greeting", "en") == "Hello {name}"  # missing params never raise
    assert t("test.greeting", "en", other=1) == "Hello {name}"
    assert labels("test.greeting", name="X") == {"id": "Halo X", "en": "Hello X"}
    with pytest.raises(ValueError):
        register_messages({"test.bad": {"fr": "Bonjour"}})


def test_locale_helpers():
    assert match_locale("en_GB") == "en" and match_locale("ID") == "id" and match_locale("in") == "id"
    assert match_locale("fr") is None and match_locale("") is None and match_locale("e n") is None
    assert normalize_locale("fr") == "id" and normalize_locale("fr", default="en") == "en"
    assert parse_accept_language("fr-CH, fr;q=0.9, en;q=0.8, id;q=0.7") == "en"
    assert parse_accept_language("id-ID,id;q=0.9,en-US;q=0.8") == "id"
    assert parse_accept_language("en;q=0, de") is None
    assert parse_accept_language("en;q=abc") is None
    assert parse_accept_language(None) is None


def test_message_modules_are_loaded_and_registered(tmp_path):
    imported = load_message_modules()
    assert all(name.startswith("app.i18n.") for name in imported)
    assert load_message_modules("app.no_such_package") == []


# ---------------------------------------------------------------------------------------------
# ids & time
# ---------------------------------------------------------------------------------------------
def test_ids_and_tokens():
    ident = new_id()
    assert is_id(ident) and len(ident) == 32 and not is_id("xyz") and not is_id(None)
    token = new_token(32)
    assert len(token) >= 43 and re.fullmatch(r"[A-Za-z0-9_\-]+", token)
    assert new_token() != new_token()
    with pytest.raises(ValueError):
        new_token(8)
    code = new_numeric_code(6)
    assert len(code) == 6 and code.isdigit()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Ballroom Melati – Jakarta", "ballroom-melati-jakarta"),
        ("Café Ümlaut", "cafe-umlaut"),
        ("  --  ", "item"),
        ("漢字", "item"),
        ("A" * 100, "a" * 60),
        (None, "item"),
    ],
)
def test_slugify(text, expected):
    assert slugify(text) == expected


def test_time_helpers():
    now = utcnow()
    assert now.tzinfo is UTC
    naive = datetime(2026, 1, 1, 12, 0)
    assert ensure_utc(naive) == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    jakarta = datetime(2026, 1, 1, 19, 0, tzinfo=timezone(timedelta(hours=7)))
    assert ensure_utc(jakarta) == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    assert ensure_utc(None) is None
    assert to_iso(naive) == "2026-01-01T12:00:00Z" and to_iso(None) is None
    assert parse_iso("2026-01-01T12:00:00Z") == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    assert parse_iso("") is None
    assert is_valid_timezone("Asia/Jakarta") and not is_valid_timezone("Nowhere/City") and not is_valid_timezone(None)
    assert str(get_zone("Nowhere/City")) == "Asia/Jakarta"
    assert isinstance(today_in("Asia/Jakarta"), date)


def test_utc_datetime_columns_are_aware_on_sqlite(db):
    job = Job(type="x", payload={}, max_attempts=1, run_after=datetime(2026, 5, 1, 10, 0))
    db.add(job)
    db.commit()
    db.expire_all()
    loaded = db.get(Job, job.id)
    assert loaded.run_after == datetime(2026, 5, 1, 10, 0, tzinfo=UTC)
    assert loaded.created_at.tzinfo is not None and loaded.updated_at >= loaded.created_at
    # aware non-UTC input is converted, so comparisons stay correct
    loaded.run_after = datetime(2026, 5, 1, 17, 0, tzinfo=timezone(timedelta(hours=7)))
    db.commit()
    db.expire_all()
    assert db.get(Job, job.id).run_after == datetime(2026, 5, 1, 10, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------------------------
# rate limiter
# ---------------------------------------------------------------------------------------------
def test_sliding_window():
    limiter = RateLimiter(window_sec=60)
    assert [limiter.hit("k", 3, now=t)[0] for t in (0.0, 1.0, 2.0)] == [True, True, True]
    allowed, retry_after = limiter.hit("k", 3, now=10.0)
    assert not allowed and retry_after == 50
    assert limiter.hit("other", 3, now=10.0)[0]  # keys are independent
    assert limiter.hit("k", 3, now=60.5)[0]  # first hit left the window
    assert limiter.remaining("other", 3) >= 0
    limiter.reset("k")
    assert limiter.hit("k", 1, now=61.0)[0] and not limiter.hit("k", 1, now=61.5)[0]
    assert not limiter.hit("zero", 0, now=0.0)[0]


def test_rate_limiter_is_thread_safe_and_bounded():
    limiter = RateLimiter(window_sec=60, max_keys=100)
    results: list[bool] = []
    lock = threading.Lock()

    def hammer() -> None:
        for _ in range(50):
            ok, _ = limiter.hit("shared", 100)
            with lock:
                results.append(ok)

    threads = [threading.Thread(target=hammer) for _ in range(8)]
    for t_ in threads:
        t_.start()
    for t_ in threads:
        t_.join()
    assert results.count(True) == 100
    for i in range(500):
        limiter.hit(f"key-{i}", 5, now=float(i))
    assert len(limiter._hits) <= 100


# ---------------------------------------------------------------------------------------------
# audit
# ---------------------------------------------------------------------------------------------
class _Color(Enum):
    red = "red"


class _Model(BaseModel):
    a: int


def test_to_jsonable():
    data = to_jsonable(
        {
            "when": datetime(2026, 1, 1, tzinfo=UTC),
            "day": date(2026, 1, 2),
            "money": Decimal("12500000"),
            "ratio": Decimal("0.5"),
            "tags": {"b", "a"},
            "enum": _Color.red,
            "model": _Model(a=1),
            "blob": b"\x00\x01",
            "nan": float("nan"),
            "nested": [(1, 2)],
            "obj": object,
        }
    )
    assert data["when"] == "2026-01-01T00:00:00+00:00" and data["day"] == "2026-01-02"
    assert data["money"] == 12500000 and data["ratio"] == 0.5
    assert data["tags"] == ["a", "b"] and data["enum"] == "red" and data["model"] == {"a": 1}
    assert data["blob"] == "<2 bytes>" and data["nan"] is None and data["nested"] == [[1, 2]]
    assert isinstance(data["obj"], str)


def test_audit_rows(db):
    row = audit(db, action="share.create", entity_type="share_link", entity_id="s1", org_id="o1", user_id="u1",
                data={"label": "Keluarga", "at": datetime(2026, 1, 1)}, ip="10.0.0.1")
    db.commit()
    stored = db.get(AuditLog, row.id)
    assert stored.data == {"label": "Keluarga", "at": "2026-01-01T00:00:00"} and stored.actor == "user"
    with pytest.raises(ValueError):
        audit(db, action="x", entity_type="y", entity_id=None, actor="robot")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        audit(db, action="", entity_type="y", entity_id=None)


# ---------------------------------------------------------------------------------------------
# hooks
# ---------------------------------------------------------------------------------------------
def test_startup_hooks_run_in_order_and_never_raise():
    calls: list[str] = []

    @on_startup(order=1)
    def first(db) -> None:
        db.add(Organization(name="Hook Org", slug="hook-org"))
        calls.append("first")

    @on_startup
    def second() -> None:
        calls.append("second")

    @on_startup(order=0)
    def broken(db) -> None:
        raise RuntimeError("boom")

    try:
        names = registered_hooks()
        assert names.index(f"{__name__}.test_startup_hooks_run_in_order_and_never_raise.<locals>.broken") < names.index(
            f"{__name__}.test_startup_hooks_run_in_order_and_never_raise.<locals>.first"
        )
        results = run_startup_hooks()
        assert calls[:2] == ["first", "second"] or calls.index("first") < calls.index("second")
        assert any(v.startswith("error: boom") for v in results.values())
        with session_scope() as session:
            assert session.query(Organization).filter_by(slug="hook-org").count() == 1
    finally:
        for fn in (first, second, broken):
            unregister_hook(fn)


# ---------------------------------------------------------------------------------------------
# schemas
# ---------------------------------------------------------------------------------------------
class _Shapes(BaseModel):
    color: HexColor | None = None
    v2: Vec2 | None = None
    v3: Vec3 | None = None
    q: Quat | None = None


@pytest.mark.parametrize(("raw", "expected"), [("#b3001b", "#B3001B"), ("b3001b", "#B3001B"), ("#abc", "#AABBCC"), (" #FFF ", "#FFFFFF")])
def test_hex_color_normalisation(raw, expected):
    assert _Shapes(color=raw).color == expected


@pytest.mark.parametrize("raw", ["#12345", "#GGGGGG", "red", "#B3001BFF", 123])
def test_hex_color_rejects_invalid(raw):
    with pytest.raises(ValidationError):
        _Shapes(color=raw)


def test_vectors_and_quaternions():
    assert _Shapes(v3=(1, 2, 3)).v3 == [1.0, 2.0, 3.0]
    assert _Shapes(v2=[0.5, 0.25]).v2 == [0.5, 0.25]
    q = _Shapes(q=[0, 2, 0, 0]).q
    assert q == pytest.approx([0.0, 1.0, 0.0, 0.0])
    for bad in ({"v3": [1, 2]}, {"v3": [1, 2, float("nan")]}, {"v3": [1, 2, True]}, {"q": [0, 0, 0, 0]},
                {"v2": "ab"}, {"v3": [1, 2, "3"]}):
        with pytest.raises(ValidationError):
            _Shapes(**bad)


def test_org_settings_lenient_parsing():
    parsed = OrgSettings.from_stored({"gemini_mode": "off", "chair_buffer_pct": "bad", "legacy_key": 1})
    assert parsed.gemini_mode == "off" and parsed.chair_buffer_pct == 5
    assert OrgSettings.from_stored(None) == OrgSettings()
    assert I18nText(en="Hi", id="").get("id") == "Hi" and I18nText(en="Hi", id="Halo").get("id") == "Halo"


# ---------------------------------------------------------------------------------------------
# counters
# ---------------------------------------------------------------------------------------------
def test_org_counter_concurrent_increments(db):
    org = Organization(name="Counter Org", slug="counter-org")
    db.add(org)
    db.commit()
    values: list[int] = []
    lock = threading.Lock()
    barrier = threading.Barrier(8)

    def bump() -> None:
        barrier.wait()
        with session_scope() as session:
            value = OrgCounter.next_value(session, org.id, "quote", 2026)
        with lock:
            values.append(value)

    threads = [threading.Thread(target=bump) for _ in range(8)]
    for t_ in threads:
        t_.start()
    for t_ in threads:
        t_.join()
    assert sorted(values) == list(range(1, 9))
    with session_scope() as session:
        assert OrgCounter.next_value(session, org.id, "quote", 2027) == 1
