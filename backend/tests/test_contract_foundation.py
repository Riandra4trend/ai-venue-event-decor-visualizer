"""Foundation contract audit (docs/ARCHITECTURE.md §2.1–§2.15, §3 Foundation, §4.14).

Every table/column of §2.3, every enum value of §2.4, the Settings fields/defaults of §2.1, the §2.6
permission matrix and the documented public APIs (parameter names via ``inspect.signature``) are asserted
here, so a change to any of them fails loudly until ARCHITECTURE.md (and the frontend mirror) agree.
"""

from __future__ import annotations

import inspect
import json
import re
import typing
from dataclasses import fields as dc_fields
from dataclasses import is_dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from sqlalchemy import JSON, BigInteger, Date, DateTime, Float, Integer, String
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from app.core.config import BACKEND_DIR, REPO_DIR, Settings

API = "/api/v1"


# =============================================================================================
# §2.3 data model
# =============================================================================================
#: model class → (table name, columns besides id/created_at/updated_at). Twin's JSON column is named
#: ``metadata`` in the database (mapped to the attribute ``meta``).
TABLES: dict[str, tuple[str, list[str]]] = {
    # core.py
    "Organization": ("organizations", ["name", "slug", "kind", "default_locale", "timezone", "currency",
                                       "tax_rate_bp", "is_pkp", "brand_colors", "settings", "address", "phone",
                                       "email", "logo_key"]),
    "User": ("users", ["email", "password_hash", "full_name", "locale", "is_active", "is_superadmin",
                       "must_change_password", "last_login_at"]),
    "Membership": ("memberships", ["org_id", "user_id", "role"]),
    "RefreshToken": ("refresh_tokens", ["user_id", "token_hash", "expires_at", "revoked_at", "user_agent",
                                        "replaced_by_id"]),
    "AuditLog": ("audit_logs", ["org_id", "user_id", "actor", "action", "entity_type", "entity_id", "data",
                                "ip"]),
    "Job": ("jobs", ["org_id", "type", "status", "priority", "payload", "result", "error", "progress",
                     "progress_message", "attempts", "max_attempts", "run_after", "locked_by", "locked_at",
                     "heartbeat_at", "entity_type", "entity_id", "dedupe_key", "created_by", "started_at",
                     "finished_at"]),
    "OrgCounter": ("org_counters", ["org_id", "name", "year", "value"]),
    # venue.py
    "Venue": ("venues", ["owner_org_id", "name", "address", "city", "venue_type", "capacity", "dimensions",
                         "notes", "photo_rights", "frame_source", "frame_meta", "is_official", "visibility",
                         "created_by", "deleted_at"]),
    "VenueShare": ("venue_shares", ["venue_id", "org_id", "permission", "granted_by", "revoked_at"]),
    "VenuePhoto": ("venue_photos", ["venue_id", "org_id", "uploaded_by", "shot_type", "area_label", "image_key",
                                    "thumb_key", "width", "height", "exif", "privacy", "camera", "depth_key",
                                    "analysis_status", "analysis_error", "sort_order", "deleted_at"]),
    "Zone": ("zones", ["photo_id", "label", "display_name", "mask_key", "bbox", "area_px", "coverage", "size",
                       "source", "confidence", "dominant_hex", "suggestions", "is_protected", "version"]),
    "Twin": ("twins", ["venue_id", "glb_key", "metadata", "source", "status", "created_by"]),
    "VenueMarker": ("venue_markers", ["venue_id", "code", "kind", "dictionary", "size_m", "position",
                                      "rotation", "mount", "label", "is_primary", "image_key", "pdf_key"]),
    "AlignmentPoint": ("alignment_points", ["venue_id", "label", "position", "description"]),
    # theme.py
    "Theme": ("themes", ["org_id", "key", "name", "description", "palette", "elements", "mood", "materials",
                         "flowers", "style_tags", "adat", "cover_image_key", "reference_image_keys",
                         "review_status", "is_preset", "sort_order"]),
    "DesignBrief": ("design_briefs", ["org_id", "event_id", "scene_id", "theme_id", "source_text", "locale",
                                      "structured", "source", "model", "created_by"]),
    "ReferenceImage": ("reference_images", ["org_id", "image_key", "thumb_key", "palette", "cues", "source",
                                            "created_by"]),
    # catalog.py
    "CatalogItem": ("catalog_items", ["org_id", "sku", "name", "category", "description", "dimensions",
                                      "colors", "materials", "flower_types", "style_tags", "suitable_zones",
                                      "pricing_mode", "unit", "unit_price", "stock_qty", "quantity_rule",
                                      "quantity_params", "status", "is_concept", "asset_id", "cover_image_key",
                                      "created_by", "deleted_at"]),
    "CatalogVariant": ("catalog_variants", ["item_id", "name", "color_hex", "attributes", "unit_price",
                                            "stock_qty", "image_key", "sku_suffix"]),
    "DesignAsset": ("design_assets", ["org_id", "item_id", "kind", "photos", "cutout_key", "cutout_status",
                                      "cutout_bbox", "real_size", "attributes", "glb_key", "usdz_key",
                                      "model3d_status", "model3d_source", "model3d_meta", "rights", "created_by",
                                      "deleted_at"]),
    "Package": ("packages", ["org_id", "name", "description", "guest_count", "price", "discount_pct", "active"]),
    "PackageItem": ("package_items", ["package_id", "item_id", "variant_id", "quantity", "quantity_rule"]),
    # event.py
    "Client": ("clients", ["org_id", "name", "partner_name", "phone", "email", "notes", "locale",
                           "consent_pdp_at", "erased_at", "deleted_at"]),
    "Event": ("events", ["org_id", "client_id", "venue_id", "name", "event_type", "event_date", "start_time",
                         "guest_count", "seats_per_table", "table_count_override", "layout", "status",
                         "approved_scene_id", "locale", "notes", "created_by", "deleted_at"]),
    "Scene": ("scenes", ["event_id", "label", "name", "theme_id", "brief_id", "status", "revision", "data",
                         "current_version_number", "created_by", "deleted_at"]),
    "SceneVersion": ("scene_versions", ["scene_id", "number", "snapshot", "message", "source", "comment_id",
                                        "created_by_user_id", "created_by_voter_id"]),
    "PlacedItem": ("placed_items", ["scene_id", "catalog_item_id", "variant_id", "space", "photo_id", "zone_id",
                                    "position", "rotation", "scale", "anchor", "quantity", "locked", "notes",
                                    "sort_order", "updated_by"]),
    "Template": ("templates", ["org_id", "name", "description", "source_scene_id", "source_venue_id", "data",
                               "thumbnail_key", "tags", "created_by"]),
    "SceneCapture": ("scene_captures", ["scene_id", "org_id", "kind", "image_key", "created_by"]),
    # preview.py
    "Generation": ("generations", ["org_id", "photo_id", "scene_id", "brief_id", "mode", "request", "provider",
                                   "model", "status", "job_id", "error", "timing", "created_by"]),
    "GeneratedImage": ("generated_images", ["generation_id", "org_id", "photo_id", "scene_id", "variation_index",
                                            "seed", "kind", "image_key", "clean_key", "thumb_key", "width",
                                            "height", "structure", "fidelity", "provenance", "label_applied",
                                            "deleted_at"]),
    "PreviewRating": ("preview_ratings", ["image_id", "user_id", "venue_fidelity", "buildable", "comment"]),
    "DetailCrop": ("detail_crops", ["image_id", "rect", "scale", "image_key"]),
    # share.py
    "ShareLink": ("share_links", ["event_id", "org_id", "token", "label", "expires_at", "revoked_at", "pin_hash",
                                  "permissions", "scene_ids", "default_locale", "created_by", "last_accessed_at",
                                  "access_count", "failed_pin_attempts", "pin_locked_until"]),
    "Voter": ("voters", ["share_link_id", "event_id", "name", "role", "token_hash", "last_seen_at"]),
    "Vote": ("votes", ["event_id", "voter_id", "scene_id", "preferred", "rating"]),
    "Comment": ("comments", ["event_id", "scene_id", "image_id", "photo_id", "version_number", "x", "y", "body",
                             "author_type", "voter_id", "user_id", "parent_id", "is_change_request", "status",
                             "resolved_by_user_id", "created_version_id"]),
    "Favorite": ("favorites", ["voter_id", "event_id", "image_id", "scene_id", "note"]),
    # quote.py
    "BillOfMaterials": ("bills_of_materials", ["event_id", "org_id", "scene_id", "scene_version_number", "status",
                                               "inputs", "warnings", "created_by"]),
    "BomLine": ("bom_lines", ["bom_id", "catalog_item_id", "variant_id", "description", "area_label", "unit",
                              "quantity", "computed_quantity", "quantity_rule", "basis", "unit_price",
                              "pricing_mode", "line_total", "override_reason", "is_manual", "stock_qty_snapshot",
                              "stock_warning", "sort_order"]),
    "Quote": ("quotes", ["event_id", "org_id", "bom_id", "number", "status", "currency", "package_id", "subtotal",
                         "package_discount", "discounts", "discount_total", "fees", "fees_total", "taxable_base",
                         "tax_rate_bp", "tax_amount", "total", "deposit_pct", "deposit_amount", "valid_until",
                         "notes", "proposal", "share_with_client", "created_by"]),
    "SetupGuide": ("setup_guides", ["event_id", "scene_id", "bom_id", "data", "created_by"]),
    "ChecklistItem": ("checklist_items", ["guide_id", "area_label", "title", "description", "placed_item_id",
                                          "bom_line_id", "catalog_item_id", "quantity_planned", "quantity_actual",
                                          "status", "photo_key", "checked_by_user_id", "checked_at", "notes",
                                          "sort_order"]),
}
NO_UPDATED_AT = {"AuditLog", "SceneVersion"}
SOFT_DELETE = {"Venue", "VenuePhoto", "CatalogItem", "DesignAsset", "Client", "Event", "Scene", "GeneratedImage"}

