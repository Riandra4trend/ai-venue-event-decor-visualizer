"""CPU procedural decor renderer (``compositor`` edit provider): determinism, variation, confinement to the
edited mask, catalog cut-out fidelity, region-edit rules, labels/provenance and the CPU time budget."""

from __future__ import annotations

import time
from typing import Any

import cv2
import numpy as np
import pytest

from app.ai.base import EditRequest, RefImage
from app.ai.edit.common import (
    DecorPalette,
    apply_overrides,
    find_colors,
    labels_for_key,
    normalize_brief,
    parse_instruction,
    zone_match_rank,
)
from app.ai.edit.compositor.provider import CompositorEditProvider
from app.ai.edit.placement import plan_placements, prepare_references, render_placement
from app.ai.edit.zones import SceneGeom
from app.ai.quality.classic import similarity_score
from test_previews_support import RED_BRIEF, synth

TARGETS = ("aisle", "stage", "backdrop", "pelaminan", "table", "ceiling", "wall", "pillar", "chair")


def _request(width: int = 640, height: int = 480, *, seed: int = 11, n: int = 2, mode: str = "inspiration",
             targets: tuple[str, ...] = TARGETS, brief: dict[str, Any] | None = None, refs: list[RefImage] | None = None,
             variant: str = "ballroom", region: np.ndarray | None = None, instruction: str | None = None) -> tuple[EditRequest, dict]:
    rgb, masks, info = synth(width, height, 0, variant)
    brief = dict(brief or RED_BRIEF)
    nb = normalize_brief(brief)
    plan = {}
    edit = np.zeros(rgb.shape[:2], np.uint8)
    for label in targets:
        if label not in masks:
            continue
        elements: list[dict[str, Any]] = []
        best = 0
        for key, entry in nb["zones"].items():
            rank = zone_match_rank(key, label, None)
            if rank and rank >= best:
                elements = (elements if rank == best else []) + entry["elements"]
                best = rank
        plan[label] = {"key": label, "label": label, "elements": elements}
        edit = np.maximum(edit, masks[label])
    zone_masks = dict(masks)
    labels = {k: k for k in masks}
    if region is not None:
        zone_masks["region"] = region
        labels["region"] = "region"
        edit = np.maximum(edit, region)
    edit = cv2.dilate(edit, np.ones((5, 5), np.uint8))
    req = EditRequest(image=rgb, edit_mask=edit, zone_masks=zone_masks, zone_labels=labels,
                      brief={**brief, "zone_plan": plan}, seed=seed, num_variations=n, mode=mode, camera=info["camera"],
                      references=refs or [], region_instruction=instruction)
    return req, {"rgb": rgb, "masks": masks, "info": info}


def _item(kind: str, seed: int = 0, **kw: Any) -> RefImage:
    import synth as synth_module

    rgb, alpha, info = synth_module.synth_item(kind, 384, seed=seed, return_info=True)
    return RefImage(name=kind, rgba=np.dstack([rgb, alpha]), category=synth_module.ITEM_CATEGORY[kind],
                    real_size=info["real_size"], item_id=f"item-{kind}-{seed}", **kw)


@pytest.fixture(scope="module")
def provider() -> CompositorEditProvider:
    return CompositorEditProvider()


def test_provider_is_always_available(provider: CompositorEditProvider) -> None:
    from app.ai.registry import get_provider

    assert provider.is_available()[0] is True
    assert get_provider("edit").name == "compositor"  # no GPU server, no torch in tests


def test_rendering_is_deterministic(provider: CompositorEditProvider) -> None:
    req, _ = _request(seed=123, n=2)
    a = provider.edit(req)
    b = provider.edit(req)
    assert [r.seed for r in a] == [r.seed for r in b]
    for ra, rb in zip(a, b, strict=True):
        assert np.array_equal(ra.image, rb.image)
        assert np.array_equal(ra.meta["edited_mask"], rb.meta["edited_mask"])


