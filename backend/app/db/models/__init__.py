"""ORM models (ARCHITECTURE §2.3).

Importing this package imports **every** module in it (``pkgutil``), so ``Base.metadata`` is complete –
including feature extension modules ``app/db/models/<feature>_extra.py`` (never edit another domain's
module; add a new one).

Foundation model classes are re-exported here: ``from app.db.models import Venue, Event, Scene``.

Outside production a broken extension module is logged and skipped (so one package's bug does not take
every other package's tests down); in production the import error is raised (fail fast).
"""

from __future__ import annotations

import importlib
import logging
import os
import pkgutil

from app.db.base import Base
from app.db.models.catalog import CatalogItem, CatalogVariant, DesignAsset, Package, PackageItem
from app.db.models.core import (
    AuditLog,
    Job,
    Membership,
    OrgCounter,
    Organization,
    RefreshToken,
    User,
    default_org_settings,
)
from app.db.models.event import (
    Client,
    Event,
    PlacedItem,
    Scene,
    SceneCapture,
    SceneVersion,
    Template,
    default_scene_data,
)
from app.db.models.preview import DetailCrop, GeneratedImage, Generation, PreviewRating
from app.db.models.quote import BillOfMaterials, BomLine, ChecklistItem, Quote, SetupGuide
from app.db.models.share import SHARE_PERMISSION_KEYS, Comment, Favorite, ShareLink, Vote, Voter
from app.db.models.theme import DesignBrief, ReferenceImage, Theme
from app.db.models.venue import AlignmentPoint, Twin, Venue, VenueMarker, VenuePhoto, VenueShare, Zone

log = logging.getLogger(__name__)

_FOUNDATION_MODULES = {"core", "venue", "theme", "catalog", "event", "preview", "share", "quote"}


def _strict() -> bool:
    try:
        from app.core.config import get_settings

        return get_settings().is_production
    except Exception:  # pragma: no cover - settings invalid: be strict
        return os.environ.get("ENV", "").lower() == "production"


def _import_extension_modules() -> list[str]:
    imported: list[str] = []
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
        if info.name.startswith("_") or info.name in _FOUNDATION_MODULES:
            continue
        name = f"{__name__}.{info.name}"
        try:
            importlib.import_module(name)
            imported.append(name)
        except Exception:
            if _strict():
                raise
            log.exception("failed to import model module %s (skipped)", name)
    return imported


EXTENSION_MODULES: list[str] = _import_extension_modules()

__all__ = [
    "SHARE_PERMISSION_KEYS",
    "AlignmentPoint",
    "AuditLog",
    "Base",
    "BillOfMaterials",
    "BomLine",
    "CatalogItem",
    "CatalogVariant",
    "ChecklistItem",
    "Client",
    "Comment",
    "DesignAsset",
    "DesignBrief",
    "DetailCrop",
    "Event",
    "Favorite",
    "GeneratedImage",
    "Generation",
    "Job",
    "Membership",
    "OrgCounter",
    "Organization",
    "Package",
    "PackageItem",
    "PlacedItem",
    "PreviewRating",
    "Quote",
    "ReferenceImage",
    "RefreshToken",
    "Scene",
    "SceneCapture",
    "SceneVersion",
    "SetupGuide",
    "ShareLink",
    "Template",
    "Theme",
    "Twin",
    "User",
    "Venue",
    "VenueMarker",
    "VenuePhoto",
    "VenueShare",
    "Vote",
    "Voter",
    "Zone",
    "default_org_settings",
    "default_scene_data",
]