JSON_COLUMNS: dict[str, list[str]] = {
    "organizations": ["brand_colors", "settings"],
    "audit_logs": ["data"],
    "jobs": ["payload", "result", "error"],
    "venues": ["dimensions", "notes", "photo_rights", "frame_meta"],
    "venue_photos": ["exif", "privacy", "camera"],
    "zones": ["bbox", "size", "suggestions"],
    "twins": ["metadata"],
    "venue_markers": ["position", "rotation"],
    "alignment_points": ["position"],
    "themes": ["name", "description", "palette", "elements", "materials", "flowers", "style_tags",
               "reference_image_keys"],
    "design_briefs": ["structured"],
    "reference_images": ["palette", "cues"],
    "catalog_items": ["dimensions", "colors", "materials", "flower_types", "style_tags", "suitable_zones",
                      "quantity_params"],
    "catalog_variants": ["attributes"],
    "design_assets": ["photos", "cutout_bbox", "real_size", "attributes", "model3d_meta", "rights"],
    "events": ["layout"],
    "scenes": ["data"],
    "scene_versions": ["snapshot"],
    "placed_items": ["position", "rotation", "scale"],
    "templates": ["data", "tags"],
    "generations": ["request", "error", "timing"],
    "generated_images": ["structure", "fidelity", "provenance"],
    "detail_crops": ["rect"],
    "share_links": ["permissions", "scene_ids"],
    "bills_of_materials": ["inputs", "warnings"],
    "bom_lines": ["basis"],
    "quotes": ["discounts", "fees", "proposal"],
    "setup_guides": ["data"],
}
MONEY_COLUMNS = {
    "catalog_items": ["unit_price"],
    "catalog_variants": ["unit_price"],
    "packages": ["price"],
    "bom_lines": ["unit_price", "line_total"],
    "quotes": ["subtotal", "package_discount", "discount_total", "fees_total", "taxable_base", "tax_amount",
               "total", "deposit_amount"],
}
FLOAT_COLUMNS = {
    "jobs": ["progress"],
    "zones": ["coverage", "confidence"],
    "venue_markers": ["size_m"],
    "packages": ["discount_pct"],
    "package_items": ["quantity"],
    "comments": ["x", "y"],
    "bom_lines": ["quantity", "computed_quantity"],
    "quotes": ["deposit_pct"],
    "checklist_items": ["quantity_planned", "quantity_actual"],
}
DATE_COLUMNS = {"events": ["event_date"], "quotes": ["valid_until"]}
#: (table, column) → referenced table
FOREIGN_KEYS: dict[tuple[str, str], str] = {
    ("memberships", "org_id"): "organizations",
    ("memberships", "user_id"): "users",
    ("refresh_tokens", "user_id"): "users",
    ("org_counters", "org_id"): "organizations",
    ("venues", "owner_org_id"): "organizations",
    ("venue_shares", "venue_id"): "venues",
    ("venue_shares", "org_id"): "organizations",
    ("venue_photos", "venue_id"): "venues",
    ("venue_photos", "org_id"): "organizations",
    ("venue_photos", "uploaded_by"): "users",
    ("zones", "photo_id"): "venue_photos",
    ("twins", "venue_id"): "venues",
    ("venue_markers", "venue_id"): "venues",
    ("alignment_points", "venue_id"): "venues",
    ("design_briefs", "org_id"): "organizations",
    ("reference_images", "org_id"): "organizations",
    ("catalog_items", "org_id"): "organizations",
    ("catalog_items", "asset_id"): "design_assets",
    ("catalog_variants", "item_id"): "catalog_items",
    ("design_assets", "org_id"): "organizations",
    ("design_assets", "item_id"): "catalog_items",
    ("packages", "org_id"): "organizations",
    ("package_items", "package_id"): "packages",
    ("package_items", "item_id"): "catalog_items",
    ("clients", "org_id"): "organizations",
    ("events", "org_id"): "organizations",
    ("events", "client_id"): "clients",
    ("events", "venue_id"): "venues",
    ("scenes", "event_id"): "events",
    ("scene_versions", "scene_id"): "scenes",
    ("placed_items", "scene_id"): "scenes",
    ("placed_items", "catalog_item_id"): "catalog_items",
    ("templates", "org_id"): "organizations",
    ("scene_captures", "scene_id"): "scenes",
    ("scene_captures", "org_id"): "organizations",
    ("generations", "org_id"): "organizations",
    ("generations", "photo_id"): "venue_photos",
    ("generated_images", "generation_id"): "generations",
    ("generated_images", "photo_id"): "venue_photos",
    ("preview_ratings", "image_id"): "generated_images",
    ("preview_ratings", "user_id"): "users",
    ("detail_crops", "image_id"): "generated_images",
    ("share_links", "event_id"): "events",
    ("share_links", "org_id"): "organizations",
    ("voters", "share_link_id"): "share_links",
    ("votes", "voter_id"): "voters",
    ("votes", "scene_id"): "scenes",
    ("comments", "event_id"): "events",
    ("favorites", "voter_id"): "voters",
    ("favorites", "image_id"): "generated_images",
    ("bills_of_materials", "event_id"): "events",
    ("bills_of_materials", "scene_id"): "scenes",
    ("bom_lines", "bom_id"): "bills_of_materials",
    ("quotes", "event_id"): "events",
    ("quotes", "bom_id"): "bills_of_materials",
    ("setup_guides", "event_id"): "events",
    ("setup_guides", "scene_id"): "scenes",
    ("checklist_items", "guide_id"): "setup_guides",
}
#: Children that disappear with their parent ("FK ondelete CASCADE for children").
CASCADE_FKS = [
    ("memberships", "org_id"), ("memberships", "user_id"), ("refresh_tokens", "user_id"),
    ("org_counters", "org_id"), ("venue_shares", "venue_id"), ("venue_photos", "venue_id"), ("zones", "photo_id"),
    ("twins", "venue_id"), ("venue_markers", "venue_id"), ("alignment_points", "venue_id"),
    ("catalog_variants", "item_id"), ("package_items", "package_id"), ("scenes", "event_id"),
    ("scene_versions", "scene_id"), ("placed_items", "scene_id"), ("scene_captures", "scene_id"),
    ("generated_images", "generation_id"), ("preview_ratings", "image_id"), ("detail_crops", "image_id"),
    ("voters", "share_link_id"), ("votes", "voter_id"), ("favorites", "voter_id"), ("bom_lines", "bom_id"),
    ("checklist_items", "guide_id"),
]
#: Plain columns the contract says must NOT be foreign keys.
NOT_FOREIGN_KEYS = [("events", "approved_scene_id")]
UNIQUE: list[tuple[str, tuple[str, ...]]] = [
    ("organizations", ("slug",)),
    ("users", ("email",)),
    ("memberships", ("org_id", "user_id")),
    ("refresh_tokens", ("token_hash",)),
    ("org_counters", ("org_id", "name", "year")),
    ("venue_markers", ("venue_id", "code")),
    ("themes", ("org_id", "key")),
    ("scene_versions", ("scene_id", "number")),
    ("preview_ratings", ("image_id", "user_id")),
    ("share_links", ("token",)),
    ("voters", ("token_hash",)),
    ("votes", ("voter_id", "scene_id")),
    ("favorites", ("voter_id", "image_id")),
    ("quotes", ("org_id", "number")),
]
INDEXES = [("jobs", ("status", "priority", "created_at")), ("jobs", ("entity_type", "entity_id"))]


def _models() -> Any:
    import app.db.models as models

    return models


def _metadata() -> Any:
    from app.db.base import Base

    _models()
    return Base.metadata


def _table(name: str) -> Any:
    return _metadata().tables[name]


@pytest.mark.parametrize("model_name", sorted(TABLES))
def test_every_table_and_column_of_section_2_3(model_name: str) -> None:
    models = _models()
    model = getattr(models, model_name)  # importable from app.db.models
    table_name, columns = TABLES[model_name]
    assert model.__tablename__ == table_name
    table = _table(table_name)
    expected = {"id", "created_at", *columns}
    if model_name not in NO_UPDATED_AT:
        expected.add("updated_at")
    actual = set(table.columns.keys())
    missing = expected - actual
    assert not missing, f"{table_name} lacks {sorted(missing)}"
    if model_name in NO_UPDATED_AT:
        assert "updated_at" not in actual, f"{table_name} must not have updated_at"
    # Extension columns are allowed (documented in ARCHITECTURE §2.3 notes); report them for visibility.
    allowed_extra = {("refresh_tokens", "family_id")}
    extra = {c for c in actual - expected if (table_name, c) not in allowed_extra}
    assert not extra, f"undocumented columns in {table_name}: {sorted(extra)}"


