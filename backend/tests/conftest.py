"""Shared pytest fixtures (ARCHITECTURE §7).

Environment (set before any ``app`` module is imported): ``ENV=test``, a temporary ``DATA_DIR`` /
``DATABASE_URL`` / ``STORAGE_DIR``, ``JOBS_EAGER=true`` (``enqueue`` runs jobs inline),
``WORKER_IN_PROCESS=false``, ``GEMINI_API_KEY=""`` and ``GPU_SERVER_URL=""`` (all AI uses CPU fallbacks).
``backend/.env`` is ignored in tests.

Isolation: **every test gets its own SQLite database** (a copy of a template created once per session with
all tables + start-up hooks applied) and its own storage directory; settings, engines, storage backends and
rate-limit buckets are reset around each test. The FastAPI ``app`` is created once per session;
``app.dependency_overrides`` is cleared after each test that uses ``client``.

Fixtures: ``app``, ``client``, ``db``, ``owner``, ``make_member``, ``other_org``, ``jpeg_bytes``,
``png_bytes``, ``synth_venue``, ``synth_item``, ``create_venue``, ``upload_photo``.
"""

from __future__ import annotations

import atexit
import io
import os
import shutil
import sqlite3
import tempfile
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest

# ---------------------------------------------------------------------------------------------
# Test environment – must be configured before importing anything from `app`.
# ---------------------------------------------------------------------------------------------
_TMP_ROOT = Path(tempfile.mkdtemp(prefix="dv-tests-"))
_TEMPLATE_DB = _TMP_ROOT / "template.db"
os.environ.update(
    {
        "ENV": "test",
        "DATA_DIR": str(_TMP_ROOT / "data"),
        "DATABASE_URL": f"sqlite:///{(_TMP_ROOT / 'bootstrap.db').as_posix()}",
        "STORAGE_BACKEND": "local",
        "STORAGE_DIR": str(_TMP_ROOT / "storage"),
        "MODELS_DIR": str(_TMP_ROOT / "models"),
        "JOBS_EAGER": "true",
        "WORKER_IN_PROCESS": "false",
        "GEMINI_API_KEY": "",
        "GPU_SERVER_URL": "",
        "GPU_SERVER_TOKEN": "",
        "LOG_LEVEL": "INFO",
    }
)
atexit.register(shutil.rmtree, _TMP_ROOT, True)

DEFAULT_PASSWORD = "Password123!"
API = "/api/v1"


# ---------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Actor:
    """A signed-in user acting inside one organization."""

    user_id: str
    org_id: str
    email: str
    password: str
    role: str
    access_token: str
    refresh_token: str
    membership_id: str | None = None
    full_name: str = ""

    @property
    def headers(self) -> dict[str, str]:
        """``Authorization`` + ``X-Org-Id`` headers (a fresh dict on every access)."""
        return {"Authorization": f"Bearer {self.access_token}", "X-Org-Id": self.org_id}

    def with_org(self, org_id: str) -> Actor:
        """Same credentials, other ``X-Org-Id``."""
        return replace(self, org_id=org_id)


def _reset_auth_rate_limits() -> None:
    from app.core.ratelimit import get_limiter

    for bucket in ("auth.login", "auth.register"):
        get_limiter(bucket).reset()


