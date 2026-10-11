"""Theme studio messages (package B3): error codes and brief warnings, English + Indonesian."""

from app.core.i18n import register_messages

MESSAGES: dict[str, dict[str, str]] = {
    # errors
    "themes.not_found": {"en": "Theme not found.", "id": "Tema tidak ditemukan."},
    "themes.preset_read_only": {
        "en": "Preset themes are read-only. Create your own theme from this preset to change it.",
        "id": "Tema preset tidak dapat diubah. Buat tema Anda sendiri dari preset ini untuk mengubahnya.",
    },
    "themes.key_taken": {
        "en": "A theme with the key '{key}' already exists.",
        "id": "Tema dengan kunci '{key}' sudah ada.",
    },
    "themes.brief_not_found": {"en": "Design brief not found.", "id": "Brief desain tidak ditemukan."},
    "themes.reference_not_found": {"en": "Reference image not found.", "id": "Gambar referensi tidak ditemukan."},
    "themes.scene_event_mismatch": {
        "en": "The option does not belong to this event.",
        "id": "Opsi ini bukan milik acara tersebut.",
    },
    # brief warnings (stored in the brief's language)
    "themes.warning.invalid_color": {
        "en": "{field}: '{value}' is not a valid color and was removed.",
        "id": "{field}: '{value}' bukan warna yang valid dan dihapus.",
    },
    "themes.warning.invalid_value": {
        "en": "{field}: '{value}' is not allowed and was removed.",
        "id": "{field}: '{value}' tidak diizinkan dan dihapus.",
    },
    "themes.warning.value_changed": {
        "en": "{field}: '{value}' was changed to '{fixed}'.",
        "id": "{field}: '{value}' diubah menjadi '{fixed}'.",
    },
    "themes.warning.palette_filled": {
        "en": "The palette was completed with colors from the base theme.",
        "id": "Palet dilengkapi dengan warna dari tema dasar.",
    },
    "themes.warning.palette_trimmed": {
        "en": "The palette was limited to {max} colors.",
        "id": "Palet dibatasi menjadi {max} warna.",
    },
    "themes.warning.catalog_item_removed": {
        "en": "Catalog item {item_id} is not in your catalog and was removed.",
        "id": "Item katalog {item_id} tidak ada di katalog Anda dan dihapus.",
    },
    "themes.warning.variant_removed": {
        "en": "Variant {variant_id} does not belong to catalog item {item_id} and was removed.",
        "id": "Varian {variant_id} bukan milik item katalog {item_id} dan dihapus.",
    },
    "themes.warning.brand_colors_missing": {
        "en": "Your organization has no brand colors yet, so a neutral palette is used. Add brand colors in "
              "Settings.",
        "id": "Organisasi Anda belum memiliki warna brand sehingga palet netral digunakan. Tambahkan warna brand "
              "di Pengaturan.",
    },
}

register_messages(MESSAGES)
