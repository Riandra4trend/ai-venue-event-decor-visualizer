"""The permission matrix must equal the table in docs/ARCHITECTURE.md §2.6 exactly."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.core.config import REPO_DIR
from app.core.deps import require
from app.core.enums import Role
from app.core.permissions import ROLE_PERMISSIONS, Permission, has_permission, permissions_for

DOC = REPO_DIR / "docs" / "ARCHITECTURE.md"


def _doc_matrix() -> dict[str, set[str]]:
    text = Path(DOC).read_text(encoding="utf-8")
    start = text.index("| Permission | owner | designer | sales | crew |")
    lines = text[start:].splitlines()
    roles = ["owner", "designer", "sales", "crew"]
    matrix: dict[str, set[str]] = {r: set() for r in roles}
    for line in lines[2:]:
        if not line.startswith("|"):
            break
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        perm = cells[0]
        assert re.fullmatch(r"[a-z]+\.[a-z]+", perm), perm
        for role, cell in zip(roles, cells[1:], strict=True):
            if cell:
                matrix[role].add(perm)
    return matrix


def test_matrix_equals_architecture_doc():
    doc = _doc_matrix()
    code = {role.value: {p.value for p in perms} for role, perms in ROLE_PERMISSIONS.items()}
    assert code == doc


def test_every_permission_appears_in_doc():
    doc = _doc_matrix()
    assert {p.value for p in Permission} == set().union(*doc.values())
    assert set(ROLE_PERMISSIONS) == set(Role)


def test_has_permission_accepts_strings_and_enums():
    assert has_permission("owner", "org.manage")
    assert has_permission(Role.designer, Permission.scene_write)
    assert not has_permission("crew", "event.write")
    assert not has_permission("sales", "ai.generate")
    assert not has_permission(None, "venue.read")
    assert not has_permission("admin", "venue.read")
    assert not has_permission("owner", "venue.destroy")


def test_permission_aliases_and_listing():
    assert Permission.VENUE_WRITE is Permission.venue_write == "venue.write"
    assert permissions_for("crew") == ["catalog.read", "event.read", "setup.check", "setup.read", "venue.read"]
    assert permissions_for("nobody") == []


def test_require_rejects_unknown_permission_at_definition_time():
    with pytest.raises(ValueError):
        require("venue.destroy")
    assert callable(require("venue.read", Permission.catalog_price))