def test_variations_differ_meaningfully(provider: CompositorEditProvider) -> None:
    req, data = _request(seed=5, n=4)
    results = provider.edit(req)
    assert len(results) == 4 and len({r.seed for r in results}) == 4
    edit = req.edit_mask > 0
    for i in range(4):
        for j in range(i + 1, 4):
            diff = np.abs(results[i].image.astype(int) - results[j].image.astype(int)).mean(axis=2)
            assert diff[edit].mean() > 6.0, (i, j)
    # every variation changed the photo substantially inside the selected zones
    for r in results:
        changed = np.abs(r.image.astype(int) - data["rgb"].astype(int)).max(axis=2) > 8
        assert changed[edit].mean() > 0.3


def test_changes_stay_inside_the_edited_mask(provider: CompositorEditProvider) -> None:
    req, data = _request(seed=9, n=2)
    for r in provider.edit(req):
        edited = r.meta["edited_mask"] > 0
        changed = (r.image != data["rgb"]).any(axis=2)
        assert not (changed & ~edited).any()  # bit-identical outside the reported mask
        allowed = (cv2.dilate(req.edit_mask, np.ones((7, 7), np.uint8)) > 0) | (r.meta["object_mask"] > 0)
        assert not (edited & ~allowed).any()  # only the zones plus drawn object footprints
        # structure-protected zones that were not selected stay untouched
        for label in ("window", "door"):
            if label in data["masks"]:
                untouched = (data["masks"][label] > 0) & ~(r.meta["object_mask"] > 0)
                assert not changed[untouched].any(), label


def test_untargeted_zones_and_empty_requests_leave_the_photo_unchanged(provider: CompositorEditProvider) -> None:
    req, data = _request(seed=1, n=1, targets=())
    result = provider.edit(req)[0]
    assert np.array_equal(result.image, data["rgb"]) and not result.meta["edited_mask"].any()


def test_geometry_scales_flower_stands_with_depth(provider: CompositorEditProvider) -> None:
    brief = {**RED_BRIEF, "zones": {"aisle": {"elements": [{"element": "flowers"}]}}}
    req, data = _request(seed=2, n=1, targets=("aisle",), brief=brief, mode="inspiration")
    obj = provider.edit(req)[0].meta["object_mask"] > 0
    n, _, stats, _ = cv2.connectedComponentsWithStats(obj.astype(np.uint8))
    comps = sorted((stats[i] for i in range(1, n) if stats[i][4] > 30), key=lambda s: s[1] + s[3])
    assert len(comps) >= 4
    near, far = comps[-1], comps[0]
    assert near[3] > 1.5 * far[3]  # nearer stands are taller in the image


def test_catalog_references_are_pasted_with_high_fidelity(provider: CompositorEditProvider) -> None:
    refs = [_item("arch", target_zone="aisle"), _item("flower_stand"), _item("flower_stand"), _item("centerpiece")]
    brief = {**RED_BRIEF, "zones": {"aisle": {"elements": []}, "tables": {"elements": []}}}
    req, data = _request(seed=3, n=1, mode="catalog", targets=("aisle", "table"), brief=brief, refs=refs)
    result = provider.edit(req)[0]
    rgb = result.image
    scene = SceneGeom.from_masks(rgb.shape[1], rgb.shape[0], req.camera, req.zone_masks, req.zone_labels)
    prepared = prepare_references(refs)
    placements = plan_placements(prepared, scene, set(req.brief["zone_plan"]))
    objects = [p for p in placements if p.kind == "object"]
    assert {p.category for p in objects} == {"arch", "flower_stand", "centerpiece"}
    assert [p.base_y for p in objects] == sorted(p.base_y for p in objects)  # far → near drawing order
    scores = []
    for p in objects:
        patch, x0, y0 = render_placement(prepared[p.ref_index].rgba, p)
        h, w = patch.shape[:2]
        xa, ya, xb, yb = max(0, x0), max(0, y0), min(rgb.shape[1], x0 + w), min(rgb.shape[0], y0 + h)
        sub = patch[ya - y0 : yb - y0, xa - x0 : xb - x0]
        crop = np.dstack([rgb[ya:yb, xa:xb], sub[..., 3]])
        scores.append(similarity_score(crop, sub))
    assert min(scores) >= 0.8, scores
    assert {pl["category"] for pl in result.meta["placements"]} >= {"arch", "flower_stand", "centerpiece"}


