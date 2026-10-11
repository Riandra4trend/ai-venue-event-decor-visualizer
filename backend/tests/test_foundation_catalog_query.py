"""Catalog search (app.services.catalog_query)."""

from __future__ import annotations

import math

import pytest
from conftest import orm_item

from app.core.timeutil import utcnow
from app.db.models import CatalogVariant, Organization
from app.services.catalog_query import CatalogHit, hex_to_oklab, oklab_distance, search_catalog


@pytest.fixture
def catalog(db):
    org = Organization(name="Catalog Org", slug="catalog-org")
    other = Organization(name="Other Org", slug="other-org")
    db.add_all([org, other])
    db.flush()
    items = {
        "red_arch": orm_item(
            db, org.id, name="Lengkung Mawar Merah", sku="ARC-RED-01", category="arch",
            description="Gapura bunga untuk aisle", colors=[{"hex": "#B3001B", "name": "Merah mawar"}],
            flower_types=["rose"], materials=["metal frame"], style_tags=["romantic", "modern"],
            suitable_zones=["aisle", "entrance"],
        ),
        "white_arch": orm_item(
            db, org.id, name="White Hydrangea Arch", sku="ARC-WHT-01", category="arch",
            colors=[{"hex": "#FFFFFF", "name": "White"}], flower_types=["hydrangea"],
            style_tags=["classic"], suitable_zones=["aisle"],
        ),
        "gold_stand": orm_item(
            db, org.id, name="Gold Flower Stand", category="flower_stand",
            colors=[{"hex": "#D4AF37", "name": "Emas"}], materials=["brass"], suitable_zones=["pelaminan", "tables"],
        ),
        "centerpiece": orm_item(
            db, org.id, name="Rustic Centerpiece", category="centerpiece", description="Eucalyptus and candles",
            colors=[{"hex": "#9CAF88", "name": "Sage"}], flower_types=["eucalyptus"], suitable_zones=["table"],
        ),
        "concept": orm_item(db, org.id, name="Concept Rose Wall", category="backdrop", is_concept=True,
                            flower_types=["rose"], colors=[{"hex": "#B3001B"}]),
        "archived": orm_item(db, org.id, name="Old Rose Arch", category="arch", status="archived",
                             flower_types=["rose"]),
        "deleted": orm_item(db, org.id, name="Deleted Rose Arch", category="arch", deleted_at=utcnow(),
                            flower_types=["rose"]),
        "foreign": orm_item(db, other.id, name="Foreign Rose Arch", category="arch", flower_types=["rose"]),
    }
    db.add(CatalogVariant(item_id=items["white_arch"].id, name="Blush pink", color_hex="#F4C2C2"))
    db.add(CatalogVariant(item_id=items["white_arch"].id, name="Deep red", color_hex="#B00020"))
    db.commit()
    return org, items


def _ids(hits: list[CatalogHit]) -> list[str]:
    return [h.item.id for h in hits]


def test_text_query_ranks_best_match_first(db, catalog):
    org, items = catalog
    hits = search_catalog(db, org.id, query="red rose arch")
    assert hits[0].item.id == items["red_arch"].id
    assert items["white_arch"].id in _ids(hits)  # matches "arch" (and its red variant)
    assert items["concept"].id not in _ids(hits)
    assert items["archived"].id not in _ids(hits) and items["deleted"].id not in _ids(hits)
    assert items["foreign"].id not in _ids(hits)
    assert any(m.startswith("rose:") for m in hits[0].matched)


def test_indonesian_query_maps_synonyms(db, catalog):
    org, items = catalog
    hits = search_catalog(db, org.id, query="tema merah, banyak mawar")
    assert hits[0].item.id == items["red_arch"].id
    stand = search_catalog(db, org.id, query="standing bunga emas")
    assert stand[0].item.id == items["gold_stand"].id


def test_case_insensitive_fields(db, catalog):
    org, items = catalog
    assert _ids(search_catalog(db, org.id, query="arc-red-01"))[0] == items["red_arch"].id  # sku
    assert _ids(search_catalog(db, org.id, query="ROMANTIC")) == [items["red_arch"].id]  # style tag
    assert _ids(search_catalog(db, org.id, query="Brass")) == [items["gold_stand"].id]  # material
    assert _ids(search_catalog(db, org.id, query="candles")) == [items["centerpiece"].id]  # description
    assert search_catalog(db, org.id, query="zzzz-unknown") == []