def register_actor(
    client: Any,
    *,
    email: str | None = None,
    password: str = DEFAULT_PASSWORD,
    full_name: str = "Test Owner",
    org_name: str = "Test Decor",
    org_kind: str = "decorator",
    locale: str = "id",
) -> Actor:
    """Register a new organization owner through ``POST /auth/register``."""
    email = email or f"owner-{uuid.uuid4().hex[:12]}@example.com"
    response = client.post(
        f"{API}/auth/register",
        json={
            "email": email,
            "password": password,
            "full_name": full_name,
            "org_name": org_name,
            "org_kind": org_kind,
            "locale": locale,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    membership = body["memberships"][0]
    _reset_auth_rate_limits()
    return Actor(
        user_id=body["user"]["id"],
        org_id=membership["org_id"],
        email=email.lower(),
        password=password,
        role="owner",
        access_token=body["access_token"],
        refresh_token=body["refresh_token"],
        membership_id=membership["id"],
        full_name=full_name,
    )


def login_actor(client: Any, email: str, password: str, *, org_id: str, role: str, membership_id: str | None = None) -> Actor:
    """Sign in through ``POST /auth/login`` and return an :class:`Actor` for *org_id*."""
    response = client.post(f"{API}/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    body = response.json()
    _reset_auth_rate_limits()
    return Actor(
        user_id=body["user"]["id"],
        org_id=org_id,
        email=email.lower(),
        password=password,
        role=role,
        access_token=body["access_token"],
        refresh_token=body["refresh_token"],
        membership_id=membership_id,
        full_name=body["user"]["full_name"],
    )


def _default_rgb(width: int = 640, height: int = 480) -> Any:
    import numpy as np

    y, x = np.mgrid[0:height, 0:width]
    rgb = np.stack(
        [(x * 255 // max(1, width - 1)), (y * 255 // max(1, height - 1)), ((x + y) * 127 // max(1, width + height))],
        axis=-1,
    )
    return rgb.astype(np.uint8)


def _to_pil(img: Any) -> Any:
    from PIL import Image

    if img is None:
        img = _default_rgb()
    if isinstance(img, Image.Image):
        return img
    import numpy as np

    arr = np.asarray(img)
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    if arr.ndim == 2:
        return Image.fromarray(arr, mode="L")
    if arr.ndim == 3 and arr.shape[2] == 3:
        return Image.fromarray(arr, mode="RGB")
    if arr.ndim == 3 and arr.shape[2] == 4:
        return Image.fromarray(arr, mode="RGBA")
    raise ValueError(f"unsupported image shape {arr.shape}")


def _synth_function(kind: str) -> Callable[..., Any]:
    """``synth.synth_venue`` / ``synth.synth_item`` from tests/synth.py (imported lazily)."""
    import synth  # type: ignore[import-not-found]

    name = f"synth_{kind}"
    fn = getattr(synth, name, None)
    if not callable(fn):  # pragma: no cover - guards against an incomplete synth module
        raise RuntimeError(f"tests/synth.py does not define {name}()")
    return fn


# ---------------------------------------------------------------------------------------------
# ORM factories (direct database rows, no API; the caller commits)
# ---------------------------------------------------------------------------------------------
def orm_venue(db: Any, org_id: str, **fields: Any) -> Any:
    """Add a ``Venue`` owned by *org_id*."""
    from app.db.models import Venue

    venue = Venue(owner_org_id=org_id, name=fields.pop("name", "Ballroom Melati"), venue_type="ballroom", **fields)
    db.add(venue)
    db.flush()
    return venue


def orm_photo(db: Any, venue: Any, org_id: str, **fields: Any) -> Any:
    """Add a ``VenuePhoto`` of *venue* uploaded by *org_id*."""
    from app.db.models import VenuePhoto

    photo = VenuePhoto(
        venue_id=venue.id,
        org_id=org_id,
        image_key=fields.pop("image_key", f"orgs/{org_id}/venues/{venue.id}/photos/{uuid.uuid4().hex}/image.jpg"),
        width=fields.pop("width", 1024),
        height=fields.pop("height", 768),
        **fields,
    )
    db.add(photo)
    db.flush()
    return photo


def orm_event(db: Any, org_id: str, venue: Any | None = None, **fields: Any) -> Any:
    """Add a ``Client`` + ``Event`` (and a venue when none is given) for *org_id*."""
    from datetime import date

    from app.db.models import Client, Event

    venue = venue or orm_venue(db, org_id)
    client = Client(org_id=org_id, name=fields.pop("client_name", "Ayu & Budi"))
    db.add(client)
    db.flush()
    event = Event(
        org_id=org_id,
        client_id=client.id,
        venue_id=venue.id,
        name=fields.pop("name", "Wedding Ayu & Budi"),
        event_type=fields.pop("event_type", "wedding"),
        event_date=fields.pop("event_date", date(2027, 5, 1)),
        guest_count=fields.pop("guest_count", 300),
        **fields,
    )
    db.add(event)
    db.flush()
    return event


def orm_scene(db: Any, event: Any, **fields: Any) -> Any:
    """Add a ``Scene`` (option) to *event*."""
    from app.db.models import Scene

    scene = Scene(event_id=event.id, label=fields.pop("label", "A"), name=fields.pop("name", "Option A"), **fields)
    db.add(scene)
    db.flush()
    return scene


def orm_item(db: Any, org_id: str, **fields: Any) -> Any:
    """Add a ``CatalogItem`` for *org_id*."""
    from app.db.models import CatalogItem

    item = CatalogItem(
        org_id=org_id,
        name=fields.pop("name", "Red Rose Arch"),
        category=fields.pop("category", "arch"),
        unit_price=fields.pop("unit_price", 2_500_000),
        **fields,
    )
    db.add(item)
    db.flush()
    return item


# ---------------------------------------------------------------------------------------------
# application & database
# ---------------------------------------------------------------------------------------------
@pytest.fixture(scope="session")
def app() -> Any:
    """The FastAPI application (created once per session from the test settings)."""
    from app.core.config import reset_settings

    reset_settings()
    from app.main import create_app

    return create_app()


@pytest.fixture(scope="session")
def _db_template(app: Any) -> Path:
    """Template SQLite database with every table and the start-up hooks applied (built once)."""
    from app.core.config import reset_settings
    from app.core.hooks import run_startup_hooks
    from app.db.session import init_db, reset_engine

    previous = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = f"sqlite:///{_TEMPLATE_DB.as_posix()}"
    reset_settings()
    reset_engine()
    try:
        init_db()
        run_startup_hooks()
    finally:
        reset_engine()
        os.environ["DATABASE_URL"] = previous
        reset_settings()
    return _TEMPLATE_DB


def _copy_sqlite(src: Path, dst: Path) -> None:
    source = sqlite3.connect(str(src))
    try:
        target = sqlite3.connect(str(dst))
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()


@pytest.fixture(autouse=True)
def _isolated_state(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Per-test database copy + storage directory; resets settings, engines, storage, rate limits and log
    throttles (so every test sees the first occurrence of a throttled warning)."""
    from app.core.config import reset_settings
    from app.core.log_throttle import reset_log_throttles
    from app.core.ratelimit import reset_rate_limits
    from app.db.session import reset_engine
    from app.storage import reset_storage

    template: Path = request.getfixturevalue("_db_template")
    db_path = tmp_path / "app.db"
    _copy_sqlite(template, db_path)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "storage"))
    reset_settings()
    reset_engine()
    reset_storage()
    reset_rate_limits()
    reset_log_throttles()
    yield
    reset_engine()
    reset_storage()
    reset_rate_limits()
    reset_settings()


@pytest.fixture
def client(app: Any) -> Iterator[Any]:
    """``TestClient`` with the lifespan running (init_db + start-up hooks; no in-process worker)."""
    from fastapi.testclient import TestClient

    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def db() -> Iterator[Any]:
    """A SQLAlchemy session on the test database.

    It is independent from request sessions: ``db.commit()`` before calling the API and
    ``db.expire_all()`` (or ``db.refresh(obj)``) to see changes made by the API.
    """
    from app.db.session import SessionLocal

    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


# ---------------------------------------------------------------------------------------------
# actors
# ---------------------------------------------------------------------------------------------
@pytest.fixture
def owner(client: Any) -> Actor:
    """A freshly registered organization owner (``.headers``, ``.user_id``, ``.org_id``, …)."""
    return register_actor(client, full_name="Owner One", org_name="Dekorasi Melati")


@pytest.fixture
def other_org(client: Any) -> Actor:
    """The owner of a second, unrelated organization (for cross-org 404 tests)."""
    return register_actor(client, full_name="Owner Two", org_name="Other Decor Co")


@pytest.fixture
def make_member(client: Any, owner: Actor) -> Callable[..., Actor]:
    """Factory ``make_member(role, *, email=None, full_name=None, org=None) -> Actor``.

    Adds a user with *role* to ``owner``'s organization (or to *org*, an owner :class:`Actor`) through
    ``POST /org/members`` and signs them in.
    """

    def _make(role: str = "designer", *, email: str | None = None, full_name: str | None = None, org: Actor | None = None) -> Actor:
        target = org or owner
        email = email or f"{role}-{uuid.uuid4().hex[:12]}@example.com"
        response = client.post(
            f"{API}/org/members",
            json={"email": email, "role": role, "full_name": full_name or f"Test {role}", "password": DEFAULT_PASSWORD},
            headers=target.headers,
        )
        assert response.status_code == 201, response.text
        membership = response.json()
        return login_actor(
            client, email, DEFAULT_PASSWORD, org_id=target.org_id, role=role, membership_id=membership["id"]
        )

    return _make


# ---------------------------------------------------------------------------------------------
# images
# ---------------------------------------------------------------------------------------------
@pytest.fixture
def jpeg_bytes() -> Callable[..., bytes]:
    """``jpeg_bytes(img=None, quality=90) -> bytes`` – encode an RGB/gray numpy array or PIL image."""

    def encode(img: Any = None, quality: int = 90) -> bytes:
        pil = _to_pil(img)
        if pil.mode not in ("RGB", "L"):
            pil = pil.convert("RGB")
        buffer = io.BytesIO()
        pil.save(buffer, format="JPEG", quality=quality)
        return buffer.getvalue()

    return encode


@pytest.fixture
def png_bytes() -> Callable[..., bytes]:
    """``png_bytes(img=None) -> bytes`` – encode an RGB/RGBA/gray numpy array or PIL image as PNG."""

    def encode(img: Any = None) -> bytes:
        buffer = io.BytesIO()
        _to_pil(img).save(buffer, format="PNG")
        return buffer.getvalue()

    return encode


@pytest.fixture
def synth_venue() -> Callable[..., Any]:
    """``synth_venue(width=1280, height=960, seed=0, variant="ballroom", ...) -> (rgb, gt_masks)``.

    Deterministic venue photo with ground-truth masks per ZoneLabel (``tests/synth.py``; pass
    ``return_camera=True`` for camera + metric ground truth).
    """

    def make(*args: Any, **kwargs: Any) -> Any:
        return _synth_function("venue")(*args, **kwargs)

    return make


@pytest.fixture
def synth_item() -> Callable[..., Any]:
    """``synth_item(kind="arch", **kwargs) -> (rgb, alpha)`` – decor item (arch, flower_stand, centerpiece,
    backdrop_panel, chair) with ground-truth alpha (``tests/synth.py``)."""

    def make(kind: str = "arch", *args: Any, **kwargs: Any) -> Any:
        return _synth_function("item")(kind, *args, **kwargs)

    return make


# ---------------------------------------------------------------------------------------------
# venues (B1 endpoints)
# ---------------------------------------------------------------------------------------------
@pytest.fixture
def create_venue(client: Any) -> Callable[..., dict[str, Any]]:
    """``create_venue(actor, **fields) -> dict`` via ``POST /api/v1/venues`` (needs B1)."""

    def make(actor: Actor, **fields: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": "Ballroom Melati",
            "address": "Jl. Melati No. 1",
            "city": "Jakarta",
            "venue_type": "ballroom",
            "capacity": 500,
            "dimensions": {"width_m": 30.0, "length_m": 40.0, "ceiling_height_m": 8.0},
        }
        payload.update(fields)
        response = client.post(f"{API}/venues", json=payload, headers=actor.headers)
        assert response.status_code in (200, 201), response.text
        return response.json()

    return make


@pytest.fixture
def upload_photo(client: Any, jpeg_bytes: Callable[..., bytes], synth_venue: Callable[..., Any]) -> Callable[..., dict[str, Any]]:
    """``upload_photo(actor, venue_id, rgb=None, *, shot_type="general", area_label=None) -> dict``
    via ``POST /api/v1/venues/{id}/photos`` (needs B1; *rgb* defaults to the synthetic ballroom)."""

    def make(
        actor: Actor,
        venue_id: str,
        rgb: Any = None,
        *,
        shot_type: str = "general",
        area_label: str | None = None,
        filename: str = "photo.jpg",
    ) -> dict[str, Any]:
        if rgb is None:
            rgb = synth_venue()[0]
        data: dict[str, str] = {"shot_type": shot_type}
        if area_label is not None:
            data["area_label"] = area_label
        response = client.post(
            f"{API}/venues/{venue_id}/photos",
            files={"file": (filename, jpeg_bytes(rgb), "image/jpeg")},
            data=data,
            headers=actor.headers,
        )
        assert response.status_code in (200, 201), response.text
        return response.json()

    return make
