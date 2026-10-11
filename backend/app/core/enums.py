"""Domain enumerations (ARCHITECTURE §2.4), mirrored in ``frontend/src/lib/enums.ts``.

Every enum is a ``StrEnum`` whose members are named exactly like their values (``Role.owner == "owner"``),
so members compare equal to plain strings and serialise as strings. For robustness, upper-case
attribute access is accepted as an alias (``Role.OWNER is Role.owner``).

Database columns store the plain string value (``String`` columns, not SQL enums), so adding a value
never needs a migration.

``ENUM_LABELS[enum_name][value] == {"en": ..., "id": ...}`` holds the user-facing labels for every value;
``GET /api/v1/meta/enums`` serves them.
"""

from __future__ import annotations

from enum import EnumType, StrEnum
from typing import Any


class _AliasEnumType(EnumType):
    """Enum metaclass that resolves ``Enum.UPPER_NAME`` to the lower-case member of the same name."""

    def __getattr__(cls, name: str) -> Any:
        if not name.startswith("_"):
            members = cls.__dict__.get("_member_map_") or {}
            lowered = name.lower()
            if lowered != name and lowered in members:
                return members[lowered]
        raise AttributeError(name)


class DVEnum(StrEnum, metaclass=_AliasEnumType):
    """Base class for all domain enums."""

    @classmethod
    def values(cls) -> list[str]:
        return [m.value for m in cls]

    @classmethod
    def has(cls, value: object) -> bool:
        return isinstance(value, str) and value in cls._value2member_map_


class Role(DVEnum):
    owner = "owner"
    designer = "designer"
    sales = "sales"
    crew = "crew"


class OrgKind(DVEnum):
    decorator = "decorator"
    venue_owner = "venue_owner"
    organizer = "organizer"
    interior_designer = "interior_designer"
    retail = "retail"
    booth_builder = "booth_builder"


class VenueType(DVEnum):
    ballroom = "ballroom"
    garden = "garden"
    hall = "hall"
    restaurant = "restaurant"
    home = "home"
    store = "store"
    exhibition_hall = "exhibition_hall"
    outdoor = "outdoor"
    other = "other"


class VenueSharePermission(DVEnum):
    view = "view"
    use = "use"
    edit = "edit"


class FrameSource(DVEnum):
    none = "none"
    marker = "marker"
    twin = "twin"
    manual = "manual"


class MarkerKind(DVEnum):
    aruco = "aruco"
    qr = "qr"
    image = "image"


class MarkerMount(DVEnum):
    wall = "wall"
    floor = "floor"
    stand = "stand"


class ShotType(DVEnum):
    entrance = "entrance"
    aisle = "aisle"
    pelaminan = "pelaminan"
    stage = "stage"
    ceiling = "ceiling"
    guest_tables = "guest_tables"
    photo_booth = "photo_booth"
    backdrop = "backdrop"
    seating = "seating"
    registration = "registration"
    booth_area = "booth_area"
    window_display = "window_display"
    room = "room"
    general = "general"


class ZoneLabel(DVEnum):
    wall = "wall"
    ceiling = "ceiling"
    floor = "floor"
    carpet = "carpet"
    stage = "stage"
    pelaminan = "pelaminan"
    backdrop = "backdrop"
    aisle = "aisle"
    entrance = "entrance"
    table = "table"
    chair = "chair"
    pillar = "pillar"
    window = "window"
    door = "door"
    other = "other"


#: Zone labels that are structure-protected by default (DV-FR-71).
PROTECTED_ZONE_LABELS: frozenset[str] = frozenset(
    {ZoneLabel.wall, ZoneLabel.ceiling, ZoneLabel.window, ZoneLabel.door, ZoneLabel.pillar}
)


