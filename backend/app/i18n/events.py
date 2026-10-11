"""Messages of package B6 — clients, events, options (scenes), versions, placed items, templates, compare,
search and calendar. Every error code raised by ``app/services/events`` and ``app/api/routers/events.py`` is
registered here in English and Indonesian with identical ``{placeholders}``.
"""

from __future__ import annotations

from app.core.i18n import register_messages

MESSAGES: dict[str, dict[str, str]] = {
    # ---------------------------------------------------------------------------------- clients
    "events.client_not_found": {"en": "Client not found.", "id": "Klien tidak ditemukan."},
    "events.consent_required": {
        "en": "The client's consent to process personal data (UU PDP) is required.",
        "id": "Persetujuan klien untuk pemrosesan data pribadi (UU PDP) wajib diisi.",
    },
    "events.invalid_phone": {
        "en": "The phone number is not valid.",
        "id": "Nomor telepon tidak valid.",
    },
    "events.invalid_email": {"en": "The email address is not valid.", "id": "Alamat email tidak valid."},
    "events.client_erased": {
        "en": "This client's personal data has been erased; the client can no longer be changed or used.",
        "id": "Data pribadi klien ini sudah dihapus; klien tidak dapat diubah atau digunakan lagi.",
    },
    "events.client_has_events": {
        "en": "This client still has {count} event(s). Delete or move them first.",
        "id": "Klien ini masih memiliki {count} acara. Hapus atau pindahkan acaranya terlebih dahulu.",
    },
    # ----------------------------------------------------------------------------------- events
    "events.venue_not_usable": {
        "en": "Your organization may only view this venue; it cannot host your events.",
        "id": "Organisasi Anda hanya dapat melihat venue ini; venue ini tidak dapat dipakai untuk acara Anda.",
    },
    "events.invalid_transition": {
        "en": "The event status cannot change from {from_status} to {to_status}.",
        "id": "Status acara tidak dapat diubah dari {from_status} ke {to_status}.",
    },
    "events.cannot_delete": {
        "en": "Booked or completed events cannot be deleted.",
        "id": "Acara yang sudah terkonfirmasi atau selesai tidak dapat dihapus.",
    },
    "events.venue_change_blocked": {
        "en": "The venue cannot be changed because options already use photos of the current venue.",
        "id": "Venue tidak dapat diganti karena opsi sudah memakai foto venue saat ini.",
    },
    "events.invalid_layout": {
        "en": "The table layout is not valid.",
        "id": "Tata letak meja tidak valid.",
    },
    "events.invalid_date_range": {
        "en": "The start date must not be after the end date.",
        "id": "Tanggal mulai tidak boleh setelah tanggal akhir.",
    },
    "events.search_too_short": {
        "en": "Type at least {min_length} characters to search.",
        "id": "Ketik minimal {min_length} karakter untuk mencari.",
    },
    "events.calendar_range_too_large": {
        "en": "The calendar range may span at most {max_days} days.",
        "id": "Rentang kalender maksimal {max_days} hari.",
    },
    # ----------------------------------------------------------------------------------- scenes
    "events.too_many_options": {
        "en": "An event can have at most {max_options} options.",
        "id": "Satu acara maksimal memiliki {max_options} opsi.",
    },
    "events.label_taken": {
        "en": "Option {label} already exists for this event.",
        "id": "Opsi {label} sudah ada untuk acara ini.",
    },
    "events.source_required": {
        "en": "Choose what to start from ({field} is missing).",
        "id": "Pilih sumber untuk memulai ({field} belum diisi).",
    },
    "events.duplicate_other_event": {
        "en": "Only options of the same event can be duplicated.",
        "id": "Hanya opsi dari acara yang sama yang dapat diduplikasi.",
    },
    "events.theme_not_found": {"en": "Theme not found.", "id": "Tema tidak ditemukan."},
    "events.brief_not_found": {"en": "Design brief not found.", "id": "Brief desain tidak ditemukan."},
    "events.template_not_found": {"en": "Template not found.", "id": "Template tidak ditemukan."},
    "events.scene_approved": {
        "en": "An approved option cannot be deleted. Archive it or approve another option first.",
        "id": "Opsi yang sudah disetujui tidak dapat dihapus. Arsipkan atau setujui opsi lain terlebih dahulu.",
    },
    "events.invalid_scene_transition": {
        "en": "The option status cannot change from {from_status} to {to_status}.",
        "id": "Status opsi tidak dapat diubah dari {from_status} ke {to_status}.",
    },
    "events.invalid_scene_data": {
        "en": "The option data is not valid ({field}).",
        "id": "Data opsi tidak valid ({field}).",
    },
    "events.preview_invalid": {
        "en": "The selected preview cannot be used for this area ({reason}).",
        "id": "Pratinjau yang dipilih tidak dapat dipakai untuk area ini ({reason}).",
    },
    "events.photo_not_in_venue": {
        "en": "This photo does not belong to the event's venue.",
        "id": "Foto ini bukan milik venue acara.",
    },
    # ---------------------------------------------------------------------------- placed items
    "events.item_not_found": {"en": "Placed item not found.", "id": "Item yang ditempatkan tidak ditemukan."},
    "events.item_exists": {
        "en": "A placed item with this id already exists.",
        "id": "Item dengan id ini sudah ada.",
    },
    "scene.item_locked": {
        "en": "This item is locked. Unlock it before moving, rotating or resizing it.",
        "id": "Item ini dikunci. Buka kuncinya sebelum memindahkan, memutar, atau mengubah ukurannya.",
    },
    "events.invalid_op": {
        "en": "The item operation is not valid ({reason}).",
        "id": "Operasi item tidak valid ({reason}).",
    },
    "events.invalid_placement": {
        "en": "The value of {field} is not valid.",
        "id": "Nilai {field} tidak valid.",
    },
    "events.position_out_of_range": {
        "en": "The position is outside the allowed area.",
        "id": "Posisi berada di luar area yang diizinkan.",
    },
    "events.rotation_invalid": {
        "en": "The rotation is not valid.",
        "id": "Rotasi tidak valid.",
    },
    "events.scale_out_of_range": {
        "en": "The scale must be between {min} and {max}.",
        "id": "Skala harus antara {min} dan {max}.",
    },
    "events.quantity_out_of_range": {
        "en": "The quantity must be between {min} and {max}.",
        "id": "Jumlah harus antara {min} dan {max}.",
    },
    "events.photo_required": {
        "en": "Choose a venue photo for an item placed on a photo.",
        "id": "Pilih foto venue untuk item yang ditempatkan pada foto.",
    },
    "events.item_archived": {
        "en": "This catalog item is archived and cannot be placed.",
        "id": "Item katalog ini sudah diarsipkan dan tidak dapat ditempatkan.",
    },
    "events.variant_mismatch": {
        "en": "This variant does not belong to the catalog item.",
        "id": "Varian ini bukan milik item katalog tersebut.",
    },
    "events.zone_mismatch": {
        "en": "This zone does not belong to the item's photo.",
        "id": "Zona ini bukan bagian dari foto item.",
    },
    # -------------------------------------------------------------------------------- compare
    "events.compare_scene_count": {
        "en": "Choose {min} to {max} options to compare.",
        "id": "Pilih {min} sampai {max} opsi untuk dibandingkan.",
    },
    "events.compare_invalid_scene": {
        "en": "Only options of this event can be compared.",
        "id": "Hanya opsi dari acara ini yang dapat dibandingkan.",
    },
    # --------------------------------------------------------------------- generated texts (no errors)
    "events.default_option_name": {"en": "Option {label}", "id": "Opsi {label}"},
    "events.copy_name": {"en": "{name} (copy)", "id": "{name} (salinan)"},
    "events.version_shared": {"en": "Shared with client", "id": "Dibagikan ke klien"},
    "events.version_approved": {"en": "Approved", "id": "Disetujui"},
    "events.version_from_template": {
        "en": "Created from template “{name}”",
        "id": "Dibuat dari template “{name}”",
    },
    "events.version_from_theme": {
        "en": "Created from theme “{name}”",
        "id": "Dibuat dari tema “{name}”",
    },
    "events.version_duplicated": {
        "en": "Duplicated from option {label}",
        "id": "Diduplikasi dari opsi {label}",
    },
    # template fit report (skip reasons / warnings)
    "events.fit.no_matching_photo": {
        "en": "No photo of the target venue has the shot type “{shot_type}”.",
        "id": "Tidak ada foto venue tujuan dengan jenis foto “{shot_type}”.",
    },
    "events.fit.item_unavailable": {
        "en": "The catalog item no longer exists.",
        "id": "Item katalog sudah tidak ada.",
    },
    "events.fit.item_archived": {
        "en": "The catalog item is archived.",
        "id": "Item katalog sudah diarsipkan.",
    },
    "events.fit.invalid_placement": {
        "en": "The placement could not be fitted to the target venue.",
        "id": "Penempatan tidak dapat disesuaikan dengan venue tujuan.",
    },
    "events.fit.variant_unavailable": {
        "en": "A variant is no longer available; the item was placed without it.",
        "id": "Sebuah varian sudah tidak tersedia; item ditempatkan tanpa varian.",
    },
    "events.fit.target_dimensions_missing": {
        "en": "The target venue has no width/length; 3D positions were kept in absolute meters.",
        "id": "Venue tujuan belum memiliki lebar/panjang; posisi 3D tetap dalam meter absolut.",
    },
    "events.fit.source_dimensions_missing": {
        "en": "The template was saved without venue dimensions; 3D positions use absolute meters.",
        "id": "Template disimpan tanpa ukuran venue; posisi 3D memakai meter absolut.",
    },
    "events.fit.clamped": {
        "en": "{count} item(s) were moved inside the room.",
        "id": "{count} item dipindahkan ke dalam ruangan.",
    },
    "events.fit.theme_unavailable": {
        "en": "The template's theme is no longer available.",
        "id": "Tema template sudah tidak tersedia.",
    },
    "events.fit.venue_not_accessible": {
        "en": "The photos of the event's venue are not accessible; photo placements were skipped.",
        "id": "Foto venue acara tidak dapat diakses; penempatan pada foto dilewati.",
    },
}

register_messages(MESSAGES)

__all__ = ["MESSAGES"]