def test_explicit_photo_placement_is_honoured(provider: CompositorEditProvider) -> None:
    ref = _item("flower_stand", placement={"u": 0.25, "v": 0.9, "scale": 1.2, "rotation_deg": 0.0})
    req, data = _request(seed=4, n=1, mode="catalog", targets=("aisle",), refs=[ref],
                         brief={**RED_BRIEF, "zones": {"aisle": {"elements": []}}})
    result = provider.edit(req)[0]
    placement = result.meta["placements"][0]
    assert placement["explicit"] is True
    bx, by = placement["base"]
    assert abs(bx - 0.25 * 640) < 1 and abs(by - 0.9 * 480) < 1
    obj = result.meta["object_mask"] > 0
    assert obj[int(by) - 5, int(bx)]  # the stand's base sits on the requested floor point
    cam = req.camera
    expected = 1.2 * 1.567 * (by - cam.horizon_px) / cam.camera_height_m
    assert abs(placement["size"][1] - expected) / expected < 0.05  # real height through the camera model


def test_concept_and_material_references(provider: CompositorEditProvider) -> None:
    runner = _item("backdrop_panel")
    runner.category = "aisle_runner"  # material: its color dresses the aisle instead of being pasted
    req, data = _request(seed=6, n=1, mode="catalog", targets=("aisle",), refs=[runner],
                         brief={**RED_BRIEF, "zones": {"aisle": {"elements": [{"element": "aisle_runner"}]}}})
    result = provider.edit(req)[0]
    assert [p["kind"] for p in result.meta["placements"]] == ["material"]
    aisle = data["masks"]["aisle"] > 0
    inner = cv2.erode(aisle.astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
    mean = result.image[inner].mean(axis=0)
    assert mean[2] > mean[0]  # the navy panel color made the runner bluish


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("make the carpet white", "recolor"),
        ("jadikan karpet putih", "recolor"),
        ("ubah tirai jadi emas", "recolor"),
        ("add a red rose arch here", "arch"),
        ("tambahkan gapura bunga mawar merah di sini", "arch"),
        ("buat lengkungan bunga putih", "arch"),
        ("more flowers here", "flowers"),
        ("lebih banyak bunga", "flowers"),
        ("tambah bunga", "flowers"),
        ("remove the chair", "remove"),
        ("hapus kursi ini", "remove"),
        ("buang meja", "remove"),
        ("add white drapes", "drape"),
        ("tambahkan tirai putih", "drape"),
        ("tambahkan kain", "drape"),
        ("add fairy lights", "lights"),
        ("tambah lampu", "lights"),
        ("tambahkan standing bunga putih", "stand"),
    ],
)
def test_region_instruction_rules(text: str, kind: str) -> None:
    assert parse_instruction(text).kind == kind


def test_color_and_key_vocabulary() -> None:
    assert find_colors("make it #336699 and merah muda")[:2] == ["#336699", "#F2A7B8"]
    assert find_colors("jadikan karpet merah marun") == ["#7B1E2B"]
    assert labels_for_key("tables") == ("table",) and "backdrop" in labels_for_key("pelaminan")
    assert zone_match_rank("photo_booth", "other", "Photo Booth") == 3
    assert zone_match_rank("meja_tamu", "table", None) == 1
    brief = apply_overrides(normalize_brief({"palette": "bad", "zones": {"x": "y"}, "mood": "noon"}),
                            palette=["#123456", "#FFFFFF"], elements={"aisle": [{"element": "flowers"}]}, mood="day")
    assert [p["hex"] for p in brief["palette"]] == ["#123456", "#FFFFFF"] and brief["mood"] == "day"
    assert brief["zones"]["aisle"]["elements"][0]["element"] == "flowers"
    pals = {DecorPalette.build(normalize_brief(RED_BRIEF), s).fabric for s in range(4)}
    assert len(pals) >= 2  # variations dress fabric differently