class ItemCategory(DVEnum):
    arch = "arch"
    backdrop = "backdrop"
    flower_stand = "flower_stand"
    centerpiece = "centerpiece"
    ceiling_drape = "ceiling_drape"
    chandelier = "chandelier"
    lighting = "lighting"
    aisle_runner = "aisle_runner"
    table_linen = "table_linen"
    chair = "chair"
    chair_cover = "chair_cover"
    gate = "gate"
    signage = "signage"
    carpet = "carpet"
    stage = "stage"
    pelaminan = "pelaminan"
    florals = "florals"
    props = "props"
    furniture = "furniture"
    table = "table"
    other = "other"


class PricingMode(DVEnum):
    rental = "rental"
    sale = "sale"


class Unit(DVEnum):
    pcs = "pcs"
    set = "set"
    m = "m"
    m2 = "m2"
    stem = "stem"


class QuantityRule(DVEnum):
    per_placement = "per_placement"
    per_event = "per_event"
    per_table = "per_table"
    per_chair = "per_chair"
    per_guest = "per_guest"
    per_meter_aisle = "per_meter_aisle"
    per_m2_ceiling = "per_m2_ceiling"
    per_arrangement_stems = "per_arrangement_stems"


class EventType(DVEnum):
    wedding = "wedding"
    engagement = "engagement"
    sangjit = "sangjit"
    corporate = "corporate"
    product_launch = "product_launch"
    birthday = "birthday"
    exhibition = "exhibition"
    retail = "retail"
    interior = "interior"
    other = "other"


class EventStatus(DVEnum):
    lead = "lead"
    concept = "concept"
    proposal_sent = "proposal_sent"
    approved = "approved"
    booked = "booked"
    completed = "completed"
    cancelled = "cancelled"
    lost = "lost"


class SceneStatus(DVEnum):
    draft = "draft"
    internal_review = "internal_review"
    client_visible = "client_visible"
    client_selected = "client_selected"
    approved = "approved"
    archived = "archived"


class VersionSource(DVEnum):
    manual = "manual"
    auto = "auto"
    change_request = "change_request"
    restore = "restore"
    template = "template"
    ai = "ai"
    ar_session = "ar_session"


