"""B8 bill of materials (ARCHITECTURE §5.4, DV-FR-60/62): every quantity rule, measurements and their
defaults, warnings, stock, overrides, manual lines, finalize, permissions and cross-organization access."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import API, orm_scene
from test_quotes_support import (
    approve,
    create_bom,
    line_of,
    make_brief,
    make_item,
    make_variant,
    make_world,
    make_zone,
    place,
    set_measurements,
)

from app.db.models import BillOfMaterials, Organization


def _bom(client: Any, actor: Any, event_id: str, scene_id: str | None = None, **headers: str) -> dict[str, Any]:
    response = create_bom(client, actor, event_id, scene_id, **headers)
    assert response.status_code == 201, response.text
    return response.json()


def _settings(db: Any, org_id: str, **values: Any) -> None:
    org = db.get(Organization, org_id)
    org.settings = {**dict(org.settings or {}), **values}


# ---------------------------------------------------------------------------------------------
# tables, chairs, guests
# ---------------------------------------------------------------------------------------------
def test_per_table_300_guests_10_seats_gives_30_tables(client, db, owner):
    w = make_world(db, owner.org_id, guest_count=300)
    centerpiece = make_item(db, owner.org_id, "Centerpiece Mawar", rule="per_table", category="centerpiece",
                            price=350_000)
    place(db, w.scene, centerpiece, photo=w.photos["aisle"])  # one sample on the photo; the rule decides
    db.commit()

    bom = _bom(client, owner, w.event.id)
    assert bom["status"] == "draft" and bom["scene_id"] == w.scene.id
    assert bom["inputs"]["tables"] == 30 and bom["inputs"]["tables_source"] == "guests"
    assert bom["inputs"]["seats_per_table"] == 10 and bom["inputs"]["guest_count"] == 300
    line = line_of(bom, "Centerpiece Mawar")
    assert line["quantity"] == 30 and line["computed_quantity"] == 30
    assert line["quantity_rule"] == "per_table" and line["unit"] == "pcs"
    assert line["unit_price"] == 350_000 and line["line_total"] == 30 * 350_000
    assert line["basis"]["inputs"]["tables"] == 30 and line["basis"]["inputs"]["per_table"] == 1
    assert line["basis"]["formula"]["en"] == "30 tables × 1 per table = 30 pcs"
    assert line["basis"]["formula"]["id"] == "30 meja × 1 per meja = 30 pcs"
    assert bom["subtotal"] == 30 * 350_000 and bom["line_count"] == 1


def test_tables_round_up_and_per_table_parameter(client, db, owner):
    w = make_world(db, owner.org_id, guest_count=301)
    linen = make_item(db, owner.org_id, "Taplak Satin", rule="per_table", params={"per_table": 2},
                      category="table_linen", price=50_000)
    place(db, w.scene, linen, photo=w.photos["aisle"])
    db.commit()
    bom = _bom(client, owner, w.event.id)
    assert bom["inputs"]["tables"] == 31
    assert line_of(bom, "Taplak Satin")["quantity"] == 62


def test_layout_table_count_and_override(client, db, owner):
    w = make_world(db, owner.org_id, guest_count=300, layout={"source": "prd2", "table_count": 28, "tables": []})
    item = make_item(db, owner.org_id, "Centerpiece", rule="per_table", price=100_000)
    place(db, w.scene, item, photo=w.photos["aisle"])
    db.commit()
    bom = _bom(client, owner, w.event.id)
    assert bom["inputs"]["tables"] == 28 and bom["inputs"]["tables_source"] == "layout"
    assert line_of(bom, "Centerpiece")["quantity"] == 28

    w.event.table_count_override = 25  # the override wins over the PRD 2 layout
    db.commit()
    bom = _bom(client, owner, w.event.id)
    assert bom["inputs"]["tables"] == 25 and bom["inputs"]["tables_source"] == "override"
    assert line_of(bom, "Centerpiece")["quantity"] == 25

    w.event.table_count_override = None
    w.event.layout = {"source": "prd2", "tables": [{"id": f"T{i}", "seats": 10} for i in range(33)]}
    db.commit()
    bom = _bom(client, owner, w.event.id)
    assert bom["inputs"]["tables"] == 33 and bom["inputs"]["tables_source"] == "layout"


def test_chairs_with_org_buffer(client, db, owner):
    w = make_world(db, owner.org_id, guest_count=300)
    cover = make_item(db, owner.org_id, "Sarung Kursi", rule="per_chair", category="chair_cover", price=15_000)
    sash = make_item(db, owner.org_id, "Pita Kursi", rule="per_chair", params={"per_chair": 2}, price=5_000)
    for item in (cover, sash):
        place(db, w.scene, item, photo=w.photos["aisle"])
    db.commit()
    bom = _bom(client, owner, w.event.id)
    assert bom["inputs"]["chairs"] == 315 and bom["inputs"]["chair_buffer_pct"] == 5  # 300 · 1.05, not 316
    assert line_of(bom, "Sarung Kursi")["quantity"] == 315
    assert line_of(bom, "Pita Kursi")["quantity"] == 630
    assert "315 chairs (300 guests + 5% buffer)" in line_of(bom, "Sarung Kursi")["basis"]["formula"]["en"]

    _settings(db, owner.org_id, chair_buffer_pct=10)
    db.commit()
    bom = _bom(client, owner, w.event.id)
    assert bom["inputs"]["chairs"] == 330
    assert line_of(bom, "Sarung Kursi")["quantity"] == 330


def test_per_guest_per_event_and_rounding_to_whole_units(client, db, owner):
    w = make_world(db, owner.org_id, guest_count=7)
    favor = make_item(db, owner.org_id, "Souvenir", rule="per_guest", params={"per_guest": 0.3}, price=10_000)
    ribbon = make_item(db, owner.org_id, "Pita Satin", rule="per_guest", params={"per_guest": 0.3}, unit="m",
                       price=3_000)
    gate = make_item(db, owner.org_id, "Gerbang Janur", rule="per_event", params={"qty": 2}, price=1_000_000)
    sign = make_item(db, owner.org_id, "Papan Nama", rule="per_event", price=250_000)
    for item in (favor, ribbon, gate, sign):
        place(db, w.scene, item, photo=w.photos["pelaminan"])
    db.commit()
    bom = _bom(client, owner, w.event.id)
    line = line_of(bom, "Souvenir")
    assert line["quantity"] == 3  # 7 · 0.3 = 2.1 → whole pieces
    assert "(rounded up to whole units)" in line["basis"]["formula"]["en"]
    assert line_of(bom, "Pita Satin")["quantity"] == 2.1  # meters are not rounded to units
    assert line_of(bom, "Gerbang Janur")["quantity"] == 2
    assert line_of(bom, "Papan Nama")["quantity"] == 1

    w.event.guest_count = 300
    db.commit()
    favor.quantity_params = {"per_guest": 0.5}
    db.commit()
    assert line_of(_bom(client, owner, w.event.id), "Souvenir")["quantity"] == 150


# ---------------------------------------------------------------------------------------------
# measured rules (DV-FR-62)
# ---------------------------------------------------------------------------------------------
def test_aisle_runner_from_scene_measurement_rounds_to_half_meter(client, db, owner):
    w = make_world(db, owner.org_id)
    runner = make_item(db, owner.org_id, "Karpet Aisle Putih", rule="per_meter_aisle", unit="m",
                       category="aisle_runner", price=75_333)
    runner_short = make_item(db, owner.org_id, "Karpet Merah", rule="per_meter_aisle", unit="m",
                             params={"allowance_m": 0.5}, category="aisle_runner", price=50_000)
    place(db, w.scene, runner, photo=w.photos["aisle"])
    place(db, w.scene, runner_short, photo=w.photos["aisle"])
    set_measurements(w.scene, aisle_length_m=12.3)
    db.commit()
    bom = _bom(client, owner, w.event.id)
    assert bom["inputs"]["aisle_length_m"] == 12.3 and bom["inputs"]["aisle_length_source"] == "scene"
    line = line_of(bom, "Karpet Aisle Putih")
    assert line["quantity"] == 13.5  # ceil_0.5(12.3 + 1.0 = 13.3)
    assert line["line_total"] == 1_016_996  # 13.5 · 75 333 = 1 016 995.5 → half up
    assert line["basis"]["formula"]["en"] == "Aisle 12.3 m + 1 m allowance, rounded up to 0.5 m = 13.5 m"
    assert line["basis"]["formula"]["id"] == "Aisle 12,3 m + cadangan 1 m, dibulatkan ke atas per 0,5 m = 13,5 m"
    assert line_of(bom, "Karpet Merah")["quantity"] == 13.0  # 12.8 → 13.0
    assert not [x for x in bom["warnings"] if x["code"] == "bom.warning.aisle_default"]


def test_aisle_length_from_the_longest_aisle_zone(client, db, owner):
    w = make_world(db, owner.org_id)
    runner = make_item(db, owner.org_id, "Runner", rule="per_meter_aisle", unit="m", price=10_000)
    place(db, w.scene, runner, photo=w.photos["aisle"])
    make_zone(db, w.photos["aisle"], "aisle", size={"length_m": 9.0, "confidence": 0.8})
    make_zone(db, w.photos["pelaminan"], "aisle", size={"length_m": 15.2, "confidence": 0.7})
    db.commit()
    bom = _bom(client, owner, w.event.id)
    assert bom["inputs"]["aisle_length_m"] == 15.2 and bom["inputs"]["aisle_length_source"] == "zone"
    assert line_of(bom, "Runner")["quantity"] == 16.5


def test_aisle_zone_depth_and_low_confidence_warning(client, db, owner):
    w = make_world(db, owner.org_id)
    runner = make_item(db, owner.org_id, "Runner", rule="per_meter_aisle", unit="m", price=10_000)
    place(db, w.scene, runner, photo=w.photos["aisle"])
    make_zone(db, w.photos["aisle"], "aisle", size={"depth_m": 10.0, "confidence": 0.2})
    db.commit()
    bom = _bom(client, owner, w.event.id, **{"Accept-Language": "en"})
    assert bom["inputs"]["aisle_length_m"] == 10.0 and line_of(bom, "Runner")["quantity"] == 11.0
    warning = next(x for x in bom["warnings"] if x["code"] == "bom.warning.low_confidence")
    assert warning["message"].startswith("The aisle length (10 m) was estimated")
    assert warning["params"] == {"measurement": "aisle_length", "value": 10.0, "unit": "m"}


def test_aisle_default_is_used_and_said_so(client, db, owner):
    w = make_world(db, owner.org_id)
    runner = make_item(db, owner.org_id, "Runner", rule="per_meter_aisle", unit="m", price=10_000)
    place(db, w.scene, runner, photo=w.photos["aisle"])
    db.commit()
    bom = _bom(client, owner, w.event.id, **{"Accept-Language": "en"})
    assert bom["inputs"]["aisle_length_source"] == "default" and bom["inputs"]["aisle_length_m"] == 12.0
    assert line_of(bom, "Runner")["quantity"] == 13.0
    warning = next(x for x in bom["warnings"] if x["code"] == "bom.warning.aisle_default")
    assert "default aisle length of 12 m" in warning["message"]
    bom_id = bom["id"]
    indonesian = client.get(f"{API}/boms/{bom_id}", headers={**owner.headers, "Accept-Language": "id"}).json()
    warning = next(x for x in indonesian["warnings"] if x["code"] == "bom.warning.aisle_default")
    assert "panjang aisle bawaan 12 m" in warning["message"]


@pytest.mark.parametrize(
    ("setup", "expected_area", "source", "quantity"),
    [
        ({"measure": 100.0}, 100.0, "scene", 160.0),
        ({"measure": 101.3}, 101.3, "scene", 162.5),  # 162.08 → 162.5
        ({"zone": 250.0}, 250.0, "zone", 400.0),
        ({"dims": {"floor_area_m2": 300.0}}, 300.0, "venue", 480.0),
        ({"dims": {"width_m": 20.0, "length_m": 30.0}}, 600.0, "venue", 960.0),
        ({}, 450.0, "guests", 720.0),  # 300 guests · 1.5 m²
    ],
)
def test_ceiling_drape_from_area_times_factor(client, db, owner, setup, expected_area, source, quantity):
    w = make_world(db, owner.org_id, dims=setup.get("dims"))
    drape = make_item(db, owner.org_id, "Draperi Plafon", rule="per_m2_ceiling", unit="m", category="ceiling_drape",
                      price=40_000)
    place(db, w.scene, drape, photo=w.photos["aisle"])
    if "measure" in setup:
        set_measurements(w.scene, ceiling_area_m2=setup["measure"])
    if "zone" in setup:
        make_zone(db, w.photos["aisle"], "ceiling", size={"area_m2": setup["zone"], "confidence": 0.5})
    db.commit()
    bom = _bom(client, owner, w.event.id)
    assert bom["inputs"]["ceiling_area_m2"] == expected_area and bom["inputs"]["ceiling_area_source"] == source
    assert line_of(bom, "Draperi Plafon")["quantity"] == quantity
    codes = {x["code"] for x in bom["warnings"]}
    assert ("bom.warning.ceiling_estimated" in codes) == (source == "guests")


def test_ceiling_default_and_custom_factor(client, db, owner):
    w = make_world(db, owner.org_id, guest_count=0)
    drape = make_item(db, owner.org_id, "Draperi", rule="per_m2_ceiling", unit="m", params={"factor_m_per_m2": 2},
                      price=40_000)
    place(db, w.scene, drape, photo=w.photos["aisle"])
    db.commit()
    bom = _bom(client, owner, w.event.id)
    assert bom["inputs"]["ceiling_area_source"] == "default" and bom["inputs"]["ceiling_area_m2"] == 100.0
    assert line_of(bom, "Draperi")["quantity"] == 200.0
    assert "bom.warning.ceiling_default" in {x["code"] for x in bom["warnings"]}


def test_stems_times_density_from_the_brief(client, db, owner):
    w = make_world(db, owner.org_id)
    stems = make_item(db, owner.org_id, "Mawar Merah", rule="per_arrangement_stems", unit="stem", category="florals",
                      params={"size": "M"}, price=12_000)
    place(db, w.scene, stems, photo=w.photos["pelaminan"], uv=(0.3, 0.7))
    place(db, w.scene, stems, photo=w.photos["pelaminan"], uv=(0.7, 0.7))
    make_brief(db, owner.org_id, w.scene, {"flowers": [{"type": "rose", "density": "high"},
                                                        {"type": "baby_breath", "density": "low"}]})
    db.commit()
    bom = _bom(client, owner, w.event.id)
    assert bom["inputs"]["density"] == "high" and bom["inputs"]["density_source"] == "brief"
    line = line_of(bom, "Mawar Merah")
    assert line["quantity"] == 84  # 2 arrangements × 30 stems × 1.4
    assert line["unit"] == "stem" and line["line_total"] == 84 * 12_000
    assert line["basis"]["inputs"]["arrangements_source"] == "placements"
    assert "2 arrangements (placed) × 30 stems (size M) × high density (1.4)" in line["basis"]["formula"]["en"]
    assert "kepadatan tinggi" in line["basis"]["formula"]["id"]

    set_measurements(w.scene, density="low")  # an explicit scene density wins over the brief
    db.commit()
    bom = _bom(client, owner, w.event.id)
    assert bom["inputs"]["density_source"] == "scene"
    assert line_of(bom, "Mawar Merah")["quantity"] == 42


def test_stems_sizes_links_tables_and_explicit_arrangements(client, db, owner):
    w = make_world(db, owner.org_id)
    centerpiece = make_item(db, owner.org_id, "Centerpiece", rule="per_table", price=100_000)
    place(db, w.scene, centerpiece, photo=w.photos["aisle"])
    linked = make_item(db, owner.org_id, "Krisan Putih", rule="per_arrangement_stems", unit="stem",
                       params={"size": "S", "linked_item_id": centerpiece.id}, price=5_000)
    large = make_item(db, owner.org_id, "Hydrangea", rule="per_arrangement_stems", unit="stem",
                      params={"size": "L"}, price=20_000)
    per_table = make_item(db, owner.org_id, "Baby Breath", rule="per_arrangement_stems", unit="stem",
                          params={"per": "table"}, price=3_000)
    explicit = make_item(db, owner.org_id, "Anggrek", rule="per_arrangement_stems", unit="stem",
                         params={"arrangements": 5, "stems_per_arrangement": 12}, price=25_000)
    place(db, w.scene, large, photo=w.photos["pelaminan"])
    make_brief(db, owner.org_id, w.scene, {"catalog_matches": [
        {"item_id": linked.id, "zone": "tables"},
        {"item_id": per_table.id, "zone": "pelaminan"},
        {"item_id": explicit.id, "zone": "entrance"},
    ]})
    db.commit()
    bom = _bom(client, owner, w.event.id)
    assert line_of(bom, "Krisan Putih")["quantity"] == 450  # 30 centerpieces × 15
    assert line_of(bom, "Krisan Putih")["basis"]["inputs"]["arrangements_source"] == "linked"
    assert line_of(bom, "Hydrangea")["quantity"] == 60  # 1 placed × 60 (L) × 1.0
    assert line_of(bom, "Baby Breath")["quantity"] == 900  # 30 tables × 30
    assert line_of(bom, "Baby Breath")["basis"]["inputs"]["arrangements_source"] == "tables"
    assert line_of(bom, "Anggrek")["quantity"] == 60  # 5 × 12


# ---------------------------------------------------------------------------------------------
# placements, brief references, warnings
# ---------------------------------------------------------------------------------------------
def test_per_placement_grouped_by_item_variant_and_area(client, db, owner):
    w = make_world(db, owner.org_id)
    arch = make_item(db, owner.org_id, "Red Rose Arch", price=2_500_000)
    white = make_variant(db, arch, "Putih", price=2_750_000)
    stand = make_item(db, owner.org_id, "Standing Bunga", category="flower_stand", price=400_000)
    place(db, w.scene, arch, photo=w.photos["aisle"], uv=(0.2, 0.8))
    place(db, w.scene, arch, photo=w.photos["aisle"], uv=(0.8, 0.8))
    place(db, w.scene, arch, photo=w.photos["aisle"], variant=white)
    place(db, w.scene, stand, photo=w.photos["aisle"], quantity=3)
    place(db, w.scene, stand, photo=w.photos["pelaminan"], quantity=2)
    db.commit()
    bom = _bom(client, owner, w.event.id, **{"Accept-Language": "en"})
    red = line_of(bom, "Red Rose Arch")
    assert red["quantity"] == 2 and red["area_label"] == "aisle" and red["area_name"] == "Aisle"
    assert len(red["basis"]["placement_ids"]) == 2
    assert red["basis"]["formula"]["en"] == "Placed 2× in the design = 2 pcs"
    variant_line = line_of(bom, "Red Rose Arch (Putih)")
    assert variant_line["quantity"] == 1 and variant_line["unit_price"] == 2_750_000
    assert variant_line["variant_id"] == white.id
    stands = [line for line in bom["lines"] if line["description"] == "Standing Bunga"]
    assert sorted((s["area_label"], s["quantity"]) for s in stands) == [("aisle", 3), ("pelaminan", 2)]
    warning = next(x for x in bom["warnings"] if x["code"] == "bom.warning.multiple_views")
    assert warning["item_id"] == stand.id and "2 different views" in warning["message"]
    assert [a["area_label"] for a in bom["areas"]] == ["aisle", "pelaminan"]
    assert bom["areas"][0]["subtotal"] == 2 * 2_500_000 + 2_750_000 + 3 * 400_000


def test_design_references_that_are_not_placed(client, db, owner):
    w = make_world(db, owner.org_id)
    gate = make_item(db, owner.org_id, "Gerbang Bunga", category="gate", price=3_000_000)
    lamp = make_item(db, owner.org_id, "Lampu Gantung", category="chandelier", price=800_000)
    centerpiece = make_item(db, owner.org_id, "Centerpiece", rule="per_table", price=100_000)
    drape = make_item(db, owner.org_id, "Draperi", rule="per_m2_ceiling", unit="m", price=40_000)
    placed = make_item(db, owner.org_id, "Arch", price=1_000_000)
    place(db, w.scene, placed, photo=w.photos["aisle"])
    data = dict(w.scene.data)
    data["elements"] = {"ceiling": [{"element": "ceiling_drapery", "params": {}, "catalog_item_ids": [drape.id]}]}
    w.scene.data = data
    set_measurements(w.scene, ceiling_area_m2=50)
    make_brief(db, owner.org_id, w.scene, {
        "zones": {"entrance": {"elements": [{"element": "entrance_gate", "params": {}, "catalog_item_ids": [gate.id]}]}},
        "catalog_matches": [
            {"item_id": gate.id, "zone": "entrance", "quantity_hint": 2},
            {"item_id": lamp.id, "zone": "ceiling"},
            {"item_id": centerpiece.id, "zone": "tables", "quantity_hint": 3},
            {"item_id": placed.id, "zone": "aisle", "quantity_hint": 9},
        ],
    })
    db.commit()
    bom = _bom(client, owner, w.event.id)
    assert line_of(bom, "Gerbang Bunga")["quantity"] == 2  # hint merged from the catalog match
    assert line_of(bom, "Gerbang Bunga")["area_label"] == "entrance"
    assert line_of(bom, "Lampu Gantung")["quantity"] == 1 and line_of(bom, "Lampu Gantung")["basis"]["source"] == "catalog_match"
    assert line_of(bom, "Centerpiece")["quantity"] == 30  # the rule wins over the hint
    assert line_of(bom, "Draperi")["quantity"] == 80.0 and line_of(bom, "Draperi")["area_label"] == "ceiling"
    assert line_of(bom, "Draperi")["basis"]["source"] == "scene_element"
    assert line_of(bom, "Arch")["quantity"] == 1  # placed items are never duplicated by brief matches


def test_concept_archived_zero_price_and_missing_items(client, db, owner, other_org):
    w = make_world(db, owner.org_id)
    concept = make_item(db, owner.org_id, "Konsep Inspirasi", is_concept=True)
    archived = make_item(db, owner.org_id, "Arch Lama", status="archived")
    free = make_item(db, owner.org_id, "Bonus Lilin", price=0)
    deleted = make_item(db, owner.org_id, "Item Dihapus")
    from app.core.timeutil import utcnow

    deleted.deleted_at = utcnow()
    foreign = make_item(db, other_org.org_id, "Rahasia Kompetitor")
    for item in (concept, archived, free, deleted, foreign):
        place(db, w.scene, item, photo=w.photos["aisle"])
    db.commit()
    bom = _bom(client, owner, w.event.id, **{"Accept-Language": "en"})
    assert sorted(line["description"] for line in bom["lines"]) == ["Arch Lama", "Bonus Lilin"]
    by_code = {x["code"]: x for x in bom["warnings"]}
    assert "concept item" in by_code["bom.warning.concept_excluded"]["message"]
    assert by_code["bom.warning.item_archived"]["item_id"] == archived.id
    assert by_code["bom.warning.zero_price"]["item_id"] == free.id
    unavailable = [x for x in bom["warnings"] if x["code"] == "bom.warning.item_unavailable"]
    assert {x["item_id"] for x in unavailable} == {deleted.id, foreign.id}
    assert all("Rahasia" not in x["message"] for x in unavailable)  # never leak another org's names


def test_stock_warnings_use_variant_stock_and_pool_totals(client, db, owner):
    w = make_world(db, owner.org_id)
    centerpiece = make_item(db, owner.org_id, "Centerpiece", rule="per_table", stock=20, price=100_000)
    vase = make_item(db, owner.org_id, "Vas", rule="per_table", stock=20, price=50_000)
    gold = make_variant(db, vase, "Emas", stock=50)
    stand = make_item(db, owner.org_id, "Standing", stock=3, price=300_000)
    place(db, w.scene, centerpiece, photo=w.photos["aisle"])
    place(db, w.scene, vase, photo=w.photos["aisle"], variant=gold)
    place(db, w.scene, stand, photo=w.photos["aisle"], quantity=2)
    place(db, w.scene, stand, photo=w.photos["pelaminan"], quantity=2)
    db.commit()
    bom = _bom(client, owner, w.event.id, **{"Accept-Language": "en"})
    cp = line_of(bom, "Centerpiece")
    assert cp["stock_qty_snapshot"] == 20 and cp["stock_warning"] is True
    gold_line = line_of(bom, "Vas (Emas)")
    assert gold_line["stock_qty_snapshot"] == 50 and gold_line["stock_warning"] is False
    assert all(line["stock_warning"] for line in bom["lines"] if line["description"] == "Standing")  # 4 > 3
    short = {x["item_id"]: x for x in bom["warnings"] if x["code"] == "bom.warning.stock_short"}
    assert set(short) == {centerpiece.id, stand.id}
    assert short[centerpiece.id]["message"] == "\"Centerpiece\": 30 needed but only 20 in stock."
    assert bom["stock_warning_count"] == 3


def test_empty_option_and_zero_guests(client, db, owner):
    w = make_world(db, owner.org_id, guest_count=0)
    db.commit()
    bom = _bom(client, owner, w.event.id)
    assert bom["lines"] == [] and bom["subtotal"] == 0
    assert [x["code"] for x in bom["warnings"]] == ["bom.warning.empty"]
    item = make_item(db, owner.org_id, "Centerpiece", rule="per_table", price=100_000)
    place(db, w.scene, item, photo=w.photos["aisle"])
    db.commit()
    bom = _bom(client, owner, w.event.id)
    assert line_of(bom, "Centerpiece")["quantity"] == 0
    assert "bom.warning.no_guests" in {x["code"] for x in bom["warnings"]}


def test_bom_records_scene_version_and_revision(client, db, owner):
    w = make_world(db, owner.org_id)
    w.scene.current_version_number = 4
    w.scene.revision = 9
    db.commit()
    bom = _bom(client, owner, w.event.id)
    assert bom["scene_version_number"] == 4 and bom["inputs"]["scene_revision"] == 9
    assert bom["scene_label"] == "A"


# ---------------------------------------------------------------------------------------------
# overrides, manual lines, finalize
# ---------------------------------------------------------------------------------------------
@pytest.fixture
def priced_bom(client, db, owner):
    w = make_world(db, owner.org_id)
    centerpiece = make_item(db, owner.org_id, "Centerpiece", rule="per_table", stock=29, price=100_000)
    place(db, w.scene, centerpiece, photo=w.photos["aisle"])
    db.commit()
    return w, _bom(client, owner, w.event.id)


def test_override_quantity_requires_reason_and_recomputes(client, db, owner, priced_bom):
    _w, bom = priced_bom
    line = line_of(bom, "Centerpiece")
    assert line["stock_warning"] is True
    url = f"{API}/boms/{bom['id']}/lines/{line['id']}"
    assert client.patch(url, json={"quantity": 28}, headers=owner.headers).status_code == 422
    assert client.patch(url, json={"quantity": 28, "override_reason": "  "}, headers=owner.headers).status_code == 422
    assert client.patch(url, json={"quantity": -1, "override_reason": "x"}, headers=owner.headers).status_code == 422
    response = client.patch(url, json={"quantity": 28, "override_reason": "2 tables share the stage"},
                            headers=owner.headers)
    assert response.status_code == 200, response.text
    updated = line_of(response.json(), "Centerpiece")
    assert updated["quantity"] == 28 and updated["computed_quantity"] == 30 and updated["is_overridden"]
    assert updated["override_reason"] == "2 tables share the stage" and updated["line_total"] == 2_800_000
    assert updated["stock_warning"] is False
    assert "bom.warning.stock_short" not in {x["code"] for x in response.json()["warnings"]}
    reset = client.patch(url, json={"quantity": 30, "override_reason": "back"}, headers=owner.headers).json()
    assert line_of(reset, "Centerpiece")["override_reason"] is None
    assert line_of(reset, "Centerpiece")["is_overridden"] is False

    from app.db.models import AuditLog

    db.expire_all()
    actions = [a.action for a in db.query(AuditLog).filter(AuditLog.entity_id == line["id"]).all()]
    assert actions.count("bom.line_override") == 2


def test_manual_lines(client, db, owner, priced_bom):
    _w, bom = priced_bom
    url = f"{API}/boms/{bom['id']}/lines"
    payload = {"description": "Transport & bongkar muat", "unit": "set", "quantity": 1.5, "unit_price": 1_000_001,
               "area_label": "Logistik"}
    response = client.post(url, json=payload, headers=owner.headers)
    assert response.status_code == 201, response.text
    manual = line_of(response.json(), "Transport & bongkar muat")
    assert manual["is_manual"] and manual["quantity"] == 1.5 and manual["line_total"] == 1_500_002  # 1 500 001.5 ↑
    assert manual["area_name"] == "Logistik" and manual["quantity_rule"] is None
    assert response.json()["subtotal"] == 3_000_000 + 1_500_002
    for bad in ({**payload, "unit_price": -1}, {**payload, "unit": "kg"}, {**payload, "quantity": 0},
                {**payload, "description": ""}, {**payload, "extra": 1}):
        assert client.post(url, json=bad, headers=owner.headers).status_code == 422
    computed = line_of(bom, "Centerpiece")
    response = client.delete(f"{url}/{computed['id']}", headers=owner.headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "bom.line_not_manual"
    response = client.delete(f"{url}/{manual['id']}", headers=owner.headers)
    assert response.status_code == 200 and response.json()["line_count"] == 1
    assert client.delete(f"{url}/{manual['id']}", headers=owner.headers).status_code == 404


def test_finalize_makes_the_bom_immutable(client, owner, priced_bom):
    _w, bom = priced_bom
    line = line_of(bom, "Centerpiece")
    response = client.post(f"{API}/boms/{bom['id']}/finalize", headers=owner.headers)
    assert response.status_code == 200 and response.json()["status"] == "final"
    assert client.post(f"{API}/boms/{bom['id']}/finalize", headers=owner.headers).json()["status"] == "final"
    attempts = [
        client.patch(f"{API}/boms/{bom['id']}/lines/{line['id']}", json={"quantity": 1, "override_reason": "x"},
                     headers=owner.headers),
        client.post(f"{API}/boms/{bom['id']}/lines", json={"description": "x", "quantity": 1, "unit_price": 1},
                    headers=owner.headers),
        client.delete(f"{API}/boms/{bom['id']}/lines/{line['id']}", headers=owner.headers),
    ]
    for response in attempts:
        assert response.status_code == 409 and response.json()["error"]["code"] == "bom.final"


# ---------------------------------------------------------------------------------------------
# option selection, listing, permissions, cross-organization access
# ---------------------------------------------------------------------------------------------
def test_requires_an_approved_or_explicit_option(client, db, owner, other_org):
    w = make_world(db, owner.org_id, approved=False)
    other_event = make_world(db, owner.org_id).event
    foreign = make_world(db, other_org.org_id)
    db.commit()
    response = create_bom(client, owner, w.event.id)
    assert response.status_code == 409 and response.json()["error"]["code"] == "bom.no_approved_scene"
    assert create_bom(client, owner, w.event.id, w.scene.id).status_code == 201
    response = create_bom(client, owner, other_event.id, w.scene.id)
    assert response.status_code == 422 and response.json()["error"]["code"] == "bom.scene_not_in_event"
    response = create_bom(client, owner, w.event.id, foreign.scene.id)
    assert response.status_code == 404 and response.json()["error"]["code"] == "scene.not_found"

    w.scene.status = "approved"  # approved status without event.approved_scene_id is accepted too
    db.commit()
    assert create_bom(client, owner, w.event.id).status_code == 201


def test_deleted_scene_or_event(client, db, owner):
    from app.core.timeutil import utcnow

    w = make_world(db, owner.org_id)
    db.commit()
    bom = _bom(client, owner, w.event.id)
    w.scene.deleted_at = utcnow()
    db.commit()
    assert create_bom(client, owner, w.event.id).status_code == 409  # approved option deleted
    assert client.get(f"{API}/boms/{bom['id']}", headers=owner.headers).status_code == 200
    w.event.deleted_at = utcnow()
    db.commit()
    assert client.get(f"{API}/boms/{bom['id']}", headers=owner.headers).status_code == 404
    assert client.get(f"{API}/events/{w.event.id}/boms", headers=owner.headers).status_code == 404


def test_list_boms_newest_first(client, db, owner):
    w = make_world(db, owner.org_id)
    item = make_item(db, owner.org_id, "Centerpiece", rule="per_table", price=100_000)
    place(db, w.scene, item, photo=w.photos["aisle"])
    db.commit()
    first = _bom(client, owner, w.event.id)
    option_b = orm_scene(db, w.event, label="B", name="Option B")
    db.commit()
    second = _bom(client, owner, w.event.id, option_b.id)
    body = client.get(f"{API}/events/{w.event.id}/boms", headers=owner.headers).json()
    assert body["total"] == 2 and [b["id"] for b in body["items"]] == [second["id"], first["id"]]
    assert body["items"][1]["subtotal"] == 3_000_000 and body["items"][1]["line_count"] == 1
    assert body["items"][0]["scene_label"] == "B" and body["items"][0]["line_count"] == 0
    page = client.get(f"{API}/events/{w.event.id}/boms?limit=1&offset=1", headers=owner.headers).json()
    assert [b["id"] for b in page["items"]] == [first["id"]]


@pytest.mark.parametrize(("role", "can_write", "can_read"), [
    ("designer", True, True), ("sales", True, True), ("crew", False, False),
])
def test_role_matrix(client, db, owner, make_member, role, can_write, can_read):
    w = make_world(db, owner.org_id)
    db.commit()
    member = make_member(role)
    bom = _bom(client, owner, w.event.id)
    response = create_bom(client, member, w.event.id)
    assert response.status_code == (201 if can_write else 403)
    if not can_write:
        assert response.json()["error"]["code"] == "auth.forbidden"
    assert client.get(f"{API}/boms/{bom['id']}", headers=member.headers).status_code == (200 if can_read else 403)
    assert client.get(f"{API}/events/{w.event.id}/boms", headers=member.headers).status_code == (
        200 if can_read else 403)
    finalize = client.post(f"{API}/boms/{bom['id']}/finalize", headers=member.headers)
    assert finalize.status_code == (200 if can_write else 403)


def test_cross_org_access_is_404(client, db, owner, other_org):
    w = make_world(db, owner.org_id)
    item = make_item(db, owner.org_id, "Centerpiece", rule="per_table", price=100_000)
    place(db, w.scene, item, photo=w.photos["aisle"])
    db.commit()
    bom = _bom(client, owner, w.event.id)
    line_id = bom["lines"][0]["id"]
    checks = [
        client.get(f"{API}/boms/{bom['id']}", headers=other_org.headers),
        client.post(f"{API}/boms/{bom['id']}/finalize", headers=other_org.headers),
        client.patch(f"{API}/boms/{bom['id']}/lines/{line_id}", json={"quantity": 1, "override_reason": "x"},
                     headers=other_org.headers),
        client.post(f"{API}/boms/{bom['id']}/lines", json={"description": "x", "quantity": 1, "unit_price": 1},
                    headers=other_org.headers),
    ]
    for response in checks:
        assert response.status_code == 404 and response.json()["error"]["code"] == "bom.not_found"
    for response in (create_bom(client, other_org, w.event.id),
                     client.get(f"{API}/events/{w.event.id}/boms", headers=other_org.headers)):
        assert response.status_code == 404 and response.json()["error"]["code"] == "event.not_found"
    unknown_line = client.patch(f"{API}/boms/{bom['id']}/lines/nope", json={"quantity": 1, "override_reason": "x"},
                                headers=owner.headers)
    assert unknown_line.status_code == 404 and unknown_line.json()["error"]["code"] == "bom.line_not_found"


def test_bom_rows_are_scoped_to_the_organization(db, client, owner):
    w = make_world(db, owner.org_id)
    db.commit()
    bom = _bom(client, owner, w.event.id)
    db.expire_all()
    row = db.get(BillOfMaterials, bom["id"])
    assert row.org_id == owner.org_id and row.created_by == owner.user_id and row.event_id == w.event.id


# ---------------------------------------------------------------------------------------------
# unit level
# ---------------------------------------------------------------------------------------------
def test_brief_density_picks_the_densest_flower():
    from app.services.quotes.bom import brief_density

    assert brief_density({}) is None
    assert brief_density({"flowers": [{"density": "low"}, {"density": "medium"}]}) == "medium"
    assert brief_density({"flowers": [{"density": "HIGH"}, "x", {"density": "weird"}]}) == "high"


def test_money_helpers():
    from app.services.quotes.money import ceil_to_step, format_idr, format_number, round2

    assert format_idr(12_500_000) == "Rp 12.500.000" and format_idr(0) == "Rp 0" and format_idr(-1500) == "-Rp 1.500"
    assert format_number(1260.5, "id") == "1.260,5" and format_number(1260.5, "en") == "1,260.5"
    assert format_number(30.0, "en") == "30"
    assert float(ceil_to_step(13.3)) == 13.5 and float(ceil_to_step(13.0)) == 13.0 and float(ceil_to_step(0)) == 0
    assert round2(2.675) == 2.68 and round2(0.125) == 0.13


def test_area_keys_and_names():
    from app.services.quotes.labels import area_key, area_name

    assert area_key("Meja tamu") == area_key("tables") == area_key("guest_tables") == "guest_tables"
    assert area_key(None) == "general" and area_key("Pelaminan") == "pelaminan"
    assert area_name("aisle", "id") == "Aisle (jalur pengantin)" and area_name("tables", "en") == "Guest tables"
    assert area_name("Pelaminan Utama", "en") == "Pelaminan Utama" and area_name(None, "id") == "Umum"


def test_bom_survives_a_brief_without_structure(client, db, owner):
    w = make_world(db, owner.org_id)
    make_brief(db, owner.org_id, w.scene, {"zones": {"aisle": "nonsense"}, "catalog_matches": [1, {"item_id": 5}],
                                            "flowers": "x"})
    data = dict(w.scene.data)
    data["elements"] = {"aisle": "nope", "stage": [{"catalog_item_ids": [None, 7, "missing-id"]}]}
    w.scene.data = data
    approve(db, w.event, w.scene)
    db.commit()
    bom = _bom(client, owner, w.event.id)
    assert bom["lines"] == []
    assert {x["code"] for x in bom["warnings"]} == {"bom.warning.item_unavailable", "bom.warning.empty"}


def test_item_name_of_reads_current_and_legacy_display_names() -> None:
    from app.services.quotes.bom import item_name_of

    assert item_name_of("Red Rose Arch (Merah)", "v1") == "Red Rose Arch"
    assert item_name_of("Arch (large)", None) == "Arch (large)"
    assert item_name_of("Vas \u2014 Emas", "v2") == "Vas"