def test_every_section_2_3_table_exists_and_nothing_undocumented() -> None:
    tables = set(_metadata().tables)
    documented = {t for t, _ in TABLES.values()}
    assert documented <= tables
    # Feature packages may add tables in app/db/models/<feature>_extra.py; the foundation adds none.
    from app.db.models import EXTENSION_MODULES

    if not EXTENSION_MODULES:
        assert tables == documented, sorted(tables - documented)


@pytest.mark.parametrize("model_name", sorted(TABLES))
def test_primary_keys_and_timestamps(model_name: str) -> None:
    table = _table(TABLES[model_name][0])
    pk = list(table.primary_key.columns)
    assert [c.name for c in pk] == ["id"]
    assert isinstance(pk[0].type, String) and pk[0].type.length == 32
    from app.core.ids import is_id
    from app.db.base import UTCDateTime

    default = pk[0].default
    assert default is not None and callable(default.arg)
    assert is_id(_call_default(default.arg))
    for column in table.columns:
        if isinstance(column.type, (UTCDateTime, DateTime)):
            impl = column.type.impl if isinstance(column.type, UTCDateTime) else column.type
            assert impl.timezone is True, f"{table.name}.{column.name} must be DateTime(timezone=True)"
    assert table.columns["created_at"].nullable is False
    if model_name in SOFT_DELETE:
        assert table.columns["deleted_at"].nullable is True


def _call_default(fn: Any) -> Any:
    """SQLAlchemy wraps zero-argument column defaults into ``fn(ctx)``."""
    try:
        return fn(None)
    except TypeError:
        return fn()


def test_column_types_json_money_float_date() -> None:
    for table_name, cols in JSON_COLUMNS.items():
        for col in cols:
            assert isinstance(_table(table_name).columns[col].type, JSON), f"{table_name}.{col} must be JSON"
    for table_name, cols in MONEY_COLUMNS.items():
        for col in cols:
            col_type = _table(table_name).columns[col].type
            assert isinstance(col_type, BigInteger), f"{table_name}.{col} must be BigInteger"
    for table_name, cols in FLOAT_COLUMNS.items():
        for col in cols:
            assert isinstance(_table(table_name).columns[col].type, Float), f"{table_name}.{col} must be Float"
    for table_name, cols in DATE_COLUMNS.items():
        for col in cols:
            col_type = _table(table_name).columns[col].type
            assert isinstance(col_type, Date) and not isinstance(col_type, DateTime), f"{table_name}.{col}"
    # integer counters / sizes
    for table_name, col in [("jobs", "priority"), ("jobs", "attempts"), ("jobs", "max_attempts"),
                            ("org_counters", "value"), ("scenes", "revision"), ("scenes", "current_version_number"),
                            ("scene_versions", "number"), ("placed_items", "quantity"), ("events", "guest_count"),
                            ("catalog_items", "stock_qty"), ("organizations", "tax_rate_bp"),
                            ("quotes", "tax_rate_bp")]:
        assert isinstance(_table(table_name).columns[col].type, Integer), f"{table_name}.{col}"


def test_foreign_keys_and_cascades() -> None:
    for (table_name, column), target in FOREIGN_KEYS.items():
        fks = list(_table(table_name).columns[column].foreign_keys)
        assert fks, f"{table_name}.{column} must be a foreign key"
        assert fks[0].column.table.name == target, f"{table_name}.{column} → {fks[0].column.table.name}"
    for table_name, column in CASCADE_FKS:
        fk = next(iter(_table(table_name).columns[column].foreign_keys))
        assert (fk.ondelete or "").upper() == "CASCADE", f"{table_name}.{column} must cascade"
    for table_name, column in NOT_FOREIGN_KEYS:
        assert not _table(table_name).columns[column].foreign_keys, f"{table_name}.{column} must be a plain column"
    # A shared venue must never cascade-delete another organization's events.
    venue_fk = next(iter(_table("events").columns["venue_id"].foreign_keys))
    assert (venue_fk.ondelete or "").upper() != "CASCADE"


def _unique_sets(table: Any) -> set[tuple[str, ...]]:
    from sqlalchemy import UniqueConstraint

    sets = {
        tuple(sorted(c.name for c in con.columns))
        for con in table.constraints
        if isinstance(con, UniqueConstraint)
    }
    sets |= {(c.name,) for c in table.columns if c.unique}
    for ix in table.indexes:
        where = (ix.dialect_options["sqlite"]["where"], ix.dialect_options["postgresql"]["where"])
        partial = any(w is not None for w in where)
        if ix.unique and not partial:
            sets.add(tuple(sorted(c.name for c in ix.columns)))
    return sets


def test_unique_constraints_and_indexes() -> None:
    for table_name, cols in UNIQUE:
        assert tuple(sorted(cols)) in _unique_sets(_table(table_name)), f"{table_name} unique {cols}"
    for table_name, cols in INDEXES:
        indexed = [tuple(c.name for c in ix.columns) for ix in _table(table_name).indexes]
        assert cols in indexed, f"{table_name} index {cols}"


def test_defaults_are_applied_on_insert(db: Any) -> None:
    """Python-side defaults of §2.3 (values written by an ORM insert)."""
    from conftest import orm_event, orm_item, orm_photo, orm_scene, orm_venue

    m = _models()
    org = m.Organization(name="Contract Org", slug="contract-org")
    user = m.User(email="Contract@Example.COM", password_hash="x")
    db.add_all([org, user])
    db.flush()
    assert (org.kind, org.default_locale, org.timezone, org.currency, org.tax_rate_bp, org.is_pkp) == (
        "decorator", "id", "Asia/Jakarta", "IDR", 1100, True)
    assert org.brand_colors == [] and org.settings == m.default_org_settings()
    assert set(org.settings) == {"gemini_mode", "allow_free_tier_photo_use", "seats_per_table_default",
                                 "chair_buffer_pct", "deposit_pct_default", "quote_valid_days", "proposal_terms",
                                 "preview_default_mode"}
    assert user.email == "contract@example.com"
    assert (user.locale, user.is_active, user.is_superadmin, user.must_change_password) == ("id", True, False, False)
    assert user.created_at.tzinfo is not None and user.created_at == user.updated_at

    job = m.Job(type="x.y", payload={})
    db.add(job)
    db.flush()
    assert (job.status, job.priority, job.progress, job.attempts) == ("queued", 100, 0.0, 0)

    venue = orm_venue(db, org.id)
    assert (venue.frame_source, venue.is_official, venue.visibility) == ("none", False, "private")
    photo = orm_photo(db, venue, org.id)
    assert (photo.analysis_status, photo.sort_order) == ("pending", 0)
    zone = m.Zone(photo_id=photo.id, label="wall", mask_key="orgs/x/zones/z.png")
    marker = m.VenueMarker(venue_id=venue.id, code=7)
    db.add_all([zone, marker])
    db.flush()
    assert zone.version == 1
    assert (marker.dictionary, marker.size_m, marker.kind) == ("DICT_4X4_50", 0.2, "aruco")

    event = orm_event(db, org.id, venue)
    assert (event.status, event.seats_per_table) == ("lead", 10)
    scene = orm_scene(db, event)
    assert (scene.status, scene.revision, scene.current_version_number) == ("draft", 0, 0)
    assert set(scene.data) == {"palette", "elements", "lighting_preset", "recolors", "area_previews",
                               "measurements", "notes"}
    item = orm_item(db, org.id)
    assert item.stock_qty is None and item.status == "active" and isinstance(item.unit_price, int)
    placed = m.PlacedItem(scene_id=scene.id, catalog_item_id=item.id)
    link = m.ShareLink(event_id=event.id, org_id=org.id, token="t" * 43)
    bom = m.BillOfMaterials(event_id=event.id, org_id=org.id, scene_id=scene.id)
    db.add_all([placed, link, bom])
    db.flush()
    assert placed.quantity == 1 and placed.locked is False
    assert link.permissions == {k: True for k in ("vote", "comment", "favorite", "view_proposal", "view_ar")}
    assert link.scene_ids is None and (link.access_count, link.failed_pin_attempts) == (0, 0)
    quote = m.Quote(event_id=event.id, org_id=org.id, bom_id=bom.id, number="Q-2027-0001", valid_until=date(2027, 1, 1))
    db.add(quote)
    db.flush()
    assert (quote.currency, quote.status, quote.proposal["status"]) == ("IDR", "draft", "none")


def test_postgres_ddl_compiles() -> None:
    """Every table, index and the partial unique indexes render for PostgreSQL (JSONB, timestamptz)."""
    dialect = postgresql.dialect()
    for table in _metadata().sorted_tables:
        ddl = str(CreateTable(table).compile(dialect=dialect))
        assert ddl.startswith("\nCREATE TABLE")
        for index in table.indexes:
            str(CreateIndex(index).compile(dialect=dialect))
    jobs_ddl = str(CreateTable(_table("jobs")).compile(dialect=dialect))
    assert "JSONB" in jobs_ddl and "TIMESTAMP WITH TIME ZONE" in jobs_ddl
    partial = next(ix for ix in _table("jobs").indexes if ix.name == "uq_jobs_active_dedupe_key")
    assert "WHERE dedupe_key IS NOT NULL" in str(CreateIndex(partial).compile(dialect=dialect))