class JobStatus(DVEnum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"


#: Job states after which nothing changes any more.
TERMINAL_JOB_STATUSES: frozenset[str] = frozenset(
    {JobStatus.succeeded, JobStatus.failed, JobStatus.cancelled}
)


class GenerationMode(DVEnum):
    catalog = "catalog"
    inspiration = "inspiration"
    recolor = "recolor"
    region_edit = "region_edit"


class AssetKind(DVEnum):
    item = "item"
    concept = "concept"


class Model3DStatus(DVEnum):
    none = "none"
    queued = "queued"
    processing = "processing"
    ready = "ready"
    accepted = "accepted"
    rejected = "rejected"
    failed = "failed"


class VoterRole(DVEnum):
    couple = "couple"
    parent = "parent"
    family = "family"
    organizer = "organizer"
    other = "other"


class CommentStatus(DVEnum):
    open = "open"
    resolved = "resolved"
    converted = "converted"


class QuoteStatus(DVEnum):
    draft = "draft"
    sent = "sent"
    accepted = "accepted"
    rejected = "rejected"
    expired = "expired"


class ChecklistStatus(DVEnum):
    todo = "todo"
    done = "done"
    issue = "issue"


class FlowerType(DVEnum):
    rose = "rose"
    peony = "peony"
    hydrangea = "hydrangea"
    orchid = "orchid"
    jasmine = "jasmine"
    baby_breath = "baby_breath"
    carnation = "carnation"
    lily = "lily"
    tulip = "tulip"
    chrysanthemum = "chrysanthemum"
    frangipani = "frangipani"
    sunflower = "sunflower"
    eucalyptus = "eucalyptus"
    pampas = "pampas"
    gerbera = "gerbera"
    calla_lily = "calla_lily"
    lisianthus = "lisianthus"
    ranunculus = "ranunculus"
    dried = "dried"
    mixed_greenery = "mixed_greenery"


class ElementType(DVEnum):
    flowers = "flowers"
    ceiling_drapery = "ceiling_drapery"
    lighting = "lighting"
    backdrop = "backdrop"
    aisle_runner = "aisle_runner"
    table_linen = "table_linen"
    centerpiece = "centerpiece"
    chair = "chair"
    entrance_gate = "entrance_gate"
    signage = "signage"
    pillar_wrap = "pillar_wrap"
    carpet = "carpet"
    photo_booth = "photo_booth"
    wall_drape = "wall_drape"


class Locale(DVEnum):
    id = "id"
    en = "en"


#: Every enum of §2.4 by class name (order = documentation order).
ALL_ENUMS: dict[str, type[DVEnum]] = {
    cls.__name__: cls
    for cls in (
        Role,
        OrgKind,
        VenueType,
        VenueSharePermission,
        FrameSource,
        MarkerKind,
        MarkerMount,
        ShotType,
        ZoneLabel,
        ItemCategory,
        PricingMode,
        Unit,
        QuantityRule,
        EventType,
        EventStatus,
        SceneStatus,
        VersionSource,
        JobStatus,
        GenerationMode,
        AssetKind,
        Model3DStatus,
        VoterRole,
        CommentStatus,
        QuoteStatus,
        ChecklistStatus,
        FlowerType,
        ElementType,
        Locale,
    )
}


def _l(en: str, id_: str) -> dict[str, str]:
    return {"en": en, "id": id_}


#: ``ENUM_LABELS[enum_name][value] -> {"en": ..., "id": ...}``
ENUM_LABELS: dict[str, dict[str, dict[str, str]]] = {
    "Role": {
        "owner": _l("Owner", "Pemilik"),
        "designer": _l("Designer", "Desainer"),
        "sales": _l("Sales", "Sales"),
        "crew": _l("Crew", "Kru"),
    },
    "OrgKind": {
        "decorator": _l("Decorator", "Dekorator"),
        "venue_owner": _l("Venue owner", "Pemilik venue"),
        "organizer": _l("Event / wedding organizer", "Event organizer / WO"),
        "interior_designer": _l("Interior designer", "Desainer interior"),
        "retail": _l("Retail / café", "Ritel / kafe"),
        "booth_builder": _l("Booth builder", "Kontraktor booth"),
    },
    "VenueType": {
        "ballroom": _l("Ballroom", "Ballroom"),
        "garden": _l("Garden", "Taman"),
        "hall": _l("Hall", "Gedung / aula"),
        "restaurant": _l("Restaurant", "Restoran"),
        "home": _l("Home", "Rumah"),
        "store": _l("Store", "Toko"),
        "exhibition_hall": _l("Exhibition hall", "Hall pameran"),
        "outdoor": _l("Outdoor", "Luar ruangan"),
        "other": _l("Other", "Lainnya"),
    },
    "VenueSharePermission": {
        "view": _l("View only", "Hanya lihat"),
        "use": _l("Use in events", "Gunakan untuk acara"),
        "edit": _l("Edit", "Ubah"),
    },
    "FrameSource": {
        "none": _l("Not set", "Belum diatur"),
        "marker": _l("Printed marker", "Penanda cetak"),
        "twin": _l("3D twin", "Twin 3D"),
        "manual": _l("Manual", "Manual"),
    },
    "MarkerKind": {
        "aruco": _l("ArUco marker", "Penanda ArUco"),
        "qr": _l("QR code", "Kode QR"),
        "image": _l("Image target", "Target gambar"),
    },
    "MarkerMount": {
        "wall": _l("Wall", "Dinding"),
        "floor": _l("Floor", "Lantai"),
        "stand": _l("Stand", "Tiang penyangga"),
    },
    "ShotType": {
        "entrance": _l("Entrance", "Pintu masuk"),
        "aisle": _l("Aisle", "Aisle (jalur pengantin)"),
        "pelaminan": _l("Pelaminan", "Pelaminan"),
        "stage": _l("Stage", "Panggung"),
        "ceiling": _l("Ceiling", "Plafon"),
        "guest_tables": _l("Guest tables", "Meja tamu"),
        "photo_booth": _l("Photo booth", "Photo booth"),
        "backdrop": _l("Backdrop", "Backdrop"),
        "seating": _l("Seating", "Area duduk"),
        "registration": _l("Registration desk", "Meja penerima tamu"),
        "booth_area": _l("Booth area", "Area booth"),
        "window_display": _l("Window display", "Etalase"),
        "room": _l("Room", "Ruangan"),
        "general": _l("General view", "Tampak umum"),
    },
    "ZoneLabel": {
        "wall": _l("Wall", "Dinding"),
        "ceiling": _l("Ceiling", "Plafon"),
        "floor": _l("Floor", "Lantai"),
        "carpet": _l("Carpet", "Karpet"),
        "stage": _l("Stage", "Panggung"),
        "pelaminan": _l("Pelaminan", "Pelaminan"),
        "backdrop": _l("Backdrop", "Backdrop"),
        "aisle": _l("Aisle", "Aisle"),
        "entrance": _l("Entrance", "Pintu masuk"),
        "table": _l("Table", "Meja"),
        "chair": _l("Chair", "Kursi"),
        "pillar": _l("Pillar", "Pilar"),
        "window": _l("Window", "Jendela"),
        "door": _l("Door", "Pintu"),
        "other": _l("Other", "Lainnya"),
    },
    "ItemCategory": {
        "arch": _l("Arch", "Gapura lengkung"),
        "backdrop": _l("Backdrop", "Backdrop"),
        "flower_stand": _l("Flower stand", "Standing bunga"),
        "centerpiece": _l("Centerpiece", "Hiasan meja"),
        "ceiling_drape": _l("Ceiling drape", "Draperi plafon"),
        "chandelier": _l("Chandelier", "Lampu gantung"),
        "lighting": _l("Lighting", "Pencahayaan"),
        "aisle_runner": _l("Aisle runner", "Karpet aisle"),
        "table_linen": _l("Table linen", "Taplak meja"),
        "chair": _l("Chair", "Kursi"),
        "chair_cover": _l("Chair cover", "Sarung kursi"),
        "gate": _l("Entrance gate", "Gerbang masuk"),
        "signage": _l("Signage", "Papan nama"),
        "carpet": _l("Carpet", "Karpet"),
        "stage": _l("Stage", "Panggung"),
        "pelaminan": _l("Pelaminan", "Pelaminan"),
        "florals": _l("Florals", "Rangkaian bunga"),
        "props": _l("Props", "Properti dekorasi"),
        "furniture": _l("Furniture", "Furnitur"),
        "table": _l("Table", "Meja"),
        "other": _l("Other", "Lainnya"),
    },
    "PricingMode": {
        "rental": _l("Rental", "Sewa"),
        "sale": _l("Sale", "Jual"),
    },
    "Unit": {
        "pcs": _l("pcs", "pcs"),
        "set": _l("set", "set"),
        "m": _l("m", "m"),
        "m2": _l("m²", "m²"),
        "stem": _l("stem", "tangkai"),
    },
    "QuantityRule": {
        "per_placement": _l("Per placement", "Per penempatan"),
        "per_event": _l("Per event", "Per acara"),
        "per_table": _l("Per table", "Per meja"),
        "per_chair": _l("Per chair", "Per kursi"),
        "per_guest": _l("Per guest", "Per tamu"),
        "per_meter_aisle": _l("Per meter of aisle", "Per meter aisle"),
        "per_m2_ceiling": _l("Per m² of ceiling", "Per m² plafon"),
        "per_arrangement_stems": _l("Stems per arrangement", "Tangkai per rangkaian"),
    },
    "EventType": {
        "wedding": _l("Wedding", "Pernikahan"),
        "engagement": _l("Engagement", "Lamaran / tunangan"),
        "sangjit": _l("Sangjit", "Sangjit"),
        "corporate": _l("Corporate event", "Acara korporat"),
        "product_launch": _l("Product launch", "Peluncuran produk"),
        "birthday": _l("Birthday", "Ulang tahun"),
        "exhibition": _l("Exhibition", "Pameran"),
        "retail": _l("Retail display", "Dekorasi ritel"),
        "interior": _l("Interior styling", "Penataan interior"),
        "other": _l("Other", "Lainnya"),
    },
    "EventStatus": {
        "lead": _l("Lead", "Prospek"),
        "concept": _l("Concept", "Konsep"),
        "proposal_sent": _l("Proposal sent", "Proposal terkirim"),
        "approved": _l("Approved", "Disetujui"),
        "booked": _l("Booked", "Terkonfirmasi"),
        "completed": _l("Completed", "Selesai"),
        "cancelled": _l("Cancelled", "Dibatalkan"),
        "lost": _l("Lost", "Tidak jadi"),
    },
    "SceneStatus": {
        "draft": _l("Draft", "Draf"),
        "internal_review": _l("Internal review", "Tinjauan internal"),
        "client_visible": _l("Visible to client", "Terlihat oleh klien"),
        "client_selected": _l("Selected by client", "Dipilih klien"),
        "approved": _l("Approved", "Disetujui"),
        "archived": _l("Archived", "Diarsipkan"),
    },
    "VersionSource": {
        "manual": _l("Manual save", "Simpan manual"),
        "auto": _l("Auto-save", "Simpan otomatis"),
        "change_request": _l("Change request", "Permintaan perubahan"),
        "restore": _l("Restore", "Pemulihan"),
        "template": _l("Template", "Template"),
        "ai": _l("AI assistant", "Asisten AI"),
        "ar_session": _l("AR session", "Sesi AR"),
    },
    "JobStatus": {
        "queued": _l("Queued", "Dalam antrean"),
        "running": _l("Running", "Sedang diproses"),
        "succeeded": _l("Succeeded", "Berhasil"),
        "failed": _l("Failed", "Gagal"),
        "cancelled": _l("Cancelled", "Dibatalkan"),
    },
    "GenerationMode": {
        "catalog": _l("Catalog", "Katalog"),
        "inspiration": _l("Inspiration", "Inspirasi"),
        "recolor": _l("Recolor", "Ganti warna"),
        "region_edit": _l("Region edit", "Edit area"),
    },
    "AssetKind": {
        "item": _l("Item", "Item"),
        "concept": _l("Concept", "Konsep"),
    },
    "Model3DStatus": {
        "none": _l("No 3D model", "Belum ada model 3D"),
        "queued": _l("Queued", "Dalam antrean"),
        "processing": _l("Processing", "Diproses"),
        "ready": _l("Ready for review", "Siap ditinjau"),
        "accepted": _l("Accepted", "Diterima"),
        "rejected": _l("Rejected", "Ditolak"),
        "failed": _l("Failed", "Gagal"),
    },
    "VoterRole": {
        "couple": _l("Couple", "Pasangan"),
        "parent": _l("Parent", "Orang tua"),
        "family": _l("Family", "Keluarga"),
        "organizer": _l("Organizer", "Organizer / WO"),
        "other": _l("Other", "Lainnya"),
    },
    "CommentStatus": {
        "open": _l("Open", "Terbuka"),
        "resolved": _l("Resolved", "Selesai"),
        "converted": _l("Converted to a version", "Dijadikan versi baru"),
    },
    "QuoteStatus": {
        "draft": _l("Draft", "Draf"),
        "sent": _l("Sent", "Terkirim"),
        "accepted": _l("Accepted", "Diterima"),
        "rejected": _l("Rejected", "Ditolak"),
        "expired": _l("Expired", "Kedaluwarsa"),
    },
    "ChecklistStatus": {
        "todo": _l("To do", "Belum"),
        "done": _l("Done", "Selesai"),
        "issue": _l("Issue", "Ada kendala"),
    },
    "FlowerType": {
        "rose": _l("Rose", "Mawar"),
        "peony": _l("Peony", "Peony"),
        "hydrangea": _l("Hydrangea", "Hortensia"),
        "orchid": _l("Orchid", "Anggrek"),
        "jasmine": _l("Jasmine", "Melati"),
        "baby_breath": _l("Baby's breath", "Baby's breath"),
        "carnation": _l("Carnation", "Anyelir"),
        "lily": _l("Lily", "Lili"),
        "tulip": _l("Tulip", "Tulip"),
        "chrysanthemum": _l("Chrysanthemum", "Krisan"),
        "frangipani": _l("Frangipani", "Kamboja"),
        "sunflower": _l("Sunflower", "Bunga matahari"),
        "eucalyptus": _l("Eucalyptus", "Eukaliptus"),
        "pampas": _l("Pampas grass", "Rumput pampas"),
        "gerbera": _l("Gerbera", "Gerbera"),
        "calla_lily": _l("Calla lily", "Calla lily"),
        "lisianthus": _l("Lisianthus", "Lisianthus"),
        "ranunculus": _l("Ranunculus", "Ranunculus"),
        "dried": _l("Dried flowers", "Bunga kering"),
        "mixed_greenery": _l("Mixed greenery", "Dedaunan campuran"),
    },
    "ElementType": {
        "flowers": _l("Flowers", "Bunga"),
        "ceiling_drapery": _l("Ceiling drapery", "Draperi plafon"),
        "lighting": _l("Lighting", "Pencahayaan"),
        "backdrop": _l("Backdrop", "Backdrop"),
        "aisle_runner": _l("Aisle runner", "Karpet aisle"),
        "table_linen": _l("Table linens", "Taplak meja"),
        "centerpiece": _l("Centerpieces", "Hiasan meja"),
        "chair": _l("Chairs", "Kursi"),
        "entrance_gate": _l("Entrance gate", "Gerbang masuk"),
        "signage": _l("Signage", "Papan nama"),
        "pillar_wrap": _l("Pillar wrap", "Balutan pilar"),
        "carpet": _l("Carpet", "Karpet"),
        "photo_booth": _l("Photo booth", "Photo booth"),
        "wall_drape": _l("Wall drape", "Draperi dinding"),
    },
    "Locale": {
        "id": _l("Indonesian", "Bahasa Indonesia"),
        "en": _l("English", "Bahasa Inggris"),
    },
}


def enum_label(enum: str | type[DVEnum], value: str, locale: str = "id") -> str:
    """Localized label of *value* in *enum* (falls back to English, then to the raw value)."""
    name = enum if isinstance(enum, str) else enum.__name__
    entry = ENUM_LABELS.get(name, {}).get(str(value))
    if not entry:
        return str(value)
    return entry.get(locale) or entry.get("en") or str(value)


__all__ = [
    "ALL_ENUMS",
    "ENUM_LABELS",
    "PROTECTED_ZONE_LABELS",
    "TERMINAL_JOB_STATUSES",
    "AssetKind",
    "ChecklistStatus",
    "CommentStatus",
    "DVEnum",
    "ElementType",
    "EventStatus",
    "EventType",
    "FlowerType",
    "FrameSource",
    "GenerationMode",
    "ItemCategory",
    "JobStatus",
    "Locale",
    "MarkerKind",
    "MarkerMount",
    "Model3DStatus",
    "OrgKind",
    "PricingMode",
    "QuantityRule",
    "QuoteStatus",
    "Role",
    "SceneStatus",
    "ShotType",
    "Unit",
    "VenueSharePermission",
    "VenueType",
    "VersionSource",
    "VoterRole",
    "ZoneLabel",
    "enum_label",
]
