"""Messages of package B1 – venues, capture, photo rights, sharing, markers, alignment, twin.

Every error code raised by ``app/api/routers/venues.py`` and ``app/services/venues/**`` is registered here in
English and Indonesian with identical ``{placeholders}`` (``tests/test_venues.py`` checks it). Codes shared with
the foundation (``venue.not_found``, ``venue.access_denied``, ``photo.not_found``, ``payload_too_large``,
``image.*``, ``privacy.unavailable``) are registered there.
"""

from __future__ import annotations

from app.core.i18n import register_messages

MESSAGES: dict[str, dict[str, str]] = {
    # --- venues ----------------------------------------------------------------------------------
    "venue.in_use": {
        "en": "This venue is used by {count} upcoming event(s) and cannot be deleted.",
        "id": "Venue ini dipakai oleh {count} acara mendatang sehingga tidak dapat dihapus.",
    },
    "venue.official_not_allowed": {
        "en": "Only venue-owner organizations can publish an official venue.",
        "id": "Hanya organisasi pemilik venue yang dapat menerbitkan venue resmi.",
    },
    "venue.owner_only": {
        "en": "Only the organization that owns this venue can change {field}.",
        "id": "Hanya organisasi pemilik venue yang dapat mengubah {field}.",
    },
    # --- photo rights (DV-FR-74) -----------------------------------------------------------------
    "venue.rights_reuse_requires_license": {
        "en": "Reuse can only be allowed when the photos are your own or you have the owner's permission.",
        "id": "Penggunaan ulang hanya dapat diizinkan jika foto milik Anda sendiri atau ada izin dari pemiliknya.",
    },
    "venue.document_unsupported": {
        "en": "Unsupported document. Please upload a PDF, JPEG or PNG file.",
        "id": "Dokumen tidak didukung. Silakan unggah berkas PDF, JPEG, atau PNG.",
    },
    "venue.document_not_found": {
        "en": "No permission document has been uploaded for this venue.",
        "id": "Belum ada dokumen izin yang diunggah untuk venue ini.",
    },
    # --- sharing (DV-FR-02/94) -------------------------------------------------------------------
    "venue.reuse_not_permitted": {
        "en": "Record the photo rights with reuse allowed before sharing this venue.",
        "id": "Catat hak foto dengan izin penggunaan ulang sebelum membagikan venue ini.",
    },
    "venue.share_self": {
        "en": "A venue cannot be shared with its own organization.",
        "id": "Venue tidak dapat dibagikan ke organisasinya sendiri.",
    },
    "venue.share_org_not_found": {
        "en": "Organization not found.",
        "id": "Organisasi tidak ditemukan.",
    },
    "venue.share_not_found": {
        "en": "Share not found.",
        "id": "Akses berbagi tidak ditemukan.",
    },
    # --- markers (DV-FR-100/102) -----------------------------------------------------------------
    "venue.marker_not_found": {"en": "Marker not found.", "id": "Penanda tidak ditemukan."},
    "venue.marker_code_taken": {
        "en": "Marker code {code} is already used in this venue.",
        "id": "Kode penanda {code} sudah dipakai di venue ini.",
    },
    "venue.marker_code_range": {
        "en": "Marker code must be between {min} and {max} for this marker type.",
        "id": "Kode penanda harus antara {min} dan {max} untuk jenis penanda ini.",
    },
    "venue.marker_codes_exhausted": {
        "en": "All marker codes ({min}-{max}) are already used in this venue.",
        "id": "Semua kode penanda ({min}-{max}) sudah dipakai di venue ini.",
    },
    "venue.marker_primary_required": {
        "en": "A venue needs one primary marker. Make another marker primary instead.",
        "id": "Venue memerlukan satu penanda utama. Jadikan penanda lain sebagai penanda utama.",
    },
    "venue.official_read_only": {
        "en": "This is an official venue: its markers, twin and alignment can only be changed by the venue owner.",
        "id": "Ini venue resmi: penanda, twin, dan penyelarasannya hanya dapat diubah oleh pemilik venue.",
    },
    # --- alignment points & frame ----------------------------------------------------------------
    "venue.alignment_point_not_found": {
        "en": "Alignment point not found.",
        "id": "Titik penyelarasan tidak ditemukan.",
    },
    "venue.alignment_point_off_floor": {
        "en": "Alignment points should lie on the floor (height {y} m). Two-point alignment uses floor taps.",
        "id": "Titik penyelarasan sebaiknya berada di lantai (tinggi {y} m). Penyelarasan dua titik memakai ketukan di lantai.",
    },
    "venue.no_primary_marker": {
        "en": "Add a primary marker before using the marker as the venue frame.",
        "id": "Tambahkan penanda utama sebelum memakai penanda sebagai kerangka venue.",
    },
    "venue.no_twin": {
        "en": "Upload a 3D twin before using it as the venue frame.",
        "id": "Unggah twin 3D sebelum memakainya sebagai kerangka venue.",
    },
    # --- twin (DV-FR-04/95) ----------------------------------------------------------------------
    "venue.twin_not_found": {"en": "This venue has no 3D twin.", "id": "Venue ini belum memiliki twin 3D."},
    "venue.twin_invalid": {
        "en": "The file is not a binary glTF (.glb) model.",
        "id": "Berkas ini bukan model glTF biner (.glb).",
    },
    "venue.twin_unsupported_version": {
        "en": "Unsupported glTF version {version}. Please export glTF 2.0.",
        "id": "Versi glTF {version} tidak didukung. Silakan ekspor glTF 2.0.",
    },
    "venue.twin_length_mismatch": {
        "en": "The GLB file is incomplete or damaged ({actual} of {declared} bytes).",
        "id": "Berkas GLB tidak lengkap atau rusak ({actual} dari {declared} byte).",
    },
    "venue.twin_unreadable": {
        "en": "The 3D model could not be read. Please export it again as GLB.",
        "id": "Model 3D tidak dapat dibaca. Silakan ekspor ulang sebagai GLB.",
    },
    "venue.twin_empty": {
        "en": "The 3D model contains no geometry.",
        "id": "Model 3D tidak berisi geometri.",
    },
    "venue.twin_invalid_metadata": {
        "en": "The twin metadata is invalid: {reason}",
        "id": "Metadata twin tidak valid: {reason}",
    },
    # --- uploads -----------------------------------------------------------------------------------
    "venue.upload_missing": {
        "en": "Please choose a file to upload.",
        "id": "Silakan pilih berkas untuk diunggah.",
    },
}

register_messages(MESSAGES)

__all__ = ["MESSAGES"]