@pytest.mark.parametrize(
    ("instruction", "region_fn", "check"),
    [
        ("make the carpet white", lambda m: m["carpet"] & _rect(0, 330, 300, 480), "lighter"),
        ("tambahkan gapura bunga mawar merah di sini", lambda m: _rect(250, 170, 430, 330), "changed"),
        ("more flowers here", lambda m: _rect(260, 190, 380, 260), "changed"),
        ("hapus meja ini", lambda m: (m["table"] | m["chair"]) & _rect(100, 220, 300, 400), "changed"),
        ("tambah lampu", lambda m: m["ceiling"] & _rect(150, 0, 500, 100), "changed"),
    ],
)
def test_region_edits_stay_inside_the_region(provider: CompositorEditProvider, instruction: str, region_fn: Any,
                                             check: str) -> None:
    rgb, masks, _ = synth(640, 480, 0)
    region = region_fn(masks).astype(np.uint8)
    req, data = _request(seed=8, n=1, mode="region_edit", targets=(), region=region, instruction=instruction)
    result = provider.edit(req)[0]
    changed = (result.image != data["rgb"]).any(axis=2)
    grown = cv2.dilate(region, np.ones((19, 19), np.uint8)) > 0
    assert changed.any() and not (changed & ~grown).any()
    inside = region > 0
    if check == "lighter":
        assert result.image[inside].mean() > data["rgb"][inside].mean() + 40
        assert result.meta["region"]["action"] == "recolor"


def test_region_arch_prefers_a_matching_catalog_arch(provider: CompositorEditProvider) -> None:
    region = _rect(240, 150, 440, 340)
    arch = _item("arch")
    req, data = _request(seed=8, n=1, mode="region_edit", targets=(), region=region,
                         instruction="add a red rose arch here", refs=[arch])
    result = provider.edit(req)[0]
    assert result.meta["region"]["item_id"] == arch.item_id
    req2, _ = _request(seed=8, n=1, mode="region_edit", targets=(), region=region,
                       instruction="add a blue arch here", refs=[arch])
    assert "item_id" not in provider.edit(req2)[0].meta["region"]  # no blue arch in the catalog → procedural


def _rect(x0: int, y0: int, x1: int, y1: int) -> np.ndarray:
    m = np.zeros((480, 640), np.uint8)
    m[y0:y1, x0:x1] = 255
    return m


def test_garden_venue_renders(provider: CompositorEditProvider) -> None:
    req, data = _request(seed=12, n=1, variant="garden", targets=("aisle", "table", "backdrop", "stage"))
    result = provider.edit(req)[0]
    assert (result.image != data["rgb"]).any(axis=2).mean() > 0.05


def test_inspiration_label_and_provenance_are_present(tmp_path: Any) -> None:
    from app.imaging.label import read_provenance
    from app.services.previews.storing import provenance_record, store_preview_files
    from app.storage import get_storage

    rgb, _, _ = synth(640, 480, 0)
    for mode, label in (("inspiration", "AI preview · Inspiration"), ("catalog", "AI preview")):
        record = provenance_record(mode=mode, provider="compositor", model="procedural-decor-v1", generation_id="g1",
                                   image_id=f"img{mode}", seed=3)
        files = store_preview_files("org1", f"img{mode}", rgb, record)
        data = get_storage().get(files["image_key"])
        prov = read_provenance(data)
        assert prov["label"] == label and prov["mode"] == mode and prov["provider"] == "compositor"
        assert prov["digital_source_type"].endswith("trainedAlgorithmicMedia")
        from app.imaging.io import decode_image

        labeled = decode_image(data).astype(int)
        clean = decode_image(get_storage().get(files["clean_key"])).astype(int)
        corner = np.abs(labeled[-40:, -260:] - clean[-40:, -260:]).mean()
        rest = np.abs(labeled[:-60, :-300] - clean[:-60, :-300]).mean()
        assert corner > 10 * max(rest, 0.2)  # the badge is burned into the bottom-right corner only
        assert read_provenance(get_storage().get(files["thumb_key"]))["label"] == label


@pytest.mark.slow
def test_four_variations_at_1024_px_fit_the_cpu_budget(provider: CompositorEditProvider) -> None:
    req, _ = _request(1024, 768, seed=21, n=4)
    provider.edit(_request(640, 480, seed=1, n=1)[0])  # warm the sprite caches like a running worker
    started = time.perf_counter()
    results = provider.edit(req)
    elapsed = time.perf_counter() - started
    assert len(results) == 4 and results[0].image.shape == (768, 1024, 3)
    assert elapsed <= 20.0, elapsed
