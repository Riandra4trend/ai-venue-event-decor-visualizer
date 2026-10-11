"""Messages of the client share package (B7). Every code raised by ``app/services/share`` and
``app/api/routers/share.py`` is registered here in English and Indonesian with identical placeholders.

The foundation already registers ``share.not_found``, ``share.expired``, ``share.pin_required``,
``share.session_invalid``, ``share.voter_required`` and ``share.permission_denied``. Codes for stale share
credentials contain ``voter``, ``session`` or ``pin`` (the frontend clears the stored value on 401/403).
"""

from __future__ import annotations

from app.core.i18n import register_messages

MESSAGES: dict[str, dict[str, str]] = {
    # vendor: share links
    "share.link_not_found": {
        "en": "Share link not found.",
        "id": "Tautan berbagi tidak ditemukan.",
    },
    "share.link_revoked": {
        "en": "This link has been revoked and can no longer be changed. Create a new link instead.",
        "id": "Tautan ini sudah dicabut dan tidak dapat diubah lagi. Buat tautan baru.",
    },
    "share.invalid_scene": {
        "en": "Some of the selected options do not belong to this event.",
        "id": "Beberapa opsi yang dipilih bukan milik acara ini.",
    },
    "share.invalid_expiry": {
        "en": "Choose an expiry date in the future, at most {max_days} days from now.",
        "id": "Pilih tanggal kedaluwarsa di masa depan, paling lama {max_days} hari dari sekarang.",
    },
    # public: PIN
    "share.pin_invalid": {
        "en": "Incorrect PIN. Attempts left: {attempts_left}.",
        "id": "PIN salah. Sisa percobaan: {attempts_left}.",
    },
    "share.pin_locked": {
        "en": "Too many incorrect PINs. Try again in {minutes} minute(s).",
        "id": "Terlalu banyak PIN yang salah. Coba lagi dalam {minutes} menit.",
    },
    # public: voters, options, images
    "share.too_many_voters": {
        "en": "This link already has the maximum of {max} people.",
        "id": "Tautan ini sudah mencapai batas {max} orang.",
    },
    "share.scene_not_found": {
        "en": "This option is not available on this link.",
        "id": "Opsi ini tidak tersedia di tautan ini.",
    },
    "share.image_not_found": {
        "en": "This image is not available on this link.",
        "id": "Gambar ini tidak tersedia di tautan ini.",
    },
    "share.photo_not_found": {
        "en": "This photo is not available on this link.",
        "id": "Foto ini tidak tersedia di tautan ini.",
    },
    # comments & change requests
    "share.comment_not_found": {
        "en": "Comment not found.",
        "id": "Komentar tidak ditemukan.",
    },
    "share.invalid_reply": {
        "en": "A reply stays on the spot of the comment it answers and cannot be pinned elsewhere.",
        "id": "Balasan mengikuti titik komentar yang dibalas dan tidak dapat disematkan di tempat lain.",
    },
    "share.change_request_needs_scene": {
        "en": "A change request must refer to one of the options.",
        "id": "Permintaan perubahan harus merujuk ke salah satu opsi.",
    },
    "share.already_change_request": {
        "en": "This comment is already a change request.",
        "id": "Komentar ini sudah menjadi permintaan perubahan.",
    },
    "share.change_request_version": {
        "en": "Change request: {text}",
        "id": "Permintaan perubahan: {text}",
    },
    # proposal
    "share.no_proposal": {
        "en": "No proposal has been shared yet.",
        "id": "Belum ada proposal yang dibagikan.",
    },
}

register_messages(MESSAGES)

__all__ = ["MESSAGES"]