def test_filters(db, catalog):
    org, items = catalog
    assert set(_ids(search_catalog(db, org.id, category="arch"))) == {items["red_arch"].id, items["white_arch"].id}
    assert set(_ids(search_catalog(db, org.id, zone="entrance"))) == {items["red_arch"].id}
    # singular/plural tolerant zone matching
    assert set(_ids(search_catalog(db, org.id, zone="tables"))) == {items["gold_stand"].id, items["centerpiece"].id}
    with_concepts = _ids(search_catalog(db, org.id, query="rose", include_concepts=True))
    assert items["concept"].id in with_concepts
    assert len(search_catalog(db, org.id, limit=2)) == 2
    assert len(search_catalog(db, org.id, limit=0)) == 1  # clamped to >= 1


def test_color_matching_uses_oklab_and_variants(db, catalog):
    org, items = catalog
    hits = search_catalog(db, org.id, color_hex="#b3001b")
    assert hits[0].item.id == items["red_arch"].id and hits[0].variant is None
    assert hits[0].color_distance == pytest.approx(0.0, abs=1e-9)
    white = next(h for h in hits if h.item.id == items["white_arch"].id)
    assert white.variant is not None and white.variant.name == "Deep red"
    assert white.variant_id == white.variant.id
    assert items["gold_stand"].id not in _ids(hits)
    blush = search_catalog(db, org.id, color_hex="#F4C2C2")
    assert blush[0].item.id == items["white_arch"].id and blush[0].variant.name == "Blush pink"
    with pytest.raises(ValueError):
        search_catalog(db, org.id, color_hex="not-a-color")


def test_color_words_in_query(db, catalog):
    org, items = catalog
    hits = search_catalog(db, org.id, query="putih")
    assert hits and hits[0].item.id == items["white_arch"].id


def test_hit_proxies_item_and_serialises_without_prices(db, catalog):
    org, items = catalog
    hit = search_catalog(db, org.id, query="rustic")[0]
    assert hit.id == items["centerpiece"].id and hit.name == "Rustic Centerpiece" and hit.category == "centerpiece"
    data = hit.to_dict()
    assert data["item_id"] == items["centerpiece"].id and data["variant_id"] is None
    assert "unit_price" not in data and "stock_qty" not in data
    with pytest.raises(AttributeError):
        _ = hit.no_such_attribute


def test_oklab_reference_values():
    white = hex_to_oklab("#FFFFFF")
    assert white[0] == pytest.approx(1.0, abs=1e-6)
    assert abs(white[1]) < 1e-4 and abs(white[2]) < 1e-4
    black = hex_to_oklab("#000")
    assert black == pytest.approx((0.0, 0.0, 0.0), abs=1e-9)
    red = hex_to_oklab("#FF0000")  # Ottosson's reference: (0.6280, 0.2249, 0.1258)
    assert red == pytest.approx((0.62796, 0.22486, 0.12585), abs=1e-3)
    assert oklab_distance("#FFFFFF", "#000000") == pytest.approx(1.0, abs=1e-4)
    assert oklab_distance("#FFFFFF", "nope") is None
    assert hex_to_oklab("#12345") is None


def test_oklab_matches_imaging_color_module_when_available():
    color = pytest.importorskip("app.imaging.color")
    import numpy as np

    if not all(hasattr(color, n) for n in ("rgb_to_oklab", "srgb_to_linear", "hex_to_rgb")):
        pytest.skip("app.imaging.color does not expose the expected helpers yet")
    for hex_value in ("#B3001B", "#D4AF37", "#9CAF88", "#808080"):
        mine = hex_to_oklab(hex_value)
        rgb = np.asarray(color.hex_to_rgb(hex_value), dtype=np.float64)
        rgb = rgb / 255.0 if rgb.max() > 1.0 else rgb
        candidates = [
            np.asarray(color.rgb_to_oklab(np.asarray(color.srgb_to_linear(rgb)))).reshape(-1)[:3],
            np.asarray(color.rgb_to_oklab(rgb)).reshape(-1)[:3],
        ]
        assert any(math.dist(mine, tuple(c)) < 1e-3 for c in candidates), hex_value
