"""Shared API schemas (foundation).

Reusable field types:

* :data:`HexColor` – accepts ``#RGB``/``#RRGGBB`` with or without ``#``, any case; normalised to ``#RRGGBB``
  upper-case.
* :data:`Vec3`, :data:`Vec2`, :data:`Quat` – finite float lists (quaternions are normalised to unit length).
* :data:`LocaleStr` – ``"id"``/``"en"`` (accepts tags such as ``"en-US"``).
* :class:`I18nText` – ``{"en": ..., "id": ...}``.
* :class:`Page` – ``{"items", "total", "limit", "offset"}`` list envelope.

Also the foundation request/response models (auth, organization, members, jobs, meta).
"""

from __future__ import annotations

import logging
import math
import re
from datetime import datetime
from typing import Annotated, Any, Generic, Literal, TypeVar

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    field_validator,
)

from app.core.enums import JobStatus, OrgKind, Role
from app.core.i18n import match_locale
from app.core.security import PASSWORD_MAX_LENGTH, PASSWORD_MIN_LENGTH
from app.core.timeutil import is_valid_timezone

T = TypeVar("T")

# ---------------------------------------------------------------------------------------------
# field types
# ---------------------------------------------------------------------------------------------
_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def normalize_hex(value: Any) -> str:
    """``"b3001b"`` / ``"#B30"`` → ``"#B3001B"`` / ``"#BB3300"``; raises ``ValueError`` otherwise."""
    if not isinstance(value, str):
        raise ValueError("hex color must be a string like #RRGGBB")
    match = _HEX_RE.match(value.strip())
    if not match:
        raise ValueError("invalid hex color, expected #RRGGBB")
    digits = match.group(1)
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return "#" + digits.upper()


HexColor = Annotated[
    str,
    BeforeValidator(normalize_hex),
    StringConstraints(pattern=r"^#[0-9A-F]{6}$"),
    Field(examples=["#B3001B"]),
]


def _finite_list(length: int) -> Any:
    def check(value: Any) -> Any:
        if isinstance(value, tuple):
            value = list(value)
        if not isinstance(value, list) or len(value) != length:
            raise ValueError(f"expected a list of {length} numbers")
        out = []
        for v in value:
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise ValueError("expected numbers")
            f = float(v)
            if not math.isfinite(f):
                raise ValueError("numbers must be finite")
            out.append(f)
        return out

    return check


def _normalize_quat(value: Any) -> list[float]:
    q = _finite_list(4)(value)
    norm = math.sqrt(sum(c * c for c in q))
    if norm < 1e-9:
        raise ValueError("quaternion must not be zero")
    return [c / norm for c in q]


Vec2 = Annotated[list[float], BeforeValidator(_finite_list(2)), Field(min_length=2, max_length=2)]
Vec3 = Annotated[list[float], BeforeValidator(_finite_list(3)), Field(min_length=3, max_length=3)]
Quat = Annotated[
    list[float],
    BeforeValidator(_normalize_quat),
    Field(min_length=4, max_length=4, description="Unit quaternion [x, y, z, w]"),
]


def _locale_before(value: Any) -> Any:
    if isinstance(value, str):
        return match_locale(value) or value
    return value


LocaleStr = Annotated[Literal["id", "en"], BeforeValidator(_locale_before)]


