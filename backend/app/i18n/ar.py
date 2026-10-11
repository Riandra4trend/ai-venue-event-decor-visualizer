"""Messages of package B9 — AR packages, live sync, placement assist, offline manifests, captures and pilot
metrics. Every error code raised by ``app/services/ar`` and ``app/api/routers/ar.py`` (and every generated
text) is registered here in English and Indonesian with identical ``{placeholders}``.
"""

from __future__ import annotations

from app.core.i18n import register_messages

MESSAGES: dict[str, dict[str, str]] = {
    # ------------------------------------------------------------------------------- live sync
    "ar.invalid_op": {
        "en": "The item operation is not valid ({reason}).",
        "id": "Operasi item tidak valid ({reason}).",
    },
    "ar.space_unsupported": {
        "en": "AR sessions can only change items placed in the venue's 3D space.",
        "id": "Sesi AR hanya dapat mengubah item yang ditempatkan di ruang 3D venue.",
    },
    "ar.read_only": {
        "en": "You can view this scene but not change it.",
        "id": "Anda dapat melihat adegan ini tetapi tidak dapat mengubahnya.",
    },
    "ar.too_many_ops": {
        "en": "Too many changes at once (max {max} per second). Please slow down.",
        "id": "Terlalu banyak perubahan sekaligus (maks {max} per detik). Mohon lebih pelan.",
    },
    "ar.op_failed": {
        "en": "The change could not be saved. Please try again.",
        "id": "Perubahan tidak dapat disimpan. Silakan coba lagi.",
    },
    "ar.invalid_json": {
        "en": "The message is not valid JSON.",
        "id": "Pesan bukan JSON yang valid.",
    },
    "ar.invalid_message": {
        "en": "Unknown or malformed message.",
        "id": "Pesan tidak dikenal atau tidak valid.",
    },
    "ar.invalid_presence": {
        "en": "The presence update is not valid.",
        "id": "Pembaruan kehadiran tidak valid.",
    },
    "ar.message_too_large": {
        "en": "The message is too large (max {max_kb} KB).",
        "id": "Pesan terlalu besar (maks {max_kb} KB).",
    },
    "ar.room_full": {
        "en": "This scene already has {max} viewers. Please try again later.",
        "id": "Adegan ini sudah dilihat {max} orang. Silakan coba lagi nanti.",
    },
    "ar.idle_timeout": {
        "en": "The live connection was closed after a period of inactivity.",
        "id": "Koneksi langsung ditutup karena tidak ada aktivitas.",
    },
    "ar.slow_client": {
        "en": "The connection is too slow to keep up with live changes. Please reconnect.",
        "id": "Koneksi terlalu lambat untuk mengikuti perubahan langsung. Silakan sambungkan ulang.",
    },
    "ar.voter_invalid": {
        "en": "Your name on this link is no longer valid. Please enter it again.",
        "id": "Nama Anda pada tautan ini sudah tidak berlaku. Silakan isi kembali.",
    },
    "ar.guest_name": {"en": "Guest", "id": "Tamu"},
    "ar.session_version": {
        "en": "AR session: {count} change(s)",
        "id": "Sesi AR: {count} perubahan",
    },
    # Also registered by B6 (app/i18n/events.py, which loads later and wins); kept here so the AR package
    # stays bilingual on its own.
    "scene.item_locked": {
        "en": "This item is locked. Unlock it before moving, rotating or resizing it.",
        "id": "Item ini dikunci. Buka kuncinya sebelum memindahkan, memutar, atau mengubah ukurannya.",
    },
    # -------------------------------------------------------------------------------- captures
    "ar.capture_kind_invalid": {
        "en": "Unknown capture type (allowed: {kinds}).",
        "id": "Jenis tangkapan tidak dikenal (yang diizinkan: {kinds}).",
    },
    "ar.capture_not_found": {"en": "Capture not found.", "id": "Tangkapan tidak ditemukan."},
    # --------------------------------------------------------------------------------- metrics
    "ar.metrics_invalid_period": {
        "en": "The start date must not be after the end date.",
        "id": "Tanggal mulai tidak boleh setelah tanggal akhir.",
    },
    # ---------------------------------------------------------------------------------- assist
    "ar.assist.add": {"en": "Add {count} × {name} {where}", "id": "Tambah {count} × {name} {where}"},
    "ar.assist.move": {"en": "Move {name} {movement}", "id": "Geser {name} {movement}"},
    "ar.assist.rotate": {"en": "Rotate {name} by {degrees}°", "id": "Putar {name} sebesar {degrees}°"},
    "ar.assist.face": {"en": "Turn {name} to face {where}", "id": "Hadapkan {name} ke {where}"},
    "ar.assist.remove": {"en": "Remove {name}", "id": "Hapus {name}"},
    "ar.assist.lighting": {"en": "Switch to {preset} lighting", "id": "Ganti pencahayaan ke {preset}"},
    "ar.assist.preset.day": {"en": "daytime", "id": "siang"},
    "ar.assist.preset.evening": {"en": "evening", "id": "malam"},
    "ar.assist.dir.left": {"en": "{distance} m to the left", "id": "{distance} m ke kiri"},
    "ar.assist.dir.right": {"en": "{distance} m to the right", "id": "{distance} m ke kanan"},
    "ar.assist.dir.forward": {"en": "{distance} m toward the stage", "id": "{distance} m ke arah pelaminan"},
    "ar.assist.dir.back": {"en": "{distance} m toward the entrance", "id": "{distance} m ke arah pintu masuk"},
    "ar.assist.where.aisle_start": {"en": "at the start of the aisle", "id": "di awal aisle"},
    "ar.assist.where.aisle_end": {"en": "at the end of the aisle", "id": "di ujung aisle"},
    "ar.assist.where.aisle": {"en": "along the aisle", "id": "di sepanjang aisle"},
    "ar.assist.where.stage": {"en": "at the stage", "id": "di area pelaminan"},
    "ar.assist.where.entrance": {"en": "at the entrance", "id": "di pintu masuk"},
    "ar.assist.where.center": {"en": "in the middle of the room", "id": "di tengah ruangan"},
    "ar.assist.where.near": {"en": "near “{label}”", "id": "dekat “{label}”"},
    "ar.assist.explanation": {
        "en": "Proposed changes: {changes}. Review them, then apply.",
        "id": "Usulan perubahan: {changes}. Periksa dulu, lalu terapkan.",
    },
    "ar.assist.not_understood": {
        "en": "I could not find a placement request. Try for example “two flower stands at the start of the "
        "aisle” or “move the arch 1 meter left”.",
        "id": "Permintaan penempatan tidak dikenali. Coba misalnya “dua standing flower di awal aisle” atau "
        "“geser gapura 1 meter ke kiri”.",
    },
    "ar.assist.assumed_layout": {
        "en": "The venue has no markers, alignment points or dimensions yet, so a default 10 m aisle through the "
        "venue origin was assumed. Check the positions.",
        "id": "Venue belum memiliki penanda, titik acuan, atau ukuran, sehingga diasumsikan aisle 10 m melalui titik "
        "asal venue. Periksa kembali posisinya.",
    },
    "ar.assist.anchor_unknown": {
        "en": "“{anchor}” is not a known place in this venue; a default position was used.",
        "id": "“{anchor}” bukan tempat yang dikenal di venue ini; posisi bawaan dipakai.",
    },
    "ar.assist.no_catalog_match": {
        "en": "No catalog item matches “{query}”.",
        "id": "Tidak ada item katalog yang cocok dengan “{query}”.",
    },
    "ar.assist.item_not_found": {
        "en": "No item in this scene matches “{ref}”.",
        "id": "Tidak ada item di adegan ini yang cocok dengan “{ref}”.",
    },
    "ar.assist.ambiguous": {
        "en": "Several items match “{ref}”; {name} was chosen.",
        "id": "Beberapa item cocok dengan “{ref}”; {name} yang dipilih.",
    },
    "ar.assist.item_locked": {
        "en": "{name} was not changed: {reason}",
        "id": "{name} tidak diubah: {reason}",
    },
    "ar.assist.invalid_placement": {
        "en": "{name} cannot be placed there: {reason}",
        "id": "{name} tidak dapat ditempatkan di sana: {reason}",
    },
    "ar.assist.count_limited": {
        "en": "At most {max} items can be added at once.",
        "id": "Maksimal {max} item dapat ditambahkan sekaligus.",
    },
    "ar.assist.too_many_ops": {
        "en": "At most {max} changes can be proposed at once.",
        "id": "Maksimal {max} perubahan dapat diusulkan sekaligus.",
    },
    "ar.assist.move_unclear": {
        "en": "Say where to move {name} (for example “1 meter to the left”).",
        "id": "Sebutkan ke mana {name} digeser (misalnya “1 meter ke kiri”).",
    },
}

register_messages(MESSAGES)

__all__ = ["MESSAGES"]
