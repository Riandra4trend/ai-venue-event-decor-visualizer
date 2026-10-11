"""Messages of the preview pipeline (B5) in English and Indonesian (same ``{placeholders}``)."""

from __future__ import annotations

from app.core.i18n import register_messages

MESSAGES: dict[str, dict[str, str]] = {
    "previews.scene_venue_mismatch": {
        "en": "This option belongs to an event at another venue than the photo.",
        "id": "Opsi ini milik acara di venue lain, bukan venue foto ini.",
    },
    "previews.region_required": {
        "en": "A region edit needs a brushed area or a zone and an instruction.",
        "id": "Edit area memerlukan area yang ditandai atau sebuah zona beserta instruksinya.",
    },
    "previews.no_target_zones": {
        "en": "There is nothing to decorate in this photo yet: select zones, add elements to the brief or "
        "brush a region (the photo may still be being analysed).",
        "id": "Belum ada area yang bisa didekorasi di foto ini: pilih zona, tambahkan elemen pada brief, atau "
        "tandai area dengan kuas (foto mungkin masih dianalisis).",
    },
    "previews.zone_not_in_photo": {
        "en": "Zone {zone_id} does not belong to this photo.",
        "id": "Zona {zone_id} bukan bagian dari foto ini.",
    },
    "previews.region_mask_invalid": {
        "en": "The brushed region could not be read. Send a PNG mask (white = selected area).",
        "id": "Area yang ditandai tidak dapat dibaca. Kirim mask PNG (putih = area terpilih).",
    },
    "previews.region_mask_too_large": {
        "en": "The region mask is too large (maximum {max_mb} MB).",
        "id": "Mask area terlalu besar (maksimal {max_mb} MB).",
    },
    "previews.region_mask_size": {
        "en": "The region mask must match the photo size ({width}×{height} px).",
        "id": "Ukuran mask area harus sama dengan ukuran foto ({width}×{height} px).",
    },
    "previews.region_empty": {
        "en": "The selected region is empty. Brush over the area you want to change.",
        "id": "Area yang dipilih kosong. Tandai dengan kuas bagian yang ingin diubah.",
    },
    "previews.too_many_pending": {
        "en": "Your team already has {limit} previews in progress. Please wait until one finishes.",
        "id": "Tim Anda sudah memiliki {limit} pratinjau yang sedang diproses. Tunggu hingga salah satunya selesai.",
    },
    "previews.brief_not_found": {
        "en": "Design brief not found.",
        "id": "Brief desain tidak ditemukan.",
    },
    "previews.generation_not_found": {
        "en": "Preview request not found.",
        "id": "Permintaan pratinjau tidak ditemukan.",
    },
    "previews.image_not_found": {
        "en": "Preview image not found.",
        "id": "Gambar pratinjau tidak ditemukan.",
    },
    "previews.image_in_use": {
        "en": "This preview is used as the area image of an option. Choose another image for that area first.",
        "id": "Pratinjau ini dipakai sebagai gambar area pada sebuah opsi. Pilih gambar lain untuk area itu terlebih dahulu.",
    },
    "previews.zoom_rect_invalid": {
        "en": "The zoom area must lie inside the image (x, y, width and height between 0 and 1).",
        "id": "Area zoom harus berada di dalam gambar (x, y, lebar, dan tinggi antara 0 dan 1).",
    },
    "previews.zoom_too_small": {
        "en": "The zoom area is too small (at least {min_px} px on each side).",
        "id": "Area zoom terlalu kecil (minimal {min_px} px di setiap sisi).",
    },
    "previews.zoom_too_large": {
        "en": "The zoomed image would be too large (at most {max_px} px).",
        "id": "Gambar hasil zoom akan terlalu besar (maksimal {max_px} px).",
    },
    "previews.photo_unavailable": {
        "en": "The venue photo of this preview is no longer available.",
        "id": "Foto venue untuk pratinjau ini sudah tidak tersedia.",
    },
    "previews.photo_file_missing": {
        "en": "The stored venue photo could not be read.",
        "id": "Foto venue yang tersimpan tidak dapat dibaca.",
    },
    "previews.edit_unavailable": {
        "en": "The preview could not be rendered right now. It will be retried automatically.",
        "id": "Pratinjau belum dapat dibuat saat ini. Sistem akan mencobanya lagi secara otomatis.",
    },
    "previews.zone_mask_missing": {
        "en": "The mask of zone {zone_id} could not be read.",
        "id": "Mask zona {zone_id} tidak dapat dibaca.",
    },
}

register_messages(MESSAGES)
