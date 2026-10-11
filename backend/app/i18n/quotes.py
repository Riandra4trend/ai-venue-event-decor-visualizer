"""B8 messages: bill of materials, quotes, proposals, setup guide & checklist, availability (en + id).

Every error code raised by the quotes package, every BOM warning code and every user-facing string of the
generated PDFs lives here, in both languages with identical ``{placeholders}``.
"""

from __future__ import annotations

from app.core.i18n import register_messages

MESSAGES: dict[str, dict[str, str]] = {
    # ------------------------------------------------------------------------------------------
    # errors
    # ------------------------------------------------------------------------------------------
    "bom.not_found": {"en": "Bill of materials not found.", "id": "Daftar kebutuhan (BOM) tidak ditemukan."},
    "bom.line_not_found": {"en": "BOM line not found.", "id": "Baris BOM tidak ditemukan."},
    "bom.no_approved_scene": {
        "en": "This event has no approved option yet. Approve an option or choose one explicitly.",
        "id": "Acara ini belum memiliki opsi yang disetujui. Setujui satu opsi atau pilih opsinya secara langsung.",
    },
    "bom.final": {
        "en": "This bill of materials is final and can no longer be changed.",
        "id": "Daftar kebutuhan ini sudah final dan tidak dapat diubah lagi.",
    },
    "bom.line_not_manual": {
        "en": "Only manual lines can be deleted. Set the quantity to 0 to drop a computed line.",
        "id": "Hanya baris manual yang dapat dihapus. Ubah jumlah menjadi 0 untuk menghilangkan baris hasil hitungan.",
    },
    "bom.scene_not_in_event": {
        "en": "The option does not belong to this event.",
        "id": "Opsi tersebut bukan bagian dari acara ini.",
    },
    "quote.not_found": {"en": "Quote not found.", "id": "Penawaran tidak ditemukan."},
    "quote.not_draft": {
        "en": "Only draft quotes can be edited. Create a new quote to change prices.",
        "id": "Hanya penawaran berstatus draf yang dapat diubah. Buat penawaran baru untuk mengubah harga.",
    },
    "quote.invalid_transition": {
        "en": "A quote cannot change from {from_status} to {to_status}.",
        "id": "Status penawaran tidak dapat berubah dari {from_status} menjadi {to_status}.",
    },
    "quote.expired": {
        "en": "This quote expired on {valid_until}. Create a new quote for the client.",
        "id": "Penawaran ini kedaluwarsa pada {valid_until}. Buat penawaran baru untuk klien.",
    },
    "quote.package_not_found": {"en": "Package not found.", "id": "Paket tidak ditemukan."},
    "quote.package_inactive": {
        "en": "This package is no longer active.",
        "id": "Paket ini sudah tidak aktif.",
    },
    "quote.bom_other_event": {
        "en": "The bill of materials belongs to another event.",
        "id": "Daftar kebutuhan tersebut milik acara lain.",
    },
    "quote.number_unavailable": {
        "en": "A quote number could not be allocated. Please try again.",
        "id": "Nomor penawaran tidak dapat dibuat. Silakan coba lagi.",
    },
    "quote.proposal_failed": {
        "en": "The proposal could not be generated.",
        "id": "Proposal tidak dapat dibuat.",
    },
    "setup.not_found": {
        "en": "No setup guide has been created for this event yet.",
        "id": "Belum ada panduan setup untuk acara ini.",
    },
    "setup.no_approved_scene": {
        "en": "This event has no approved option yet. Approve an option or choose one explicitly.",
        "id": "Acara ini belum memiliki opsi yang disetujui. Setujui satu opsi atau pilih opsinya secara langsung.",
    },
    "setup.checklist_item_not_found": {
        "en": "Checklist item not found.",
        "id": "Item checklist tidak ditemukan.",
    },
    # ------------------------------------------------------------------------------------------
    # BOM warnings (stored as {code, params}; rendered in the reader's language)
    # ------------------------------------------------------------------------------------------
    "bom.warning.aisle_default": {
        "en": "No aisle measurement found: a default aisle length of {value} m was used. Measure the aisle "
        "or calibrate the aisle photo for an accurate runner length.",
        "id": "Ukuran aisle tidak ditemukan: dipakai panjang aisle bawaan {value} m. Ukur aisle atau kalibrasi "
        "foto aisle agar panjang karpet akurat.",
    },
    "bom.warning.ceiling_default": {
        "en": "No ceiling measurement found: a default ceiling area of {value} m² was used. Enter the ceiling "
        "area or the venue floor area for an accurate drape length.",
        "id": "Ukuran plafon tidak ditemukan: dipakai luas plafon bawaan {value} m². Isi luas plafon atau luas "
        "lantai venue agar panjang draperi akurat.",
    },
    "bom.warning.ceiling_estimated": {
        "en": "No ceiling measurement found: the ceiling area was estimated as {value} m² from {guests} guests "
        "({per_guest} m² per guest). Enter the real ceiling area for an accurate drape length.",
        "id": "Ukuran plafon tidak ditemukan: luas plafon diperkirakan {value} m² dari {guests} tamu "
        "({per_guest} m² per tamu). Isi luas plafon sebenarnya agar panjang draperi akurat.",
    },
    "bom.warning.low_confidence": {
        "en": "The {measurement} ({value} {unit}) was estimated from a photo with low confidence. Check it on site.",
        "id": "{measurement} ({value} {unit}) diperkirakan dari foto dengan tingkat keyakinan rendah. Periksa di "
        "lokasi.",
    },
    "bom.warning.concept_excluded": {
        "en": "\"{name}\" is a concept item (inspiration only) and was left out: it is not buildable.",
        "id": "\"{name}\" adalah item konsep (hanya inspirasi) sehingga tidak dimasukkan: belum dapat dibuat.",
    },
    "bom.warning.item_unavailable": {
        "en": "\"{name}\" is no longer in the catalog and was left out.",
        "id": "\"{name}\" sudah tidak ada di katalog sehingga tidak dimasukkan.",
    },
    "bom.warning.item_archived": {
        "en": "\"{name}\" is archived in the catalog. Check that it can still be delivered.",
        "id": "\"{name}\" sudah diarsipkan di katalog. Pastikan item ini masih dapat disediakan.",
    },
    "bom.warning.zero_price": {
        "en": "\"{name}\" has no price (Rp 0). Set its price in the catalog before quoting.",
        "id": "\"{name}\" belum memiliki harga (Rp 0). Atur harganya di katalog sebelum membuat penawaran.",
    },
    "bom.warning.stock_short": {
        "en": "\"{name}\": {quantity} needed but only {stock} in stock.",
        "id": "\"{name}\": dibutuhkan {quantity} tetapi stok hanya {stock}.",
    },
    "bom.warning.multiple_views": {
        "en": "\"{name}\" is placed in {views} different views. If they show the same piece from different "
        "angles, lower the quantity.",
        "id": "\"{name}\" ditempatkan di {views} tampilan berbeda. Jika itu benda yang sama dari sudut berbeda, "
        "kurangi jumlahnya.",
    },
    "bom.warning.multiple_variants": {
        "en": "\"{name}\" is used in {variants} variants; each variant line was computed for the whole event. "
        "Adjust the split between variants.",
        "id": "\"{name}\" dipakai dalam {variants} varian; setiap baris varian dihitung untuk seluruh acara. "
        "Sesuaikan pembagian antarvarian.",
    },
    "bom.warning.no_guests": {
        "en": "The guest count is 0, so items counted per guest, per table or per chair have no quantity.",
        "id": "Jumlah tamu 0 sehingga item yang dihitung per tamu, per meja, atau per kursi tidak memiliki jumlah.",
    },
    "bom.warning.empty": {
        "en": "The option has no catalog items yet: place items or link catalog items in the brief.",
        "id": "Opsi ini belum memiliki item katalog: tempatkan item atau tautkan item katalog di brief.",
    },
    # ------------------------------------------------------------------------------------------
    # BOM formulas (basis.formula) — numbers are pre-formatted per language
    # ------------------------------------------------------------------------------------------
    "bom.formula.per_placement": {
        "en": "Placed {count}× in the design = {result} {unit}",
        "id": "Ditempatkan {count}× dalam desain = {result} {unit}",
    },
    "bom.formula.per_placement_hint": {
        "en": "Not placed; quantity from the design brief = {result} {unit}",
        "id": "Belum ditempatkan; jumlah dari brief desain = {result} {unit}",
    },
    "bom.formula.per_placement_default": {
        "en": "Not placed; 1 assumed = {result} {unit}",
        "id": "Belum ditempatkan; diasumsikan 1 = {result} {unit}",
    },
    "bom.formula.per_event": {
        "en": "{qty} per event = {result} {unit}",
        "id": "{qty} per acara = {result} {unit}",
    },
    "bom.formula.per_table": {
        "en": "{tables} tables × {per_table} per table = {result} {unit}",
        "id": "{tables} meja × {per_table} per meja = {result} {unit}",
    },
    "bom.formula.per_chair": {
        "en": "{chairs} chairs ({guests} guests + {buffer}% buffer) × {per_chair} per chair = {result} {unit}",
        "id": "{chairs} kursi ({guests} tamu + cadangan {buffer}%) × {per_chair} per kursi = {result} {unit}",
    },
    "bom.formula.per_guest": {
        "en": "{guests} guests × {per_guest} per guest = {result} {unit}",
        "id": "{guests} tamu × {per_guest} per tamu = {result} {unit}",
    },
    "bom.formula.per_meter_aisle": {
        "en": "Aisle {aisle} m + {allowance} m allowance, rounded up to 0.5 m = {result} {unit}",
        "id": "Aisle {aisle} m + cadangan {allowance} m, dibulatkan ke atas per 0,5 m = {result} {unit}",
    },
    "bom.formula.per_m2_ceiling": {
        "en": "Ceiling {area} m² × {factor} m per m², rounded up to 0.5 m = {result} {unit}",
        "id": "Plafon {area} m² × {factor} m per m², dibulatkan ke atas per 0,5 m = {result} {unit}",
    },
    "bom.formula.per_arrangement_stems": {
        "en": "{arrangements} arrangements ({arrangements_source}) × {stems} stems (size {size}) × {density} "
        "density ({mult}) = {result} {unit}",
        "id": "{arrangements} rangkaian ({arrangements_source}) × {stems} tangkai (ukuran {size}) × kepadatan "
        "{density} ({mult}) = {result} {unit}",
    },
    "bom.formula.rounded_up": {
        "en": "{formula} (rounded up to whole units)",
        "id": "{formula} (dibulatkan ke atas ke satuan utuh)",
    },
    "bom.formula.manual": {"en": "Added manually", "id": "Ditambahkan manual"},
    "bom.arrangements.explicit": {"en": "set on the item", "id": "diatur pada item"},
    "bom.arrangements.linked": {"en": "linked items", "id": "item tertaut"},
    "bom.arrangements.placements": {"en": "placed", "id": "ditempatkan"},
    "bom.arrangements.tables": {"en": "one per table", "id": "satu per meja"},
    "bom.arrangements.hint": {"en": "from the brief", "id": "dari brief"},
    "bom.arrangements.default": {"en": "1 assumed", "id": "diasumsikan 1"},
    "bom.density.low": {"en": "low", "id": "rendah"},
    "bom.density.medium": {"en": "medium", "id": "sedang"},
    "bom.density.high": {"en": "high", "id": "tinggi"},
    "bom.measurement.aisle_length": {"en": "aisle length", "id": "Panjang aisle"},
    "bom.measurement.ceiling_area": {"en": "ceiling area", "id": "Luas plafon"},
    # ------------------------------------------------------------------------------------------
    # areas (BOM / setup guide grouping)
    # ------------------------------------------------------------------------------------------
    "quotes.area.general": {"en": "General", "id": "Umum"},
    "quotes.area.tables": {"en": "Guest tables", "id": "Meja tamu"},
    "quotes.area.manual": {"en": "Additional items", "id": "Item tambahan"},
    "quotes.area.venue3d": {"en": "3D layout", "id": "Tata letak 3D"},
    # ------------------------------------------------------------------------------------------
    # setup guide positions
    # ------------------------------------------------------------------------------------------
    "setup.pos.h.left": {"en": "left", "id": "kiri"},
    "setup.pos.h.center_left": {"en": "center-left", "id": "tengah-kiri"},
    "setup.pos.h.center": {"en": "center", "id": "tengah"},
    "setup.pos.h.center_right": {"en": "center-right", "id": "tengah-kanan"},
    "setup.pos.h.right": {"en": "right", "id": "kanan"},
    "setup.pos.d.front": {"en": "in the foreground", "id": "di bagian depan"},
    "setup.pos.d.middle": {"en": "mid-room", "id": "di bagian tengah ruangan"},
    "setup.pos.d.back": {"en": "toward the back", "id": "di bagian belakang"},
    "setup.pos.distance": {
        "en": "about {distance} m from where the photo was taken",
        "id": "sekitar {distance} m dari posisi pengambilan foto",
    },
    "setup.pos.aisle_start": {"en": "near the aisle start", "id": "dekat awal aisle"},
    "setup.pos.aisle_middle": {"en": "midway along the aisle", "id": "di tengah aisle"},
    "setup.pos.aisle_end": {"en": "near the aisle end", "id": "dekat ujung aisle"},
    "setup.pos.on": {"en": "on the {zone}", "id": "di atas {zone}"},
    "setup.pos.at": {"en": "at the {zone}", "id": "di area {zone}"},
    "setup.pos.in_front_of": {"en": "in front of the {zone}", "id": "di depan {zone}"},
    "setup.pos.near": {"en": "near the {zone}", "id": "dekat {zone}"},
    "setup.pos.beside": {"en": "beside the {zone}", "id": "di samping {zone}"},
    "setup.pos.marker": {
        "en": "{right} m {right_dir} and {forward} m {forward_dir} marker {code}{label}",
        "id": "{right} m ke {right_dir} dan {forward} m ke {forward_dir} dari penanda {code}{label}",
    },
    "setup.pos.dir.right": {"en": "to the right", "id": "kanan"},
    "setup.pos.dir.left": {"en": "to the left", "id": "kiri"},
    "setup.pos.dir.front": {"en": "in front of", "id": "depan"},
    "setup.pos.dir.behind": {"en": "behind", "id": "belakang"},
    "setup.pos.origin": {
        "en": "x = {x} m, z = {z} m from the venue origin",
        "id": "x = {x} m, z = {z} m dari titik nol venue",
    },
    "setup.pos.unknown": {"en": "position not set", "id": "posisi belum ditentukan"},
    "setup.origin.marker": {
        "en": "Positions are measured from the primary marker {code}{label}: stand facing the printed marker; "
        "\"right\" and \"in front\" are as seen from there.",
        "id": "Posisi diukur dari penanda utama {code}{label}: berdirilah menghadap penanda cetak; \"kanan\" dan "
        "\"depan\" dilihat dari posisi itu.",
    },
    "setup.origin.twin": {
        "en": "Positions are measured from the origin of the venue's 3D twin (x to the right, z forward).",
        "id": "Posisi diukur dari titik nol twin 3D venue (x ke kanan, z ke depan).",
    },
    "setup.origin.none": {
        "en": "The venue has no printed marker yet; 3D positions are relative to the venue origin.",
        "id": "Venue belum memiliki penanda cetak; posisi 3D relatif terhadap titik nol venue.",
    },
    # ------------------------------------------------------------------------------------------
    # proposal text template (fallback when Gemini is unavailable)
    # ------------------------------------------------------------------------------------------
    "proposal.template.intro": {
        "en": "Thank you for considering {vendor} for your {event_type} at {venue}. We are delighted to "
        "present the decor concept we have prepared for your celebration.",
        "id": "Terima kasih telah mempercayakan dekorasi {event_type} Anda di {venue} kepada {vendor}. Dengan "
        "senang hati kami sampaikan konsep dekorasi yang telah kami siapkan untuk acara Anda.",
    },
    "proposal.template.concept": {
        "en": "The concept \"{theme}\" brings together {palette}.{elements}{items}",
        "id": "Konsep \"{theme}\" memadukan {palette}.{elements}{items}",
    },
    "proposal.template.concept_elements": {
        "en": " The design dresses {elements}.",
        "id": " Desain ini menghias {elements}.",
    },
    "proposal.template.concept_items": {
        "en": " Key pieces include {items}.",
        "id": " Elemen utamanya antara lain {items}.",
    },
    "proposal.template.closing": {
        "en": "We would be glad to refine any detail with you. Please confirm your chosen option so that we can "
        "reserve the decor for your date.",
        "id": "Kami dengan senang hati menyesuaikan setiap detail bersama Anda. Silakan konfirmasi opsi pilihan "
        "Anda agar kami dapat mengamankan dekorasi untuk tanggal acara Anda.",
    },
    "proposal.template.palette_default": {"en": "a harmonious colour palette", "id": "palet warna yang serasi"},
    "proposal.template.theme_default": {"en": "Signature decor", "id": "Dekorasi khas"},
    "proposal.template.event_default": {"en": "event", "id": "acara"},
    "proposal.and": {"en": "and", "id": "dan"},
    # ------------------------------------------------------------------------------------------
    # PDF labels
    # ------------------------------------------------------------------------------------------
    "pdf.proposal.title": {"en": "Decor proposal", "id": "Proposal dekorasi"},
    "pdf.proposal.prepared_for": {"en": "Prepared for", "id": "Disiapkan untuk"},
    "pdf.proposal.event_type": {"en": "Type", "id": "Jenis"},
    "pdf.proposal.date": {"en": "Date", "id": "Tanggal"},
    "pdf.proposal.venue": {"en": "Venue", "id": "Venue"},
    "pdf.proposal.guests": {"en": "Guests", "id": "Jumlah tamu"},
    "pdf.proposal.quote_number": {"en": "Quote no.", "id": "No. penawaran"},
    "pdf.proposal.issued": {"en": "Issued", "id": "Diterbitkan"},
    "pdf.proposal.concept": {"en": "Our concept", "id": "Konsep kami"},
    "pdf.proposal.previews": {"en": "Design previews", "id": "Pratinjau desain"},
    "pdf.proposal.option": {"en": "Option {label}: {name}", "id": "Opsi {label}: {name}"},
    "pdf.proposal.preview": {"en": "AI preview", "id": "Pratinjau AI"},
    "pdf.proposal.before": {"en": "Before (venue photo)", "id": "Sebelum (foto venue)"},
    "pdf.proposal.no_previews": {
        "en": "No previews have been selected for this option yet.",
        "id": "Belum ada pratinjau yang dipilih untuk opsi ini.",
    },
    "pdf.proposal.image_missing": {"en": "Image not available", "id": "Gambar tidak tersedia"},
    "pdf.proposal.items": {"en": "Items and quantities", "id": "Item dan jumlah"},
    "pdf.proposal.col_item": {"en": "Item", "id": "Item"},
    "pdf.proposal.col_qty": {"en": "Qty", "id": "Jml"},
    "pdf.proposal.col_unit": {"en": "Unit", "id": "Satuan"},
    "pdf.proposal.col_price": {"en": "Unit price", "id": "Harga satuan"},
    "pdf.proposal.col_total": {"en": "Total", "id": "Total"},
    "pdf.proposal.area_subtotal": {"en": "Subtotal {area}", "id": "Subtotal {area}"},
    "pdf.proposal.summary": {"en": "Price summary", "id": "Ringkasan harga"},
    "pdf.proposal.subtotal": {"en": "Subtotal", "id": "Subtotal"},
    "pdf.proposal.package_discount": {"en": "Package discount ({name})", "id": "Potongan paket ({name})"},
    "pdf.proposal.discount": {"en": "Discount: {label}", "id": "Diskon: {label}"},
    "pdf.proposal.fee": {"en": "{label}", "id": "{label}"},
    "pdf.proposal.tax": {"en": "VAT (PPN {rate})", "id": "PPN {rate}"},
    "pdf.proposal.no_tax": {"en": "VAT (not charged)", "id": "PPN (tidak dikenakan)"},
    "pdf.proposal.total": {"en": "Total", "id": "Total"},
    "pdf.proposal.deposit": {"en": "Deposit ({pct})", "id": "Uang muka ({pct})"},
    "pdf.proposal.valid_until": {"en": "Valid until", "id": "Berlaku hingga"},
    "pdf.proposal.notes": {"en": "Notes", "id": "Catatan"},
    "pdf.proposal.terms": {"en": "Terms and conditions", "id": "Syarat dan ketentuan"},
    "pdf.proposal.disclaimer": {
        "en": "AI previews are illustrations; the final decor may vary.",
        "id": "Pratinjau AI adalah ilustrasi; dekorasi akhir dapat berbeda.",
    },
    "pdf.proposal.closing_title": {"en": "Next steps", "id": "Langkah selanjutnya"},
    "pdf.page": {"en": "Page {page} of {total}", "id": "Halaman {page} dari {total}"},
    "pdf.setup.title": {"en": "Setup guide", "id": "Panduan setup"},
    "pdf.setup.option": {"en": "Option", "id": "Opsi"},
    "pdf.setup.generated": {"en": "Printed", "id": "Dicetak"},
    "pdf.setup.progress": {
        "en": "Progress: {done} done, {issue} with issues, {todo} to do ({percent}%)",
        "id": "Progres: {done} selesai, {issue} ada kendala, {todo} belum ({percent}%)",
    },
    "pdf.setup.items": {"en": "Items to place", "id": "Item yang dipasang"},
    "pdf.setup.materials": {"en": "Materials", "id": "Bahan dan perlengkapan"},
    "pdf.setup.col_check": {"en": "Done", "id": "Cek"},
    "pdf.setup.col_item": {"en": "Item", "id": "Item"},
    "pdf.setup.col_qty": {"en": "Qty", "id": "Jml"},
    "pdf.setup.col_position": {"en": "Position", "id": "Posisi"},
    "pdf.setup.col_actual": {"en": "Actual", "id": "Aktual"},
    "pdf.setup.col_notes": {"en": "Notes", "id": "Catatan"},
    "pdf.setup.preview": {"en": "Approved preview (AI preview)", "id": "Pratinjau disetujui (pratinjau AI)"},
    "pdf.setup.photo": {"en": "Venue photo", "id": "Foto venue"},
    "pdf.setup.no_items": {"en": "Nothing to place in this area.", "id": "Tidak ada item untuk area ini."},
}

register_messages(MESSAGES)

__all__ = ["MESSAGES"]