def test_job_claim_sql_for_postgres_and_sqlite() -> None:
    """§2.8: atomic claim = FOR UPDATE SKIP LOCKED on PostgreSQL, conditional UPDATE on SQLite."""
    from sqlalchemy import select, update
    from sqlalchemy.dialects import sqlite

    from app.core.timeutil import utcnow
    from app.db.models import Job
    from app.jobs.queue import _claim_values, _ready_filter

    now = utcnow()
    pg_select = select(Job).where(*_ready_filter(now)).order_by(Job.priority, Job.created_at).limit(1)
    pg_sql = str(pg_select.with_for_update(skip_locked=True).compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE SKIP LOCKED" in pg_sql
    claim = update(Job).where(Job.id == "x", Job.status == "queued").values(**_claim_values("w", now))
    for dialect in (postgresql.dialect(), sqlite.dialect()):
        sql = " ".join(str(claim.compile(dialect=dialect)).split()).lower()
        assert "attempts=(jobs.attempts +" in sql, sql
        assert "coalesce(jobs.started_at" in sql and "where jobs.id =" in sql and "jobs.status =" in sql


# =============================================================================================
# §2.4 enums
# =============================================================================================
ENUMS: dict[str, list[str]] = {
    "Role": ["owner", "designer", "sales", "crew"],
    "OrgKind": ["decorator", "venue_owner", "organizer", "interior_designer", "retail", "booth_builder"],
    "VenueType": ["ballroom", "garden", "hall", "restaurant", "home", "store", "exhibition_hall", "outdoor", "other"],
    "VenueSharePermission": ["view", "use", "edit"],
    "FrameSource": ["none", "marker", "twin", "manual"],
    "MarkerKind": ["aruco", "qr", "image"],
    "MarkerMount": ["wall", "floor", "stand"],
    "ShotType": ["entrance", "aisle", "pelaminan", "stage", "ceiling", "guest_tables", "photo_booth", "backdrop",
                 "seating", "registration", "booth_area", "window_display", "room", "general"],
    "ZoneLabel": ["wall", "ceiling", "floor", "carpet", "stage", "pelaminan", "backdrop", "aisle", "entrance", "table",
                  "chair", "pillar", "window", "door", "other"],
    "ItemCategory": ["arch", "backdrop", "flower_stand", "centerpiece", "ceiling_drape", "chandelier", "lighting",
                     "aisle_runner", "table_linen", "chair", "chair_cover", "gate", "signage", "carpet", "stage",
                     "pelaminan", "florals", "props", "furniture", "table", "other"],
    "PricingMode": ["rental", "sale"],
    "Unit": ["pcs", "set", "m", "m2", "stem"],
    "QuantityRule": ["per_placement", "per_event", "per_table", "per_chair", "per_guest", "per_meter_aisle",
                     "per_m2_ceiling", "per_arrangement_stems"],
    "EventType": ["wedding", "engagement", "sangjit", "corporate", "product_launch", "birthday", "exhibition", "retail",
                  "interior", "other"],
    "EventStatus": ["lead", "concept", "proposal_sent", "approved", "booked", "completed", "cancelled", "lost"],
    "SceneStatus": ["draft", "internal_review", "client_visible", "client_selected", "approved", "archived"],
    "VersionSource": ["manual", "auto", "change_request", "restore", "template", "ai", "ar_session"],
    "JobStatus": ["queued", "running", "succeeded", "failed", "cancelled"],
    "GenerationMode": ["catalog", "inspiration", "recolor", "region_edit"],
    "AssetKind": ["item", "concept"],
    "Model3DStatus": ["none", "queued", "processing", "ready", "accepted", "rejected", "failed"],
    "VoterRole": ["couple", "parent", "family", "organizer", "other"],
    "CommentStatus": ["open", "resolved", "converted"],
    "QuoteStatus": ["draft", "sent", "accepted", "rejected", "expired"],
    "ChecklistStatus": ["todo", "done", "issue"],
    "FlowerType": ["rose", "peony", "hydrangea", "orchid", "jasmine", "baby_breath", "carnation", "lily", "tulip",
                   "chrysanthemum", "frangipani", "sunflower", "eucalyptus", "pampas", "gerbera", "calla_lily",
                   "lisianthus", "ranunculus", "dried", "mixed_greenery"],
    "ElementType": ["flowers", "ceiling_drapery", "lighting", "backdrop", "aisle_runner", "table_linen", "centerpiece",
                    "chair", "entrance_gate", "signage", "pillar_wrap", "carpet", "photo_booth", "wall_drape"],
    "Locale": ["id", "en"],
}


def test_every_enum_and_value_of_section_2_4() -> None:
    import app.core.enums as enums

    assert list(enums.ALL_ENUMS) == list(ENUMS)
    for name, values in ENUMS.items():
        cls = getattr(enums, name)
        assert issubclass(cls, str) and issubclass(cls, __import__("enum").StrEnum)
        assert [m.value for m in cls] == values, name
        assert all(cls(v) == v for v in values)
        labels = enums.ENUM_LABELS[name]
        assert set(labels) == set(values), name
        for value in values:
            assert labels[value]["en"].strip() and labels[value]["id"].strip(), (name, value)
    assert enums.PROTECTED_ZONE_LABELS == {"wall", "ceiling", "window", "door", "pillar"}
    assert enums.TERMINAL_JOB_STATUSES == {"succeeded", "failed", "cancelled"}


def test_meta_enums_endpoint_serves_every_enum(client: Any) -> None:
    body = client.get(f"{API}/meta/enums", headers={"Accept-Language": "en"}).json()
    assert body["locale"] == "en"
    assert {name: [v["value"] for v in values] for name, values in body["enums"].items()} == ENUMS
    role = {v["value"]: v for v in body["enums"]["Role"]}
    assert role["owner"]["label"] == "Owner" and role["owner"]["labels"] == {"en": "Owner", "id": "Pemilik"}
    assert client.get(f"{API}/meta/enums?lang=id").json()["enums"]["Role"][0]["label"] == "Pemilik"


# =============================================================================================
# §2.1 settings
# =============================================================================================
SETTINGS_DEFAULTS: dict[str, Any] = {
    "ENV": "development",
    "DATABASE_URL": "sqlite:///./data/app.db",
    "DATA_DIR": "./data",
    "STORAGE_BACKEND": "local",
    "STORAGE_DIR": "./data/storage",
    "S3_BUCKET": None,
    "S3_REGION": None,
    "S3_ENDPOINT_URL": None,
    "S3_ACCESS_KEY": None,
    "S3_SECRET_KEY": None,
    "SECRET_KEY": None,
    "ACCESS_TOKEN_TTL_MIN": 720,
    "REFRESH_TOKEN_TTL_DAYS": 30,
    "SIGNED_URL_TTL_SEC": 3600,
    "FILES_URL_PREFIX": "/files",
    "PUBLIC_BASE_URL": "http://localhost:8100",
    "FRONTEND_BASE_URL": "http://localhost:5173",
    "CORS_ORIGINS": ["http://localhost:5173", "https://localhost:5173"],
    "TRUSTED_PROXY_IPS": [],
    "JOBS_EAGER": False,
    "WORKER_IN_PROCESS": True,
    "WORKER_CONCURRENCY": 2,
    "JOB_STALE_SEC": 120,
    "JOB_MAX_ATTEMPTS": 3,
    "MAX_UPLOAD_MB": 25,
    "MAX_IMAGE_SIDE": 2048,
    "PREVIEW_SIZE": 1024,
    "GEMINI_API_KEY": "",
    "GEMINI_MODEL_FLASH": "gemini-3.8-flash",
    "GEMINI_MODEL_LITE": "gemini-3.5-flash-lite",
    "GEMINI_TIER": "free",
    "GEMINI_TIMEOUT_SEC": 30,
    "AI_SEGMENTATION": "auto",
    "AI_DEPTH": "auto",
    "AI_EDIT": "auto",
    "AI_UPSCALE": "auto",
    "AI_PRIVACY": "auto",
    "AI_CUTOUT": "auto",
    "AI_MODEL3D": "auto",
    "AI_QUALITY": "auto",
    "GPU_SERVER_URL": "",
    "GPU_SERVER_TOKEN": "",
    "GPU_TIMEOUT_SEC": 120,
    "MODELS_DIR": "./data/models",
    "ALLOW_NONCOMMERCIAL_MODELS": False,
    "STRUCTURE_SSIM_MIN": 0.80,
    "STRUCTURE_EDGE_F1_MIN": 0.55,
    "STRUCTURE_MAX_RETRIES": 2,
    "PRIVACY_BLUR_PERSONS": True,
    "RATE_LIMIT_PUBLIC_PER_MIN": 120,
    "RATE_LIMIT_LOGIN_PER_MIN": 10,
    "DEFAULT_LOCALE": "id",
    "DEFAULT_TIMEZONE": "Asia/Jakarta",
    "DEFAULT_TAX_RATE_BP": 1100,
    "C2PA_CERT_PATH": "",
    "C2PA_KEY_PATH": "",
    "LOG_LEVEL": "",
    "LOG_FORMAT": "",
}


def test_settings_fields_and_defaults_of_section_2_1(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert set(Settings.model_fields) == set(SETTINGS_DEFAULTS)
    for name, expected in SETTINGS_DEFAULTS.items():
        field = Settings.model_fields[name]
        raw = field.default_factory() if field.default_factory is not None else field.default  # type: ignore[call-arg]
        if isinstance(raw, Path):
            raw = raw.as_posix()
            expected = Path(expected).as_posix()
        assert raw == expected, f"{name}: {raw!r} != {expected!r}"
    # Instantiated without any environment: validators normalise paths relative to backend/.
    for name in SETTINGS_DEFAULTS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SECRET_KEY", "k" * 40)  # avoid creating DATA_DIR/secret.key
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.ENV == "development"
    assert settings.DATA_DIR == (BACKEND_DIR / "data").resolve()
    assert settings.STORAGE_DIR == (BACKEND_DIR / "data" / "storage").resolve()
    assert settings.MODELS_DIR == (BACKEND_DIR / "data" / "models").resolve()
    assert settings.DATABASE_URL == f"sqlite:///{(BACKEND_DIR / 'data' / 'app.db').resolve().as_posix()}"
    assert settings.CORS_ORIGINS == SETTINGS_DEFAULTS["CORS_ORIGINS"]
    assert settings.JOBS_EAGER is False and settings.WORKER_IN_PROCESS is True
    # production requires SECRET_KEY
    monkeypatch.delenv("SECRET_KEY")
    monkeypatch.setenv("ENV", "production")
    with pytest.raises(Exception, match="SECRET_KEY"):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_test_environment_settings_of_section_7() -> None:
    from app.core.config import get_settings

    s = get_settings()
    assert s.ENV == "test" and s.JOBS_EAGER is True and s.WORKER_IN_PROCESS is False
    assert s.GEMINI_API_KEY == "" and s.GPU_SERVER_URL == ""
    assert s.is_sqlite and s.STORAGE_BACKEND == "local"


# =============================================================================================
# §2.6 permission matrix
# =============================================================================================
O, D, S, C = "owner", "designer", "sales", "crew"
PERMISSION_MATRIX: dict[str, set[str]] = {
    "org.manage": {O},
    "venue.read": {O, D, S, C},
    "venue.write": {O, D},
    "venue.share": {O},
    "catalog.read": {O, D, S, C},
    "catalog.write": {O, D},
    "catalog.price": {O, S},
    "client.read": {O, D, S},
    "client.write": {O, S},
    "client.erase": {O},
    "event.read": {O, D, S, C},
    "event.write": {O, D, S},
    "scene.write": {O, D},
    "scene.approve": {O, D},
    "ai.generate": {O, D},
    "share.manage": {O, D, S},
    "comment.respond": {O, D, S},
    "quote.read": {O, D, S},
    "quote.write": {O, S},
    "setup.read": {O, D, S, C},
    "setup.check": {O, D, S, C},
    "ar.edit": {O, D},
    "metrics.read": {O, S},
}


def test_permission_matrix_of_section_2_6() -> None:
    from app.core.enums import Role
    from app.core.permissions import ROLE_PERMISSIONS, Permission, has_permission, permissions_for

    assert [p.value for p in Permission] == list(PERMISSION_MATRIX)
    for role in Role:
        expected = {p for p, roles in PERMISSION_MATRIX.items() if role.value in roles}
        assert {p.value for p in ROLE_PERMISSIONS[role]} == expected, role
        assert permissions_for(role.value) == sorted(expected)
        for perm in PERMISSION_MATRIX:
            assert has_permission(role.value, perm) is (perm in expected)
    assert has_permission("intruder", "venue.read") is False and has_permission(O, "no.such") is False


def test_require_dependency_rejects_unknown_permissions_at_import() -> None:
    from app.core.deps import require

    with pytest.raises(ValueError):
        require("venue.writ")
    assert callable(require("venue.write", "ai.generate"))


# =============================================================================================
# public APIs (names and parameter names of the documented signatures)
# =============================================================================================
def _params(fn: Any) -> list[str]:
    target = fn.__init__ if inspect.isclass(fn) else fn
    names = [p.name for p in inspect.signature(target).parameters.values()
             if p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)]
    return [n for n in names if n != "self"]


def _has_params(fn: Any, *names: str) -> None:
    params = _params(fn)
    assert params[: len(names)] == list(names), f"{getattr(fn, '__qualname__', fn)}{params} expected {names}"


def _has_kwonly(fn: Any, *names: str) -> None:
    sig = inspect.signature(fn)
    for name in names:
        assert name in sig.parameters, f"{fn.__qualname__} lacks {name}"
        assert sig.parameters[name].kind in (inspect.Parameter.KEYWORD_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)


def _default(fn: Any, name: str) -> Any:
    return inspect.signature(fn).parameters[name].default


def test_storage_api_of_section_2_7(tmp_path: Path) -> None:
    from app.storage import Storage, get_storage
    from app.storage.local import LocalStorage

    for method, params in {"put": ("key", "data", "content_type"), "get": ("key",), "exists": ("key",),
                           "delete": ("key",), "local_path": ("key",), "url": ("key", "ttl", "download_name")}.items():
        _has_params(getattr(Storage, method), *params)
        _has_params(getattr(LocalStorage, method), *params)
    storage = get_storage()
    assert isinstance(storage, Storage)
    storage.put("orgs/o1/venues/v1/photos/p1/image.jpg", b"\xff\xd8\xff data", "image/jpeg")
    url = storage.url("orgs/o1/venues/v1/photos/p1/image.jpg", 60, "foto.jpg")
    match = re.fullmatch(
        r"/files/orgs/o1/venues/v1/photos/p1/image\.jpg\?exp=(\d+)&sig=([A-Za-z0-9_-]+)&dl=foto\.jpg", url
    )
    assert match, url
    import base64
    import hashlib
    import hmac

    from app.core.config import get_settings

    exp = match.group(1)
    message = f"orgs/o1/venues/v1/photos/p1/image.jpg|{exp}|foto.jpg".encode()
    digest = hmac.new(get_settings().secret_key.encode(), message, hashlib.sha256).digest()
    assert match.group(2) == base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    for bad in ("../x", "a//b", "/abs", "a/../b", "a\\b", "C:/x", ".hidden/x"):
        with pytest.raises(Exception):
            storage.put(bad, b"x", "text/plain")


def test_jobs_api_of_section_2_8() -> None:
    import app.jobs as jobs

    _has_params(jobs.enqueue, "db", "type", "payload")
    _has_kwonly(jobs.enqueue, "org_id", "created_by", "priority", "max_attempts", "entity", "dedupe_key", "run_after")
    assert _default(jobs.enqueue, "priority") == 100 and _default(jobs.enqueue, "created_by") is None
    _has_params(jobs.job_handler, "job_type")
    for attr in ("session", "progress", "is_cancelled"):
        assert callable(getattr(jobs.JobContext, attr))
    _has_params(jobs.JobContext.progress, "f", "msg")
    source = inspect.getsource(jobs.JobContext.__init__)
    for attr in ("job_id", "type", "payload", "org_id", "attempt", "log"):
        assert f"self.{attr}" in source, attr
    assert issubclass(jobs.RetryableJobError, Exception) and issubclass(jobs.JobFailure, Exception)
    failure = jobs.JobFailure("job.failed")
    assert failure.code == "job.failed" and failure.message == "The task failed."
    assert jobs.JobFailure("x.y", "custom").message == "custom"


def test_job_api_shape_of_section_2_8() -> None:
    from app.schemas.common import JobOut

    assert list(JobOut.model_fields) == ["id", "type", "status", "progress", "progress_message", "result", "error",
                                         "attempts", "created_at", "started_at", "finished_at", "entity_type",
                                         "entity_id"]


def test_versioning_api_of_section_4_14() -> None:
    from app.services import versioning

    _has_params(versioning.snapshot_scene, "db", "scene")
    _has_params(versioning.create_version, "db", "scene")
    _has_kwonly(versioning.create_version, "message", "source", "user_id", "voter_id", "comment_id")
    _has_params(versioning.restore_version, "db", "scene", "number")
    _has_kwonly(versioning.restore_version, "user_id")
    _has_params(versioning.bump_revision, "scene")


def test_versioning_behaviour_of_section_4_14(db: Any) -> None:
    from conftest import orm_event, orm_item, orm_scene

    from app.db.models import Organization, PlacedItem, SceneVersion
    from app.services.versioning import bump_revision, create_version, restore_version, snapshot_scene

    org = Organization(name="V", slug="versioning-org")
    db.add(org)
    db.flush()
    scene = orm_scene(db, orm_event(db, org.id))
    item = orm_item(db, org.id)
    db.add(PlacedItem(scene_id=scene.id, catalog_item_id=item.id, position=[1.0, 0.0, 2.0]))
    db.flush()
    snap = snapshot_scene(db, scene)
    assert set(snap) >= {"schema", "scene", "brief", "items"} and snap["schema"] == 1
    assert set(snap["scene"]) == {"label", "name", "theme_id", "brief_id", "status", "data"}
    assert snap["brief"] is None and snap["items"][0]["catalog_item_id"] == item.id
    v1 = create_version(db, scene, message="first", source="manual", user_id="u1")
    assert (v1.number, scene.current_version_number, v1.source) == (1, 1, "manual")
    scene.name = "Changed"
    scene.data = {**scene.data, "notes": "changed"}
    assert bump_revision(scene) == 1
    db.flush()
    restored = restore_version(db, scene, 1, user_id="u1")
    numbers = [v.number for v in db.query(SceneVersion).filter_by(scene_id=scene.id).order_by(SceneVersion.number)]
    assert numbers == [1, 2, 3]  # auto-save of the changed state, then the restore version (never destructive)
    assert restored.source == "restore" and scene.name == "Option A" and scene.data["notes"] == ""
    assert scene.revision == 2


def test_access_helpers_of_section_2_6() -> None:
    from app.services import access

    _has_params(access.venue_access_level, "db", "org_id", "venue")
    sig = inspect.signature(access.get_venue_or_404)
    assert "need" in sig.parameters and sig.parameters["need"].default == "view"
    assert "need" in inspect.signature(access.get_photo_or_404).parameters
    for name in ("get_venue_or_404", "get_event_or_404", "get_scene_or_404", "get_photo_or_404", "get_item_or_404",
                 "get_asset_or_404"):
        assert callable(getattr(access, name))


def test_access_helpers_accept_both_call_forms(client: Any, owner: Any, other_org: Any) -> None:
    from conftest import orm_event, orm_venue

    from app.core.deps import build_org_context
    from app.core.errors import Forbidden, NotFound
    from app.db.models import User, VenueShare
    from app.db.session import SessionLocal
    from app.services.access import get_event_or_404, get_venue_or_404

    with SessionLocal() as db:
        venue = orm_venue(db, owner.org_id)
        event = orm_event(db, owner.org_id, venue)
        db.add(VenueShare(venue_id=venue.id, org_id=other_org.org_id, permission="view"))
        db.commit()
        ctx = build_org_context(db, db.get(User, owner.user_id), owner.org_id)
        other = build_org_context(db, db.get(User, other_org.user_id), other_org.org_id)
        assert get_venue_or_404(db, ctx, venue.id, need="owner") is venue
        assert get_venue_or_404(ctx, venue.id, "edit") is venue
        assert get_event_or_404(ctx, event.id) is event and get_event_or_404(db, ctx, event.id) is event
        assert get_venue_or_404(other, venue.id) is venue  # shared with view access
        with pytest.raises(Forbidden):
            get_venue_or_404(other, venue.id, need="use")
        with pytest.raises(NotFound):
            get_event_or_404(other, event.id)  # cross-org → 404, never 403


def test_catalog_query_api() -> None:
    from app.services.catalog_query import search_catalog

    _has_params(search_catalog, "db", "org_id")
    _has_kwonly(search_catalog, "query", "category", "color_hex", "zone", "include_concepts", "limit")


def test_imaging_api_of_section_2_12() -> None:
    from app.imaging import color, geometry, io, label, masks, recolor

    _has_params(io.load_upload, "data")
    _has_kwonly(io.load_upload, "max_side")
    assert {"rgb", "meta"} <= {f.name for f in dc_fields(io.LoadedImage)}
    _has_params(io.decode_image, "data")
    _has_params(io.decode_rgba, "data")
    _has_params(io.encode_jpeg, "rgb", "quality")
    assert _default(io.encode_jpeg, "quality") == 90
    _has_params(io.encode_png, "arr")
    _has_params(io.encode_webp, "rgb", "quality")
    assert _default(io.encode_webp, "quality") == 85
    _has_params(io.make_thumbnail, "rgb", "max_side")
    assert _default(io.make_thumbnail, "max_side") == 384
    _has_params(masks.load_mask, "data", "size")
    _has_params(masks.encode_mask, "mask")
    _has_params(masks.feather, "mask", "radius_px")
    _has_params(masks.bbox_norm, "mask")
    _has_params(masks.polygon_to_mask, "points_norm", "size")
    _has_params(masks.dilate, "mask", "px")
    _has_params(masks.mask_union, "masks")
    _has_params(masks.coverage, "mask")
    for name in ("hex_to_rgb", "rgb_to_hex", "srgb_to_linear", "linear_to_srgb", "rgb_to_oklab", "oklab_to_rgb",
                 "is_hex"):
        assert callable(getattr(color, name))
    _has_params(color.extract_palette, "rgb", "k", "mask")
    assert _default(color.extract_palette, "k") == 5
    _has_params(color.color_name, "hex_color", "locale")
    _has_params(recolor.recolor, "rgb", "mask", "hex", "strength", "detail")
    assert _default(recolor.recolor, "strength") == 1.0 and _default(recolor.recolor, "detail") == 1.0
    _has_params(recolor.recolor_many, "rgb", "items")
    _has_params(label.apply_label, "rgb", "text")
    assert _default(label.apply_label, "text") == "AI preview"
    _has_params(label.embed_provenance, "image_bytes", "fmt", "meta")
    _has_params(geometry.ground_point, "u", "v", "cam")
    _has_params(geometry.pixels_per_meter_at, "v", "cam")
    _has_params(geometry.object_pixel_height, "height_m", "v_base", "cam")
    _has_params(geometry.ground_area_m2, "mask", "cam")
    _has_params(geometry.calibrate_from_floor_distance, "p1", "p2", "length_m", "cam")
    _has_params(geometry.calibrate_from_vertical, "base_uv", "top_uv", "height_m", "cam")
    _has_params(geometry.zone_size, "mask", "label", "cam")
    _has_params(geometry.camera_from_exif, "exif", "width", "height")


def test_imaging_behaviour_spot_checks() -> None:
    """A few §2.12 invariants (exhaustive checks live in test_imaging_*.py)."""
    from app.ai.base import CameraModel
    from app.imaging.color import oklab_to_rgb, rgb_to_oklab
    from app.imaging.geometry import ground_point, object_pixel_height, pixels_per_meter_at
    from app.imaging.recolor import recolor

    rgb = np.random.default_rng(0).integers(0, 256, (8, 8, 3), dtype=np.uint8)
    assert np.array_equal(recolor(rgb, np.zeros((8, 8), np.uint8), "#B3001B"), rgb)  # no pixel ≥ 0.5 → unchanged
    out = recolor(rgb, np.full((8, 8), 255, np.uint8), "#FF0000", strength=0.0)
    assert np.array_equal(out, rgb)
    lab = rgb_to_oklab(np.array([[1.0, 1.0, 1.0]]))
    assert abs(lab[0, 0] - 1.0) < 1e-6 and np.allclose(oklab_to_rgb(lab), 1.0, atol=1e-6)
    cam = CameraModel(width=1000, height=800, f35_mm=36.0, horizon_v=0.5, camera_height_m=1.5)
    assert cam.focal_px == pytest.approx(1000.0)
    x, z = ground_point(500.0, 800.0, cam)  # f·h/(v − v_h) = 1000·1.5/400
    assert x == pytest.approx(0.0) and z == pytest.approx(3.75)
    assert ground_point(500.0, 400.0, cam) is None
    assert pixels_per_meter_at(800.0, cam) == pytest.approx(400.0 / 1.5)
    assert object_pixel_height(2.0, 800.0, cam) == pytest.approx(2.0 * 400.0 / 1.5)


def test_ai_base_and_registry_of_section_2_9() -> None:
    from app.ai import base, registry

    expect = {
        "ZoneMask": ["label", "mask", "confidence", "source", "display_name"],
        "CameraModel": ["width", "height", "f35_mm", "horizon_v", "camera_height_m", "roll_deg", "calibrated",
                        "source"],
        "DepthResult": ["depth", "metric", "camera"],
        "Detection": ["kind", "box", "score"],
        "RefImage": ["name", "rgba", "category", "real_size", "item_id", "variant_id", "target_zone", "placement"],
        "EditRequest": ["image", "edit_mask", "zone_masks", "zone_labels", "prompt", "negative_prompt", "zone_prompts",
                        "references", "brief", "palette", "seed", "num_variations", "mode", "quality", "camera",
                        "strength", "region_instruction"],
        "EditResult": ["image", "seed", "provider", "model", "meta"],
    }
    for name, names in expect.items():
        cls = getattr(base, name)
        assert is_dataclass(cls) and [f.name for f in dc_fields(cls)] == names, name
    cam = base.CameraModel(width=100, height=50)
    assert (cam.f35_mm, cam.horizon_v, cam.camera_height_m, cam.roll_deg, cam.calibrated, cam.source) == (
        26.0, 0.5, 1.5, 0.0, False, "default")
    assert base.EditRequest.__dataclass_fields__["strength"].default == 0.85
    hints = typing.get_type_hints(base.Provider, include_extras=True)
    for attr in ("kind", "name", "priority", "models"):
        assert attr in hints, attr
    assert base.Provider.models == []
    assert inspect.isabstract(base.Provider) and "is_available" in base.Provider.__abstractmethods__
    methods = {
        base.SegmentationProvider: ("segment", ["image", "classes", "hints"]),
        base.DepthProvider: ("estimate", ["image", "camera"]),
        base.EditProvider: ("edit", ["req"]),
        base.UpscaleProvider: ("upscale", ["image", "scale"]),
        base.PrivacyProvider: ("detect", ["image"]),
        base.CutoutProvider: ("cutout", ["image", "hint_box"]),
        base.Model3DProvider: ("generate", ["images", "real_size", "category"]),
    }
    for cls, (method, params) in methods.items():
        assert _params(getattr(cls, method)) == params, cls
    assert _params(base.QualityProvider.structure) == ["original", "generated", "protected_mask"]
    assert _params(base.QualityProvider.similarity) == ["a_rgba", "b_rgba"]
    assert _default(base.UpscaleProvider.upscale, "scale") == 2
    _has_params(registry.register_provider, "cls")
    _has_params(registry.get_provider, "kind")
    assert callable(registry.providers_status)
    privacy = registry.get_provider("privacy")  # CPU fallback always available
    assert privacy.kind == "privacy" and privacy.priority in (10, 50, 100)


def test_license_register_of_section_2_9(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.ai.licenses import MODEL_LICENSES, enforce_commercial_license, get_license
    from app.core.config import reset_settings
    from app.core.errors import ProviderUnavailable

    expected = {
        "Qwen/Qwen-Image-Edit-2511": True, "flux2-klein-4b": True, "z-image-turbo": True,
        "flux1-kontext-dev": False, "flux2-dev": False, "flux2-klein-9b": False, "qwen-image-2.1": False,
        "trellis2": True, "pixal3d": True, "hunyuan3d-2.1": False, "sam3d-objects": False, "sam3": None,
        "rf-detr-seg": True, "depth-anything-3": None, "mapanything": True, "real-esrgan": True, "siglip2": True,
        "lpips": True, "wan2.2": True, "yunet": True, "opencv": True, "superpoint": False, "aliked": None, "disk": None,
    }
    for model_id, ok in expected.items():
        lic = get_license(model_id)
        assert lic is not None, model_id
        assert lic.commercial_ok is ok, model_id
    assert all(lic.license for lic in MODEL_LICENSES.values())
    _has_params(enforce_commercial_license, "model_id")
    enforce_commercial_license("flux2-dev")  # test env: allowed
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("SECRET_KEY", "p" * 40)
    reset_settings()
    try:
        enforce_commercial_license("qwen-image-edit-2511")
        for blocked in ("flux2-dev", "sam3", "unknown-model"):
            with pytest.raises(ProviderUnavailable):
                enforce_commercial_license(blocked)
        monkeypatch.setenv("ALLOW_NONCOMMERCIAL_MODELS", "true")
        reset_settings()
        enforce_commercial_license("flux2-dev")
    finally:
        monkeypatch.setenv("ENV", "test")
        monkeypatch.delenv("ALLOW_NONCOMMERCIAL_MODELS", raising=False)
        monkeypatch.delenv("SECRET_KEY", raising=False)
        reset_settings()


def test_gpu_client_api_of_section_2_9() -> None:
    from app.ai.gpu_client import GpuClient

    for name in ("available", "health", "post"):
        assert callable(getattr(GpuClient, name))
    _has_params(GpuClient.post, "path", "files", "data")
    assert GpuClient().available() is False  # GPU_SERVER_URL empty in tests


def test_gemini_api_of_section_2_11() -> None:
    from pydantic import BaseModel

    from app.ai.gemini import GeminiClient, LLMUnavailable, SafeImage, ToolSpec, get_gemini

    assert issubclass(LLMUnavailable, Exception)
    _has_params(GeminiClient.available, "org", "with_images")
    assert inspect.signature(GeminiClient.available).parameters["with_images"].kind == inspect.Parameter.KEYWORD_ONLY
    _has_kwonly(GeminiClient.generate_json, "model", "system", "prompt", "images", "schema", "tools", "max_tool_rounds",
                "timeout")
    assert _default(GeminiClient.generate_json, "max_tool_rounds") == 3
    _has_kwonly(GeminiClient.generate_text, "model", "system", "prompt", "timeout")
    assert [f.name for f in dc_fields(ToolSpec)] == ["name", "description", "parameters", "fn"]
    assert ToolSpec.__dataclass_params__.frozen  # type: ignore[attr-defined]
    with pytest.raises(TypeError):
        SafeImage(data=b"x", mime="image/jpeg")  # only make_safe_image() can create one
    client = get_gemini()
    assert client is get_gemini() and client.available() is False  # no key in tests

    class Out(BaseModel):
        x: int

    with pytest.raises(LLMUnavailable):
        client.generate_json(model="flash", system="s", prompt="p", schema=Out)


def test_privacy_api_of_section_5_10() -> None:
    from app.ai.gemini import SafeImage
    from app.core.errors import BadRequest
    from app.services import privacy

    _has_params(privacy.mask_people, "rgb")
    _has_params(privacy.make_safe_image, "rgb", "report")
    _has_params(privacy.check_instruction, "text")
    rgb = np.full((96, 128, 3), 180, dtype=np.uint8)
    masked, report = privacy.mask_people(rgb)
    assert masked.shape == rgb.shape and masked is not rgb
    assert {"faces", "persons", "masked", "method", "version", "checked_at"} <= set(report)
    assert report["masked"] is True and report["version"] == 1
    safe = privacy.make_safe_image(masked, report)
    assert isinstance(safe, SafeImage) and safe.mime == "image/jpeg" and safe.data[:3] == b"\xff\xd8\xff"
    with pytest.raises(ValueError):
        privacy.make_safe_image(rgb, {"masked": False})
    for bad in ("add a bride", "change her face", "tambahkan orang", "ganti wajah"):
        with pytest.raises(BadRequest) as info:
            privacy.check_instruction(bad)
        assert info.value.code == "safety.people_edit"
    for ok in ("meja tamu", "kursi pengantin", "pelaminan", "add red roses to the arch"):
        privacy.check_instruction(ok)
    for term in ("people", "person", "human", "face", "crowd"):
        assert term in privacy.PEOPLE_NEGATIVE_PROMPT


def test_core_helpers_of_sections_2_2_and_2_5_to_2_15() -> None:
    from app.core import audit, deps, errors, hooks, i18n, ratelimit
    from app.db import session

    statuses = {"BadRequest": 400, "Unauthorized": 401, "Forbidden": 403, "NotFound": 404, "Conflict": 409,
                "ValidationFailed": 422, "PayloadTooLarge": 413, "UnsupportedMedia": 415, "RateLimited": 429,
                "ProviderUnavailable": 503}
    _has_params(errors.AppError, "code", "message_key", "status", "params", "details")
    for name, status in statuses.items():
        cls = getattr(errors, name)
        assert issubclass(cls, errors.AppError) and cls.status == status
    _has_params(i18n.register_messages, "messages")
    _has_params(i18n.t, "key", "locale")
    assert i18n.normalize_locale("en-US") == "en" and i18n.normalize_locale("xx") == "id"
    assert i18n.t("validation_error", "id") != i18n.t("validation_error", "en")
    assert i18n.t("rate_limited", "en", retry_after=5).endswith("5 seconds and try again.")
    assert i18n.t("unknown.key", "en") == "unknown.key"
    _has_params(ratelimit.rate_limit, "bucket", "per_min", "key")
    _has_kwonly(audit.audit, "action", "entity_type", "entity_id", "org_id", "user_id", "actor", "data", "ip")
    assert callable(hooks.on_startup)
    for name in ("get_db", "get_locale", "get_current_user", "get_ctx", "require", "get_share_ctx", "pagination"):
        assert callable(getattr(deps, name)), name
    assert {"user", "org", "membership", "role", "locale"} <= set(deps.OrgContext.__dataclass_fields__)
    assert {"link", "event", "org", "voter", "locale"} <= set(deps.ShareContext.__dataclass_fields__)
    for name in ("get_db", "session_scope", "init_db", "SessionLocal"):
        assert hasattr(session, name)
    sl = session.SessionLocal
    assert sl.kw["expire_on_commit"] is False and sl.kw["autoflush"] is False


def test_app_factory_of_section_2_15() -> None:
    import app.main as main_module

    assert callable(main_module.create_app) and main_module.app is not None


# =============================================================================================
# §3 Foundation endpoints
# =============================================================================================
FOUNDATION_ROUTES = {
    ("GET", "/api/health"),
    ("GET", f"{API}/meta/enums"),
    ("GET", f"{API}/ai/status"),
    ("POST", f"{API}/auth/register"),
    ("POST", f"{API}/auth/login"),
    ("POST", f"{API}/auth/refresh"),
    ("POST", f"{API}/auth/logout"),
    ("GET", f"{API}/auth/me"),
    ("PATCH", f"{API}/auth/me"),
    ("GET", f"{API}/org"),
    ("PATCH", f"{API}/org"),
    ("GET", f"{API}/orgs/directory"),
    ("GET", f"{API}/org/members"),
    ("POST", f"{API}/org/members"),
    ("PATCH", f"{API}/org/members/{{membership_id}}"),
    ("DELETE", f"{API}/org/members/{{membership_id}}"),
    ("GET", f"{API}/jobs/{{job_id}}"),
    ("POST", f"{API}/jobs/{{job_id}}/cancel"),
    ("GET", "/files/{key}"),
}


def test_foundation_endpoints_of_section_3(app: Any) -> None:
    """Checked through the OpenAPI document (FastAPI 0.142 composes included routers lazily, so
    ``app.routes`` is not a flat list of ``APIRoute`` objects)."""
    spec = app.openapi()
    operation_ids: list[str] = []
    for method, path in sorted(FOUNDATION_ROUTES):
        operation = spec["paths"].get(path, {}).get(method.lower())
        assert operation is not None, f"{method} {path} missing"
        assert operation.get("tags"), f"{method} {path} has no tag"
        assert re.fullmatch(r"[a-z][a-z0-9_]*", operation["operationId"]), operation["operationId"]
        operation_ids.append(operation["operationId"])
        assert operation["responses"]["default"]["content"]["application/json"]["schema"]["$ref"].endswith("/ErrorOut")
        if path != "/files/{key}":
            success = next(code for code in operation["responses"] if code.startswith("2"))
            assert "schema" in operation["responses"][success]["content"]["application/json"], (method, path)
    assert len(set(operation_ids)) == len(operation_ids)
    assert spec["paths"]["/api/v1/auth/login"]["post"]["operationId"] == "login"
    assert spec["paths"]["/api/v1/jobs/{job_id}"]["get"]["operationId"] == "get_job_status"
    assert spec["paths"]["/files/{key}"]["get"]["operationId"] == "get_file"


def test_smoke_flow_of_foundation_endpoints(client: Any) -> None:
    assert client.get("/api/health").json()["status"] == "ok"
    reg = client.post(f"{API}/auth/register", json={"email": "smoke@example.com", "password": "Password123!",
                                                   "full_name": "Smoke", "org_name": "Smoke Decor",
                                                   "org_kind": "decorator", "locale": "en"})
    assert reg.status_code == 201
    body = reg.json()
    assert {"access_token", "refresh_token", "token_type", "expires_in", "user", "memberships"} <= set(body)
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    me = client.get(f"{API}/auth/me", headers=headers).json()
    assert me["role"] == "owner" and set(me["permissions"]) == set(PERMISSION_MATRIX)
    org = client.get(f"{API}/org", headers=headers).json()
    assert org["settings"]["gemini_mode"] == "auto" and org["tax_rate_bp"] == 1100 and org["currency"] == "IDR"
    assert client.get(f"{API}/ai/status", headers=headers).status_code == 200
    login = client.post(f"{API}/auth/login", json={"email": "SMOKE@example.com", "password": "Password123!"})
    assert login.status_code == 200
    refreshed = client.post(f"{API}/auth/refresh", json={"refresh_token": login.json()["refresh_token"]})
    assert refreshed.status_code == 200
    # the rotated token is now "reused" → every session of the user is revoked
    reuse = client.post(f"{API}/auth/refresh", json={"refresh_token": login.json()["refresh_token"]})
    assert reuse.status_code == 401 and reuse.json()["error"]["code"] == "auth.refresh_reused"
    assert client.get(f"{API}/auth/me", headers=headers).json()["error"]["code"] == "auth.session_revoked"


# =============================================================================================
# frontend mirrors are current
# =============================================================================================
def test_frontend_contract_fixture_is_current() -> None:
    from app.scripts.export_contract import DEFAULT_OUT, build_contract, render

    assert DEFAULT_OUT == REPO_DIR / "frontend" / "src" / "lib" / "__fixtures__" / "contract.json"
    assert DEFAULT_OUT.is_file(), "run: python -m app.scripts.export_contract"
    assert DEFAULT_OUT.read_text(encoding="utf-8") == render(build_contract()), (
        "frontend/src/lib/__fixtures__/contract.json is stale: run `python -m app.scripts.export_contract` "
        "from backend/ and update the frontend mirror (npm test)")


def test_frontend_recolor_vectors_are_current() -> None:
    from app.scripts.export_recolor_vectors import DEFAULT_OUT, build_vectors, render

    assert DEFAULT_OUT.is_file(), "run: python -m app.scripts.export_recolor_vectors"
    data = build_vectors()
    assert len(data["vectors"]) >= 12
    for target in ("#000000", "#FFFFFF", "#FF0000", "#00FF00", "#0000FF"):
        assert target in data["targets"]
    assert any(v["alpha"] is not None for v in data["vectors"])
    assert any(any(0 < x < 255 for x in layer["mask"]) for v in data["vectors"] for layer in v["layers"])
    assert DEFAULT_OUT.read_text(encoding="utf-8") == render(data), (
        "frontend/src/lib/recolor/__fixtures__/vectors.json is stale: run "
        "`python -m app.scripts.export_recolor_vectors` from backend/")


def test_frontend_permission_and_enum_mirrors_parse() -> None:
    """Cheap backend-side sanity check of the TypeScript mirrors (the authoritative check is the vitest)."""
    enums_ts = (REPO_DIR / "frontend" / "src" / "lib" / "enums.ts").read_text(encoding="utf-8")
    perms_ts = (REPO_DIR / "frontend" / "src" / "lib" / "permissions.ts").read_text(encoding="utf-8")
    for values in ENUMS.values():
        for value in values:
            assert f"'{value}'" in enums_ts, value
    for perm in PERMISSION_MATRIX:
        assert f"'{perm}'" in perms_ts, perm


# =============================================================================================
# error localization: every code raised by foundation code is bilingual
# =============================================================================================
FOUNDATION_SOURCES = [
    "app/main.py", "app/files.py", "app/core", "app/db", "app/storage", "app/jobs/queue.py", "app/jobs/worker.py",
    "app/jobs/registry.py", "app/services/access.py", "app/services/versioning.py", "app/services/catalog_query.py",
    "app/services/privacy.py", "app/api/routers/auth.py", "app/api/routers/org.py", "app/api/routers/jobs.py",
    "app/api/routers/meta.py", "app/api/routers/health.py", "app/imaging", "app/ai/base.py", "app/ai/registry.py",
    "app/ai/licenses.py", "app/ai/gpu_client.py", "app/ai/gemini", "app/ai/privacy",
]
_ERROR_CLASSES = {"AppError", "BadRequest", "Unauthorized", "Forbidden", "NotFound", "Conflict", "Gone",
                  "ValidationFailed", "PayloadTooLarge", "UnsupportedMedia", "RateLimited", "ProviderUnavailable",
                  "JobFailure", "RetryableJobError"}


def _raised_codes(source: str) -> set[str]:
    """Error codes passed as string literals to the error classes (AST-based: docstrings do not count)."""
    import ast

    codes: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
        if name not in _ERROR_CLASSES:
            continue
        if name == "RetryableJobError":
            for kw in node.keywords:
                if kw.arg == "code" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                    codes.add(kw.value.value)
            continue
        if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            codes.add(node.args[0].value)
    return codes


def _foundation_files() -> list[Path]:
    files: list[Path] = []
    for rel in FOUNDATION_SOURCES:
        path = BACKEND_DIR / rel
        files.extend(sorted(path.rglob("*.py")) if path.is_dir() else [path])
    return files


def test_every_foundation_error_code_is_bilingual() -> None:
    import importlib

    from app.core.i18n import load_message_modules, messages_snapshot

    load_message_modules()
    for module in ("app.imaging.io", "app.imaging.masks", "app.services.privacy", "app.ai.registry",
                   "app.ai.licenses", "app.ai.gpu_client", "app.storage.s3"):
        importlib.import_module(module)
    catalogue = messages_snapshot()
    codes: set[str] = set()
    for path in _foundation_files():
        codes |= _raised_codes(path.read_text(encoding="utf-8"))
    assert len(codes) > 40
    missing = sorted(c for c in codes if c not in catalogue)
    assert not missing, f"unregistered error codes: {missing}"
    for code in codes:
        assert catalogue[code].get("en") and catalogue[code].get("id"), code


_CATALOGUE_SCRIPT = """
import json, sys
from string import Formatter
from app.main import create_app
create_app()  # loads app/i18n/* and every router (and the services they import)
import app.imaging.io, app.imaging.masks, app.services.privacy, app.ai.registry, app.ai.licenses, app.ai.gpu_client
from app.ai.registry import discover_providers
discover_providers()
from app.core.i18n import messages_snapshot
problems = []
for key, tr in sorted(messages_snapshot().items()):
    if set(tr) != {"en", "id"} or not all(str(v).strip() for v in tr.values()):
        problems.append(f"{key}: needs non-empty en and id")
        continue
    names = {loc: sorted({f for _, f, _, _ in Formatter().parse(text) if f}) for loc, text in tr.items()}
    if names["en"] != names["id"]:
        problems.append(f"{key}: placeholders differ {names}")
print(json.dumps({"count": len(messages_snapshot()), "problems": problems}))
"""


def test_every_registered_message_has_matching_placeholders(tmp_path: Path) -> None:
    """Every message the application registers exists in en and id with the same ``{placeholders}``.

    Runs in a fresh interpreter so that messages registered by other tests do not interfere.
    """
    import os
    import subprocess
    import sys

    env = {**os.environ, "ENV": "test", "DATA_DIR": str(tmp_path / "data"),
           "DATABASE_URL": f"sqlite:///{(tmp_path / 'x.db').as_posix()}"}
    proc = subprocess.run([sys.executable, "-c", _CATALOGUE_SCRIPT], cwd=str(BACKEND_DIR), env=env,
                          capture_output=True, text=True, timeout=240)
    assert proc.returncode == 0, proc.stderr[-2000:]
    result = json.loads(proc.stdout.strip().splitlines()[-1])
    assert result["count"] > 80
    assert result["problems"] == []


def test_openapi_export_is_complete(app: Any, tmp_path: Path) -> None:
    from app.scripts.export_openapi import duplicate_operation_ids, main

    spec = app.openapi()
    assert not duplicate_operation_ids(spec)
    out = tmp_path / "openapi.json"
    # --allow-partial: a feature router that does not import yet must not fail the foundation gate (the script
    # itself refuses partial exports without the flag; see test_foundation_meta).
    assert main([str(out), "--allow-partial"]) == 0
    exported = json.loads(out.read_text(encoding="utf-8"))
    assert "/api/v1/auth/login" in exported["paths"] and "ErrorOut" in exported["components"]["schemas"]
    for method, path in FOUNDATION_ROUTES:
        assert method.lower() in exported["paths"][path], (method, path)