def _strip(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


Name = Annotated[str, BeforeValidator(_strip), StringConstraints(min_length=1, max_length=200)]
Password = Annotated[str, StringConstraints(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)]


class APIModel(BaseModel):
    """Base for response models (reads ORM attributes)."""

    model_config = ConfigDict(from_attributes=True)


class InputModel(BaseModel):
    """Base for request bodies (unknown fields are rejected)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


class I18nText(BaseModel):
    """Bilingual text ``{"en": ..., "id": ...}``."""

    model_config = ConfigDict(extra="forbid")

    en: str = Field(default="", max_length=20000)
    id: str = Field(default="", max_length=20000)

    def get(self, locale: str | None) -> str:
        """Text in *locale*, falling back to the other language."""
        primary = self.id if (match_locale(locale) or "id") == "id" else self.en
        return primary or self.en or self.id


class Page(BaseModel, Generic[T]):
    """List envelope."""

    items: list[T]
    total: int
    limit: int
    offset: int


class ErrorBody(BaseModel):
    code: str
    message: str
    details: Any | None = None
    request_id: str | None = Field(default=None, description="Same value as the X-Request-ID response header")


class ErrorOut(BaseModel):
    """Every error response: ``{"error": {"code", "message", "details", "request_id"}}``."""

    error: ErrorBody


class OkOut(BaseModel):
    ok: bool = True


# ---------------------------------------------------------------------------------------------
# organization settings (§4.1)
# ---------------------------------------------------------------------------------------------
class OrgSettings(BaseModel):
    """``Organization.settings`` with defaults. Unknown stored keys are ignored when reading."""

    model_config = ConfigDict(extra="ignore")

    gemini_mode: Literal["auto", "off"] = "auto"
    allow_free_tier_photo_use: bool = False
    seats_per_table_default: int = Field(default=10, ge=1, le=100)
    chair_buffer_pct: float = Field(default=5, ge=0, le=100)
    deposit_pct_default: float = Field(default=30, ge=0, le=100)
    quote_valid_days: int = Field(default=14, ge=1, le=365)
    proposal_terms: I18nText = Field(default_factory=I18nText)
    preview_default_mode: Literal["catalog", "inspiration"] = "catalog"

    @classmethod
    def from_stored(cls, stored: dict[str, Any] | None) -> OrgSettings:
        """Parse stored JSON leniently: invalid values fall back to their defaults."""
        data = dict(stored or {})
        try:
            return cls.model_validate(data)
        except Exception:
            clean: dict[str, Any] = {}
            for key, value in data.items():
                if key not in cls.model_fields:
                    continue
                try:
                    cls.model_validate({key: value})
                except Exception:
                    continue
                clean[key] = value
            return cls.model_validate(clean)


class OrgSettingsPatch(InputModel):
    """Partial update of :class:`OrgSettings` (only provided keys change)."""

    gemini_mode: Literal["auto", "off"] | None = None
    allow_free_tier_photo_use: bool | None = None
    seats_per_table_default: int | None = Field(default=None, ge=1, le=100)
    chair_buffer_pct: float | None = Field(default=None, ge=0, le=100)
    deposit_pct_default: float | None = Field(default=None, ge=0, le=100)
    quote_valid_days: int | None = Field(default=None, ge=1, le=365)
    proposal_terms: I18nText | None = None
    preview_default_mode: Literal["catalog", "inspiration"] | None = None


# ---------------------------------------------------------------------------------------------
# users, organizations, memberships
# ---------------------------------------------------------------------------------------------
class UserBrief(APIModel):
    id: str
    email: str
    full_name: str


class UserOut(APIModel):
    id: str
    email: str
    full_name: str
    locale: str
    is_active: bool
    is_superadmin: bool
    must_change_password: bool
    last_login_at: datetime | None = None
    created_at: datetime


class OrgBrief(APIModel):
    id: str
    name: str
    slug: str
    kind: str


class OrgOut(APIModel):
    id: str
    name: str
    slug: str
    kind: str
    default_locale: str
    timezone: str
    currency: str
    tax_rate_bp: int
    is_pkp: bool
    brand_colors: list[str]
    settings: OrgSettings
    address: str | None = None
    phone: str | None = None
    email: str | None = None
    logo_url: str | None = None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_org(cls, org: Any) -> OrgOut:
        """Build from an ``Organization`` row (signs the logo URL; never exposes the storage key)."""
        logo_url = None
        if org.logo_key:
            try:
                from app.storage import get_storage

                logo_url = get_storage().url(org.logo_key)
            except Exception:  # storage misconfigured / invalid key: never break org responses
                logging.getLogger(__name__).warning("cannot sign logo URL of org %s", org.id, exc_info=True)
        return cls(
            id=org.id,
            name=org.name,
            slug=org.slug,
            kind=org.kind,
            default_locale=org.default_locale,
            timezone=org.timezone,
            currency=org.currency,
            tax_rate_bp=org.tax_rate_bp,
            is_pkp=org.is_pkp,
            brand_colors=[c for c in (org.brand_colors or []) if isinstance(c, str)],
            settings=OrgSettings.from_stored(org.settings),
            address=org.address,
            phone=org.phone,
            email=org.email,
            logo_url=logo_url,
            created_at=org.created_at,
            updated_at=org.updated_at,
        )


class OrgUpdate(InputModel):
    """``PATCH /org`` body (all optional; ``settings`` is merged key by key)."""

    name: Name | None = None
    kind: OrgKind | None = None
    default_locale: LocaleStr | None = None
    timezone: str | None = Field(default=None, max_length=64)
    currency: Literal["IDR"] | None = None
    tax_rate_bp: int | None = Field(default=None, ge=0, le=10000)
    is_pkp: bool | None = None
    brand_colors: list[HexColor] | None = Field(default=None, max_length=12)
    settings: OrgSettingsPatch | None = None
    address: str | None = Field(default=None, max_length=500)
    phone: str | None = Field(default=None, max_length=50)
    email: EmailStr | None = None

    @field_validator("timezone")
    @classmethod
    def _tz(cls, value: str | None) -> str | None:
        if value is not None and not is_valid_timezone(value.strip()):
            raise ValueError("unknown time zone")
        return value.strip() if value else value


class MembershipOut(APIModel):
    id: str
    org_id: str
    user_id: str
    role: Role
    created_at: datetime
    user: UserBrief | None = None
    org: OrgBrief | None = None


class MemberCreate(InputModel):
    """Add a member: an existing user (by email) or a new user (temporary password unless given)."""

    email: EmailStr
    role: Role
    full_name: Annotated[str, StringConstraints(max_length=200)] | None = None
    password: Password | None = None


class MemberUpdate(InputModel):
    role: Role


class MemberCreateOut(MembershipOut):
    user_created: bool = False
    #: Only when a new user was created with a generated password (shown once).
    temporary_password: str | None = None


class OrgDirectoryEntry(APIModel):
    id: str
    name: str
    slug: str
    kind: str


# ---------------------------------------------------------------------------------------------
# auth
# ---------------------------------------------------------------------------------------------
class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(description="Access token lifetime in seconds")
    access_expires_at: datetime
    refresh_expires_at: datetime


class AuthOut(TokenPair):
    """Tokens + the signed-in user and memberships."""

    user: UserOut
    memberships: list[MembershipOut]


class RegisterIn(InputModel):
    email: EmailStr
    password: Password
    full_name: Name
    org_name: Name
    org_kind: OrgKind = OrgKind.decorator
    locale: LocaleStr = "id"


class LoginIn(InputModel):
    email: Annotated[str, StringConstraints(min_length=1, max_length=320)]
    password: Annotated[str, StringConstraints(min_length=1, max_length=PASSWORD_MAX_LENGTH)]


class RefreshIn(InputModel):
    refresh_token: Annotated[str, StringConstraints(min_length=1, max_length=512)]


class LogoutIn(InputModel):
    refresh_token: Annotated[str, StringConstraints(min_length=1, max_length=512)]


class MeUpdate(InputModel):
    """``PATCH /auth/me``. A password change needs both ``current_password`` and ``new_password``."""

    full_name: Name | None = None
    locale: LocaleStr | None = None
    current_password: Annotated[str, StringConstraints(min_length=1, max_length=PASSWORD_MAX_LENGTH)] | None = None
    new_password: Password | None = None


class MeOut(BaseModel):
    user: UserOut
    memberships: list[MembershipOut]
    current_org: OrgOut | None = None
    role: Role | None = None
    permissions: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------------------------
# jobs
# ---------------------------------------------------------------------------------------------
class JobOut(APIModel):
    id: str
    type: str
    status: JobStatus
    progress: float
    progress_message: str | None = None
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    attempts: int
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    entity_type: str | None = None
    entity_id: str | None = None


# ---------------------------------------------------------------------------------------------
# meta / health
# ---------------------------------------------------------------------------------------------
class EnumValueOut(BaseModel):
    value: str
    label: str
    labels: I18nText


class EnumsOut(BaseModel):
    locale: str
    enums: dict[str, list[EnumValueOut]]


class LicenseOut(BaseModel):
    model_id: str
    license: str | None = None
    commercial_ok: bool | None = None
    notes: str | None = None


class AIStatusOut(BaseModel):
    env: str
    allow_noncommercial_models: bool
    providers: list[dict[str, Any]]
    licenses: list[LicenseOut]
    gemini: dict[str, Any]
    gpu: dict[str, Any]


class HealthOut(BaseModel):
    status: Literal["ok", "degraded", "error"]
    db: Literal["ok", "error"]
    version: str
    time: datetime
    details: dict[str, Any] = Field(default_factory=dict)


class LivenessOut(BaseModel):
    status: Literal["ok"] = "ok"
    version: str


__all__ = [
    "AIStatusOut",
    "APIModel",
    "AuthOut",
    "EnumValueOut",
    "EnumsOut",
    "ErrorBody",
    "ErrorOut",
    "HealthOut",
    "HexColor",
    "I18nText",
    "InputModel",
    "JobOut",
    "LicenseOut",
    "LivenessOut",
    "LocaleStr",
    "LoginIn",
    "LogoutIn",
    "MeOut",
    "MeUpdate",
    "MemberCreate",
    "MemberCreateOut",
    "MemberUpdate",
    "MembershipOut",
    "Name",
    "OkOut",
    "OrgBrief",
    "OrgDirectoryEntry",
    "OrgOut",
    "OrgSettings",
    "OrgSettingsPatch",
    "OrgUpdate",
    "Page",
    "Password",
    "Quat",
    "RefreshIn",
    "RegisterIn",
    "TokenPair",
    "UserBrief",
    "UserOut",
    "Vec2",
    "Vec3",
    "normalize_hex",
]
