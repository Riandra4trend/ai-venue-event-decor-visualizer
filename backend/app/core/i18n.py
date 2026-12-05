"""Server-side message catalogue (ARCHITECTURE §2.13).

Usage::

    from app.core.i18n import register_messages, t

    register_messages({"venue.not_found": {"en": "Venue not found", "id": "Venue tidak ditemukan"}})
    t("venue.not_found", "id")                    # "Venue tidak ditemukan"
    t("job.progress", "en", pct=40)               # str.format params

Feature message modules live in ``app/i18n/<feature>.py``; they either call ``register_messages`` at
import time or define a module-level ``MESSAGES`` dict. :func:`load_message_modules` imports them all
(called by ``create_app``).

Lookup falls back to English, then to the key itself; formatting errors never raise.
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
import re
import threading
from collections.abc import Mapping
from typing import Literal

log = logging.getLogger(__name__)

SUPPORTED_LOCALES: tuple[str, ...] = ("id", "en")
Locale = Literal["id", "en"]

_MESSAGES: dict[str, dict[str, str]] = {}
_lock = threading.Lock()
_loaded_modules: set[str] = set()

# "in" is the legacy ISO-639 code for Indonesian (Java, older Android).
_ALIASES = {"id": "id", "in": "id", "ind": "id", "en": "en", "eng": "en"}
_LANG_RE = re.compile(r"^[A-Za-z]{1,8}(?:[-_][A-Za-z0-9]{1,8})*$")


def register_messages(messages: Mapping[str, Mapping[str, str]]) -> None:
    """Register (or override) messages: ``{key: {"en": ..., "id": ...}}``.

    Later registrations of the same key/locale win, which lets a feature refine a foundation message.
    """
    with _lock:
        for key, translations in messages.items():
            if not isinstance(key, str) or not key:
                raise ValueError(f"invalid message key {key!r}")
            if not isinstance(translations, Mapping):
                raise ValueError(f"translations for {key!r} must be a mapping")
            bucket = _MESSAGES.setdefault(key, {})
            for loc, text in translations.items():
                norm = _ALIASES.get(str(loc).lower())
                if norm is None:
                    raise ValueError(f"unsupported locale {loc!r} for message {key!r}")
                bucket[norm] = str(text)


def has_message(key: str) -> bool:
    """True when *key* has at least one registered translation."""
    return key in _MESSAGES


def messages_snapshot() -> dict[str, dict[str, str]]:
    """Copy of the whole catalogue (diagnostics / tests)."""
    with _lock:
        return {k: dict(v) for k, v in _MESSAGES.items()}


def match_locale(value: str | None) -> Locale | None:
    """Map a language tag to a supported locale (``"en-US"`` → ``"en"``, ``"id_ID"`` → ``"id"``) or ``None``."""
    if not value or not isinstance(value, str):
        return None
    tag = value.strip()
    if not tag or not _LANG_RE.match(tag):
        return None
    primary = tag.replace("_", "-").split("-", 1)[0].lower()
    return _ALIASES.get(primary)  # type: ignore[return-value]


def normalize_locale(value: str | None, default: str | None = None) -> Locale:
    """Return ``"id"`` or ``"en"`` for any input; unknown values fall back to *default* (then settings)."""
    found = match_locale(value)
    if found:
        return found
    fallback = match_locale(default) if default else None
    if fallback:
        return fallback
    try:
        from app.core.config import get_settings

        return get_settings().DEFAULT_LOCALE  # type: ignore[return-value]
    except Exception:  # pragma: no cover - settings broken; keep localisation working
        return "id"


def parse_accept_language(header: str | None) -> Locale | None:
    """Pick the best supported locale from an ``Accept-Language`` header (RFC 9110 q-values)."""
    if not header:
        return None
    candidates: list[tuple[float, int, str]] = []
    for index, part in enumerate(header.split(",")[:32]):
        piece = part.strip()
        if not piece:
            continue
        lang, _, params = piece.partition(";")
        quality = 1.0
        for param in params.split(";"):
            name, _, val = param.strip().partition("=")
            if name.strip().lower() == "q":
                try:
                    quality = float(val)
                except ValueError:
                    quality = 0.0
        if quality <= 0:
            continue
        loc = match_locale(lang.strip())
        if loc:
            candidates.append((-quality, index, loc))
    if not candidates:
        return None
    candidates.sort()
    return candidates[0][2]  # type: ignore[return-value]


def t(key: str, locale: str | None = None, /, **params: object) -> str:
    """Translate *key* into *locale* (``str.format`` with *params*); falls back to ``en`` then the key.

    ``locale=None`` uses ``DEFAULT_LOCALE``. *key* and *locale* are positional-only, so placeholders may
    use any name (``{key}``, ``{locale}`` …).
    """
    loc = match_locale(locale) or normalize_locale(None)
    bucket = _MESSAGES.get(key)
    if not bucket:
        template = key
    else:
        template = bucket.get(loc) or bucket.get("en") or next(iter(bucket.values()), key)
    if not params:
        return template
    try:
        return template.format(**params)
    except (KeyError, IndexError, ValueError, AttributeError):
        log.debug("message %r could not be formatted with %r", key, sorted(params))
        return template


def labels(key: str, /, **params: object) -> dict[str, str]:
    """``{"en": ..., "id": ...}`` for *key* (handy for API payloads that carry both languages)."""
    return {loc: t(key, loc, **params) for loc in SUPPORTED_LOCALES}


def load_message_modules(package: str = "app.i18n") -> list[str]:
    """Import every module of ``app.i18n`` (feature message catalogues). Returns the imported names.

    Import errors are logged and skipped so that one broken catalogue cannot take the API down.
    """
    try:
        pkg = importlib.import_module(package)
    except ImportError:
        log.warning("message package %s not found", package)
        return []
    imported: list[str] = []
    for info in sorted(pkgutil.iter_modules(pkg.__path__), key=lambda m: m.name):
        if info.name.startswith("_"):
            continue
        name = f"{package}.{info.name}"
        try:
            module = importlib.import_module(name)
        except Exception:
            log.exception("failed to import message module %s", name)
            continue
        extra = getattr(module, "MESSAGES", None)
        if isinstance(extra, Mapping) and name not in _loaded_modules:
            register_messages(extra)
        _loaded_modules.add(name)
        imported.append(name)
    return imported


# ---------------------------------------------------------------------------------------------
# Core (foundation) messages. Feature packages register theirs in app/i18n/<feature>.py.
# ---------------------------------------------------------------------------------------------
CORE_MESSAGES: dict[str, dict[str, str]] = {
    # generic
    "internal_error": {
        "en": "The server ran into a problem. Please try again later.",
        "id": "Server mengalami masalah. Silakan coba beberapa saat lagi.",
    },
    "validation_error": {
        "en": "Some fields need your attention.",
        "id": "Beberapa isian perlu diperbaiki.",
    },
    "bad_request": {"en": "The request is invalid.", "id": "Permintaan tidak valid."},
    "unauthorized": {"en": "Please log in to continue.", "id": "Silakan masuk untuk melanjutkan."},
    "forbidden": {
        "en": "You do not have permission to do this.",
        "id": "Anda tidak memiliki izin untuk melakukan ini.",
    },
    "not_found": {
        "en": "We could not find what you were looking for.",
        "id": "Data yang Anda cari tidak ditemukan.",
    },
    "method_not_allowed": {"en": "Method not allowed.", "id": "Metode tidak diizinkan."},
    "conflict": {
        "en": "This was changed by someone else. Reload to see the latest version.",
        "id": "Data ini sudah diubah oleh orang lain. Muat ulang untuk melihat versi terbaru.",
    },
    "gone": {"en": "This is no longer available.", "id": "Ini sudah tidak tersedia."},
    "payload_too_large": {
        "en": "The file is too large (max {max_mb} MB).",
        "id": "Ukuran file terlalu besar (maks {max_mb} MB).",
    },
    "unsupported_media": {"en": "This file type is not supported.", "id": "Jenis file ini tidak didukung."},
    "rate_limited": {
        "en": "Too many requests. Please wait {retry_after} seconds and try again.",
        "id": "Terlalu banyak permintaan. Tunggu {retry_after} detik lalu coba lagi.",
    },
    "provider_unavailable": {
        "en": "The service is temporarily unavailable. Please try again shortly.",
        "id": "Layanan sedang tidak tersedia. Silakan coba lagi sebentar lagi.",
    },
    "http_error": {"en": "Request failed ({status}).", "id": "Permintaan gagal ({status})."},
    # auth
    "auth.unauthorized": {"en": "Please log in to continue.", "id": "Silakan masuk untuk melanjutkan."},
    "auth.invalid_token": {
        "en": "Your session is invalid. Please log in again.",
        "id": "Sesi Anda tidak valid. Silakan masuk kembali.",
    },
    "auth.token_expired": {
        "en": "Your session has expired. Please log in again.",
        "id": "Sesi Anda telah berakhir. Silakan masuk kembali.",
    },
    "auth.session_revoked": {
        "en": "This session has been logged out. Please log in again.",
        "id": "Sesi ini telah dikeluarkan. Silakan masuk kembali.",
    },
    "auth.inactive": {"en": "This account is disabled.", "id": "Akun ini dinonaktifkan."},
    "auth.forbidden": {
        "en": "Your role does not allow this action.",
        "id": "Peran Anda tidak mengizinkan tindakan ini.",
    },
    "auth.invalid_credentials": {
        "en": "The email or password is incorrect.",
        "id": "Email atau kata sandi salah.",
    },
    "auth.email_taken": {
        "en": "An account with this email already exists.",
        "id": "Akun dengan email ini sudah terdaftar.",
    },
    "auth.password_too_short": {
        "en": "Password must be at least {min_length} characters.",
        "id": "Kata sandi minimal {min_length} karakter.",
    },
    "auth.password_too_long": {
        "en": "Password must be at most {max_length} characters.",
        "id": "Kata sandi maksimal {max_length} karakter.",
    },
    "auth.invalid_current_password": {
        "en": "The current password is incorrect.",
        "id": "Kata sandi saat ini salah.",
    },
    "auth.password_unchanged": {
        "en": "The new password must be different from the current one.",
        "id": "Kata sandi baru harus berbeda dari kata sandi saat ini.",
    },
    "auth.password_change_incomplete": {
        "en": "Provide both the current and the new password.",
        "id": "Isi kata sandi saat ini dan kata sandi baru.",
    },
    "auth.invalid_refresh": {
        "en": "Your session is invalid. Please log in again.",
        "id": "Sesi Anda tidak valid. Silakan masuk kembali.",
    },
    "auth.refresh_expired": {
        "en": "Your session has expired. Please log in again.",
        "id": "Sesi Anda telah berakhir. Silakan masuk kembali.",
    },
    "auth.refresh_reused": {
        "en": "For your security all sessions were logged out. Please log in again.",
        "id": "Demi keamanan, semua sesi telah dikeluarkan. Silakan masuk kembali.",
    },
    # organizations & members
    "org.not_found": {"en": "Organization not found.", "id": "Organisasi tidak ditemukan."},
    "org.not_member": {
        "en": "You are not a member of this organization.",
        "id": "Anda bukan anggota organisasi ini.",
    },
    "org.no_membership": {
        "en": "Your account does not belong to any organization yet.",
        "id": "Akun Anda belum tergabung di organisasi mana pun.",
    },
    "org.last_owner": {
        "en": "An organization must keep at least one owner.",
        "id": "Organisasi harus memiliki setidaknya satu pemilik.",
    },
    "org.member_exists": {
        "en": "This user is already a member.",
        "id": "Pengguna ini sudah menjadi anggota.",
    },
    "org.member_not_found": {"en": "Member not found.", "id": "Anggota tidak ditemukan."},
    "org.invalid_timezone": {"en": "Unknown time zone.", "id": "Zona waktu tidak dikenal."},
    # jobs
    "job.not_found": {"en": "Job not found.", "id": "Tugas tidak ditemukan."},
    "job.no_handler": {
        "en": "No processor is available for this task.",
        "id": "Tidak ada pemroses untuk tugas ini.",
    },
    "job.failed": {"en": "The task failed.", "id": "Tugas gagal."},
    "job.stale": {
        "en": "The task was interrupted and could not be resumed.",
        "id": "Tugas terhenti dan tidak dapat dilanjutkan.",
    },
    "job.cancelled": {"en": "The task was cancelled.", "id": "Tugas dibatalkan."},
    "job.not_cancellable": {
        "en": "This task has already finished.",
        "id": "Tugas ini sudah selesai.",
    },
    "job.timeout": {"en": "The task took too long.", "id": "Tugas memakan waktu terlalu lama."},
    # files
    "files.bad_signature": {"en": "This file link is invalid.", "id": "Tautan berkas tidak valid."},
    "files.expired": {"en": "This file link has expired.", "id": "Tautan berkas telah kedaluwarsa."},
    "files.not_found": {"en": "File not found.", "id": "Berkas tidak ditemukan."},
    "files.invalid_key": {"en": "Invalid file path.", "id": "Jalur berkas tidak valid."},
    "storage.unavailable": {
        "en": "File storage is temporarily unavailable. Please try again shortly.",
        "id": "Penyimpanan berkas sedang tidak tersedia. Silakan coba lagi sebentar lagi.",
    },
    # shared resource lookups (app.services.access)
    "venue.not_found": {"en": "Venue not found.", "id": "Venue tidak ditemukan."},
    "venue.access_denied": {
        "en": "Your access to this venue does not allow this action.",
        "id": "Akses Anda ke venue ini tidak mengizinkan tindakan ini.",
    },
    "photo.not_found": {"en": "Photo not found.", "id": "Foto tidak ditemukan."},
    "event.not_found": {"en": "Event not found.", "id": "Acara tidak ditemukan."},
    "scene.not_found": {"en": "Option not found.", "id": "Opsi tidak ditemukan."},
    # §3: every scene mutation carries base_revision; shared by B6 (REST) and B9 (live sync).
    "scene.revision_conflict": {
        "en": "This option was changed by someone else. Reload it and try again.",
        "id": "Opsi ini telah diubah orang lain. Muat ulang lalu coba lagi.",
    },
    "scene.version_not_found": {"en": "Version not found.", "id": "Versi tidak ditemukan."},
    "scene.version_unsupported": {
        "en": "This version cannot be restored.",
        "id": "Versi ini tidak dapat dipulihkan.",
    },
    "scene.version_restored": {
        "en": "Restored version {number}",
        "id": "Dipulihkan dari versi {number}",
    },
    "scene.autosave_before_restore": {
        "en": "Automatic save before restoring version {number}",
        "id": "Simpan otomatis sebelum memulihkan versi {number}",
    },
    "catalog.item_not_found": {"en": "Catalog item not found.", "id": "Item katalog tidak ditemukan."},
    "asset.not_found": {"en": "Design asset not found.", "id": "Aset desain tidak ditemukan."},
    # public share links (app.core.deps.get_share_ctx)
    "share.not_found": {"en": "This link is not valid.", "id": "Tautan ini tidak valid."},
    "share.expired": {"en": "This link has expired.", "id": "Tautan ini telah kedaluwarsa."},
    "share.pin_required": {
        "en": "Enter the PIN to open this link.",
        "id": "Masukkan PIN untuk membuka tautan ini.",
    },
    "share.session_invalid": {
        "en": "Your access has expired. Please enter the PIN again.",
        "id": "Akses Anda telah berakhir. Masukkan PIN kembali.",
    },
    "share.voter_required": {
        "en": "Please enter your name first.",
        "id": "Silakan isi nama Anda terlebih dahulu.",
    },
    "share.permission_denied": {
        "en": "This link does not allow this action.",
        "id": "Tautan ini tidak mengizinkan tindakan ini.",
    },
}

register_messages(CORE_MESSAGES)

__all__ = [
    "SUPPORTED_LOCALES",
    "Locale",
    "has_message",
    "labels",
    "load_message_modules",
    "match_locale",
    "messages_snapshot",
    "normalize_locale",
    "parse_accept_language",
    "register_messages",
    "t",
]
