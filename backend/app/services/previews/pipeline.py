"""The ``preview.generate`` job: render, verify, label and store the variations of a ``Generation``.

Steps (progress in brackets):

1. load the photo at the working size (draft: long side ``PREVIEW_SIZE``; final: ``min(2048, photo)``), the
   zone masks, the region, the camera and the catalog reference cut-outs (0.05);
2. prompts from the brief, polished by Gemini ``lite`` when available (0.1);
3. edit mask = selected zones ∪ region ∪ footprints of the catalog placements, slightly dilated; the edit
   provider is chosen by the registry (``gpu_http`` > ``diffusers_local`` > ``compositor``) and falls back to the
   next one when it fails (0.15 → 0.7);
4. per variation the structure check of §5.7 (``quality.structure``): on failure regenerate with a new seed
   and strength −0.1 up to ``STRUCTURE_MAX_RETRIES`` times, then paste the generated pixels back over the
   original only inside the feathered edit mask (0.7 → 0.85);
5. catalog fidelity in catalog mode: similarity of the output at each placement with the item cut-out;
6. label ("AI preview" / "AI preview · Inspiration"), XMP provenance, store labeled / clean / thumbnail and
   the ``GeneratedImage`` rows; ``Generation.timing = {queued_ms, run_ms, per_variation_ms, …}`` (0.9 → 1).

Cancellation is honoured between steps; errors fail the job with localized ``previews.*`` codes and are
mirrored on the generation (``status``, ``error``).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field, replace
from typing import Any

import cv2
import numpy as np
from sqlalchemy import select

from app.ai.base import CameraModel, EditRequest, EditResult, RefImage
from app.ai.edit.common import RETRY_SEED_STRIDE
from app.ai.edit.placement import Placement, placement_footprint, plan_placements, prepare_references, render_placement
from app.ai.edit.zones import SceneGeom
from app.ai.registry import list_providers, select_provider
from app.core.config import get_settings
from app.core.enums import JobStatus
from app.core.errors import AppError, NotFound, ProviderUnavailable
from app.core.i18n import t
from app.core.ids import new_id
from app.core.timeutil import ensure_utc, utcnow
from app.db.models.core import Organization
from app.db.models.preview import GeneratedImage, Generation
from app.db.models.venue import VenuePhoto, Zone
from app.imaging.io import decode_image
from app.imaging.masks import dilate, feather, load_mask
from app.jobs.queue import JobCancelled, JobContext, JobFailure, RetryableJobError
from app.services.previews.prompts import build_prompts, polish_prompts
from app.services.previews.references import load_reference_images
from app.services.previews.storing import provenance_record, store_preview_files
from app.storage import get_storage

log = logging.getLogger(__name__)

__all__ = ["EditRunner", "paste_back", "protected_mask", "run_generation", "working_size"]

MAX_SIDE_FINAL = 2048
STRENGTH_STEP = 0.1
MIN_STRENGTH = 0.3


# ---------------------------------------------------------------------------------------------
# inputs
# ---------------------------------------------------------------------------------------------
@dataclass
class Inputs:
    gen_id: str
    org_id: str
    photo_id: str
    scene_id: str | None
    mode: str
    quality: str
    variations: int
    seed: int
    image: np.ndarray
    camera: CameraModel
    zone_masks: dict[str, np.ndarray]
    zone_labels: dict[str, str]
    plan: dict[str, dict[str, Any]]
    brief: dict[str, Any]
    region_mask: np.ndarray | None
    region_instruction: str | None
    refs: list[RefImage]
    ref_specs: list[dict[str, Any]]
    org_settings: dict[str, Any] = field(default_factory=dict)
    queued_ms: float = 0.0


def working_size(width: int, height: int, quality: str) -> tuple[int, int]:
    """Edit resolution: draft → long side ``PREVIEW_SIZE``; final → ``min(2048, photo long side)`` (never upscaled)."""
    long_side = max(width, height)
    target = min(get_settings().PREVIEW_SIZE, long_side) if quality == "draft" else min(MAX_SIDE_FINAL, long_side)
    scale = target / float(long_side)
    return max(16, int(round(width * scale))), max(16, int(round(height * scale)))


def _load_inputs(db: Any, gen: Generation) -> Inputs:
    req = dict(gen.request or {})
    photo = db.get(VenuePhoto, gen.photo_id)
    if photo is None or photo.deleted_at is not None:
        raise JobFailure("previews.photo_unavailable")
    storage = get_storage()
    try:
        rgb = decode_image(storage.get(photo.image_key))
    except NotFound:
        raise JobFailure("previews.photo_file_missing") from None
    h0, w0 = rgb.shape[:2]
    quality = str(req.get("quality") or "draft")
    ww, wh = working_size(w0, h0, quality)
    image = rgb if (ww, wh) == (w0, h0) else cv2.resize(rgb, (ww, wh), interpolation=cv2.INTER_AREA)
    try:
        camera = CameraModel.from_dict(photo.camera, w0, h0).scaled_to(ww, wh)
    except ValueError:
        camera = CameraModel(width=ww, height=wh)
    plan = {str(k): v for k, v in (req.get("zone_plan") or {}).items() if isinstance(v, dict)}
    zones = db.scalars(select(Zone).where(Zone.photo_id == photo.id)).all()
    masks: dict[str, np.ndarray] = {}
    labels: dict[str, str] = {}
    for zone in zones:
        try:
            masks[zone.id] = load_mask(storage.get(zone.mask_key), (ww, wh))
            labels[zone.id] = zone.label
        except Exception:  # noqa: BLE001 - unreadable mask: only fatal for a selected zone
            if zone.id in plan:
                raise JobFailure("previews.zone_mask_missing", params={"zone_id": zone.id}) from None
            log.warning("skipping unreadable mask of zone %s", zone.id)
    plan = {zid: entry for zid, entry in plan.items() if zid in masks}
    region = req.get("region") if isinstance(req.get("region"), dict) else None
    region_mask = None
    instruction = None
    if region:
        instruction = str(region.get("instruction") or "") or None
        if region.get("mask_key"):
            try:
                region_mask = load_mask(storage.get(region["mask_key"]), (ww, wh))
            except NotFound:
                raise JobFailure("previews.region_mask_invalid") from None
        elif region.get("zone_id") and region["zone_id"] in masks:
            region_mask = masks[region["zone_id"]].copy()
        if region_mask is None or not region_mask.any():
            raise JobFailure("previews.region_empty")
    if not plan and region_mask is None:
        raise JobFailure("previews.no_target_zones")
    refs, owners = load_reference_images(list(req.get("references") or []))
    org = db.get(Organization, gen.org_id)
    queued_ms = max(0.0, (utcnow() - ensure_utc(gen.created_at)).total_seconds() * 1000.0) if gen.created_at else 0.0
    return Inputs(
        gen_id=gen.id, org_id=gen.org_id, photo_id=gen.photo_id, scene_id=gen.scene_id, mode=gen.mode,
        quality=quality, variations=max(1, min(4, int(req.get("variations") or 1))), seed=int(req.get("seed") or 0),
        image=np.ascontiguousarray(image), camera=camera, zone_masks=masks, zone_labels=labels, plan=plan,
        brief=dict(req.get("brief") or {}), region_mask=region_mask, region_instruction=instruction, refs=refs,
        ref_specs=owners, org_settings=dict(org.settings or {}) if org is not None else {}, queued_ms=queued_ms,
    )


# ---------------------------------------------------------------------------------------------
# editing with fallback
# ---------------------------------------------------------------------------------------------
class EditRunner:
    """Calls the selected edit provider and falls back to the next available one when it fails."""

    def __init__(self) -> None:
        selection = select_provider("edit")
        chain = [selection.provider] + [p for p in list_providers("edit", available_only=True)
                                        if p.name != selection.provider.name]
        self.chain = chain
        self.degraded = bool(selection.degraded)
        self.used: tuple[str, str] | None = None

    def run(self, req: EditRequest) -> list[EditResult]:
        errors: list[str] = []
        for index, provider in enumerate(self.chain):
            try:
                results = provider.edit(req)
                if len(results) < max(1, req.num_variations):
                    raise ProviderUnavailable("ai.gpu_bad_response", details={"reason": "too few images"})
                h, w = req.image.shape[:2]
                checked = []
                for r in results[: req.num_variations]:
                    img = np.asarray(r.image)
                    if img.ndim != 3 or img.shape[2] < 3 or img.dtype != np.uint8:
                        raise ValueError(f"{provider.name} returned an invalid image")
                    if img.shape[:2] != (h, w):
                        img = cv2.resize(img[..., :3], (w, h), interpolation=cv2.INTER_AREA)
                    checked.append(replace(r, image=np.ascontiguousarray(img[..., :3])))
                if index > 0:
                    self.degraded = True
                self.used = (provider.name, checked[0].model if checked else "")
                return checked
            except Exception as exc:  # noqa: BLE001 - try the next editor
                errors.append(f"{provider.name}: {type(exc).__name__}")
                log.warning("edit provider %s failed (%s); trying the next one", provider.name, type(exc).__name__,
                            exc_info=log.isEnabledFor(logging.DEBUG))
        raise ProviderUnavailable("previews.edit_unavailable", details={"errors": errors})


# ---------------------------------------------------------------------------------------------
# structure check helpers
# ---------------------------------------------------------------------------------------------
def protected_mask(edit_mask: np.ndarray) -> np.ndarray:
    """§5.7: ``NOT dilate(edit_mask, 2 % of the width)`` as uint8 0/255."""
    w = edit_mask.shape[1]
    grown = dilate(edit_mask, max(1, int(round(0.02 * w))))
    return np.where(grown > 0, np.uint8(0), np.uint8(255))


def paste_back(original: np.ndarray, generated: np.ndarray, edit_mask: np.ndarray) -> np.ndarray:
    """Generated pixels only inside the (slightly grown, feathered) edit mask, the original elsewhere."""
    long_side = max(edit_mask.shape)
    grown = dilate(edit_mask, max(1, int(round(0.004 * long_side))))
    alpha = feather(grown, max(1.0, 0.006 * long_side)) * (dilate(grown, max(1, int(round(0.006 * long_side)))) > 0)
    a = alpha[..., None]
    out = original.astype(np.float32) * (1.0 - a) + generated.astype(np.float32) * a
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)


def _quality_provider() -> Any:
    from app.ai.registry import get_provider

    return get_provider("quality")


def _similarity(quality: Any, a: np.ndarray, b: np.ndarray) -> tuple[float, str]:
    try:
        return float(quality.similarity(a, b)), quality.name
    except Exception:  # noqa: BLE001 - remote similarity failed: classic fallback
        from app.ai.quality.classic import similarity_score

        return similarity_score(a, b), "classic"


def catalog_fidelity(output: np.ndarray, placements: list[Placement], refs: list[RefImage],
                     specs: list[dict[str, Any]], quality: Any) -> dict[str, Any]:
    """Similarity (0..1) of the output at each object placement with the item cut-out; mean per item."""
    h, w = output.shape[:2]
    scores: dict[str, list[float]] = {}
    info: dict[str, dict[str, Any]] = {}
    method = None
    for p in placements:
        if p.kind != "object" or p.ref_index >= len(refs):
            continue
        ref = refs[p.ref_index]
        rendered = render_placement(ref.rgba, p)
        if rendered is None:
            continue
        patch, x0, y0 = rendered
        ph, pw = patch.shape[:2]
        xa, ya, xb, yb = max(0, x0), max(0, y0), min(w, x0 + pw), min(h, y0 + ph)
        if xb - xa < 4 or yb - ya < 4:
            continue
        sub = patch[ya - y0 : yb - y0, xa - x0 : xb - x0]
        visible = float((sub[..., 3] > 127).sum()) / max(1.0, float((patch[..., 3] > 127).sum()))
        if visible < 0.3:
            continue
        crop = np.dstack([output[ya:yb, xa:xb, :3], sub[..., 3]])
        score, method = _similarity(quality, crop, sub)
        key = ref.item_id or f"ref-{p.ref_index}"
        scores.setdefault(key, []).append(score)
        spec = specs[p.ref_index] if p.ref_index < len(specs) else {}
        info[key] = {"name": spec.get("name") or ref.name, "category": ref.category}
    items = [{"item_id": k, "name": info[k]["name"], "category": info[k]["category"], "score": round(float(np.mean(v)), 4)}
             for k, v in scores.items()]
    mean = round(float(np.mean([i["score"] for i in items])), 4) if items else None
    return {"items": items, "mean": mean, "method": method}


# ---------------------------------------------------------------------------------------------
# the job
# ---------------------------------------------------------------------------------------------
def _cleanup_previous_attempt(db: Any, gen: Generation) -> None:
    storage = get_storage()
    for image in db.scalars(select(GeneratedImage).where(GeneratedImage.generation_id == gen.id)).all():
        for key in (image.image_key, image.clean_key, image.thumb_key):
            if key:
                storage.delete(key)
        db.delete(image)


def _set_status(ctx: JobContext, gen_id: str, status: str, error: dict[str, Any] | None = None) -> None:
    try:
        with ctx.session() as db:
            gen = db.get(Generation, gen_id)
            if gen is None:
                return
            gen.status = status
            if error is not None:
                gen.error = error
    except Exception:  # noqa: BLE001 - never mask the original failure
        log.warning("cannot update generation %s status", gen_id, exc_info=True)


def run_generation(ctx: JobContext) -> dict[str, Any]:
    """Entry point of the ``preview.generate`` job handler."""
    gen_id = str(ctx.payload.get("generation_id") or "")
    started = time.perf_counter()
    with ctx.session() as db:
        gen = db.get(Generation, gen_id)
        if gen is None:
            raise JobFailure("previews.generation_not_found")
        if gen.status == JobStatus.cancelled.value:
            return {"generation_id": gen_id, "cancelled": True}
        _cleanup_previous_attempt(db, gen)
        gen.status = JobStatus.running.value
        gen.error = None
        gen.job_id = gen.job_id or ctx.job_id
    try:
        with ctx.session() as db:
            gen = db.get(Generation, gen_id)
            inputs = _load_inputs(db, gen)
        ctx.progress(0.05, "Preparing photo and zones")
        return _run(ctx, inputs, started)
    except JobCancelled:
        _set_status(ctx, gen_id, JobStatus.cancelled.value)
        raise
    except JobFailure as exc:
        _set_status(ctx, gen_id, JobStatus.failed.value, {"code": exc.code, "message": exc.message, "params": exc.params or None})
        raise
    except (AppError, RetryableJobError) as exc:
        code = exc.code
        transient = isinstance(exc, RetryableJobError) or exc.status >= 500 or exc.status == 429
        params = getattr(exc, "params", None) or None
        if transient and not ctx.is_last_attempt:
            _set_status(ctx, gen_id, JobStatus.queued.value)
        else:
            _set_status(ctx, gen_id, JobStatus.failed.value, {"code": code, "message": t(code, "en", **(params or {})),
                                                               "params": params})
        raise
    except Exception:
        if ctx.is_last_attempt:
            _set_status(ctx, gen_id, JobStatus.failed.value, {"code": "job.failed", "message": t("job.failed", "en"),
                                                               "params": None})
        else:
            _set_status(ctx, gen_id, JobStatus.queued.value)
        raise


def _run(ctx: JobContext, inp: Inputs, started: float) -> dict[str, Any]:
    settings = get_settings()
    t_prep = time.perf_counter()
    h, w = inp.image.shape[:2]
    refs = prepare_references(inp.refs)
    labels = dict(inp.zone_labels)
    masks = dict(inp.zone_masks)
    if inp.region_mask is not None:
        masks["region"] = inp.region_mask
        labels["region"] = "region"
    scene = SceneGeom.from_masks(w, h, inp.camera, masks, labels)
    targets = list(inp.plan)
    placements = plan_placements(refs, scene, targets, auto=inp.mode != "region_edit") if refs else []
    edit_union = np.zeros((h, w), np.uint8)
    for zid in targets:
        edit_union = np.maximum(edit_union, masks[zid])
    if inp.region_mask is not None:
        edit_union = np.maximum(edit_union, inp.region_mask)
    for p in placements:
        if p.kind == "object":
            edit_union = np.maximum(edit_union, placement_footprint(refs[p.ref_index].rgba, p, (h, w)))
    edit_mask = dilate(edit_union, max(1, int(round(0.004 * max(h, w)))))
    ctx.check_cancelled()
    ctx.progress(0.1, "Writing prompts")
    prompts = build_prompts(inp.brief, inp.plan, mode=inp.mode, reference_names=[r.name for r in refs],
                            instruction=inp.region_instruction)
    prompts = polish_prompts(prompts, org=inp.org_settings)
    req = EditRequest(
        image=inp.image, edit_mask=edit_mask, zone_masks=masks, zone_labels=labels, prompt=prompts["global_prompt"],
        negative_prompt=prompts["negative_prompt"], zone_prompts=prompts["zone_prompts"], references=refs,
        brief={**inp.brief, "zone_plan": inp.plan}, palette=[p["hex"] for p in inp.brief.get("palette") or []],
        seed=inp.seed, num_variations=inp.variations, mode=inp.mode, quality=inp.quality, camera=inp.camera,
        strength=0.85, region_instruction=inp.region_instruction,
    )
    prepare_ms = (time.perf_counter() - t_prep) * 1000.0
    ctx.check_cancelled()
    ctx.progress(0.15, "Rendering previews")
    runner = EditRunner()
    t_edit = time.perf_counter()
    results = runner.run(req)
    edit_ms = (time.perf_counter() - t_edit) * 1000.0
    ctx.check_cancelled()
    ctx.progress(0.7, "Checking structure")
    quality = _quality_provider()
    finals: list[tuple[EditResult, dict[str, Any], dict[str, Any]]] = []
    per_variation: list[float] = []
    t_quality = time.perf_counter()
    for i, result in enumerate(results):
        t_var = time.perf_counter()
        base_ms = float(result.meta.get("render_ms") or edit_ms / max(1, len(results)))
        final, structure = _verify(ctx, runner, quality, req, result, i, edit_mask, settings.STRUCTURE_MAX_RETRIES)
        fidelity: dict[str, Any] = {}
        if inp.mode == "catalog" and placements:
            fidelity = catalog_fidelity(final.image, placements, refs, inp.ref_specs, quality)
        finals.append((final, structure, fidelity))
        per_variation.append(round(base_ms + (time.perf_counter() - t_var) * 1000.0, 1))
        ctx.progress(0.7 + 0.15 * (i + 1) / len(results), "Checking structure")
    quality_ms = (time.perf_counter() - t_quality) * 1000.0
    ctx.check_cancelled()
    ctx.progress(0.9, "Saving previews")
    t_store = time.perf_counter()
    provider_name, model = runner.used or ("", "")
    kind = "region_edit" if inp.mode == "region_edit" else "preview"
    image_ids: list[str] = []
    stored: list[dict[str, Any]] = []
    for i, (final, structure, fidelity) in enumerate(finals):
        image_id = new_id()
        record = provenance_record(mode=inp.mode, provider=final.provider, model=final.model, generation_id=inp.gen_id,
                                   image_id=image_id, variation=i, seed=final.seed, degraded=runner.degraded)
        files = store_preview_files(inp.org_id, image_id, final.image, record)
        stored.append({"id": image_id, "variation": i, "seed": final.seed, "structure": structure,
                       "fidelity": fidelity, "record": record, **files})
        image_ids.append(image_id)
    store_ms = (time.perf_counter() - t_store) * 1000.0
    timing = {
        "queued_ms": round(inp.queued_ms, 1),
        "run_ms": round((time.perf_counter() - started) * 1000.0, 1),
        "per_variation_ms": per_variation,
        "prepare_ms": round(prepare_ms, 1),
        "edit_ms": round(edit_ms, 1),
        "quality_ms": round(quality_ms, 1),
        "store_ms": round(store_ms, 1),
        "working_size": [w, h],
    }
    with ctx.session() as db:
        gen = db.get(Generation, inp.gen_id)
        if gen is None:
            raise JobFailure("previews.generation_not_found")
        for item in stored:
            db.add(GeneratedImage(
                id=item["id"], generation_id=gen.id, org_id=inp.org_id, photo_id=inp.photo_id, scene_id=inp.scene_id,
                variation_index=item["variation"], seed=int(item["seed"]), kind=kind, image_key=item["image_key"],
                clean_key=item["clean_key"], thumb_key=item["thumb_key"], width=item["width"], height=item["height"],
                structure=item["structure"], fidelity=item["fidelity"], provenance=item["record"], label_applied=True,
            ))
        region_info = next((r.meta.get("region") for r, _, _ in finals if isinstance(r.meta.get("region"), dict)), None)
        request = dict(gen.request or {})
        request["prompts"] = prompts
        request["degraded"] = runner.degraded
        request["placements"] = [p.to_dict() for p in placements]
        if region_info and isinstance(request.get("region"), dict):
            request["region"] = {**request["region"], "action": region_info.get("action")}
        gen.request = request
        gen.provider = provider_name
        gen.model = model
        gen.timing = timing
        gen.status = JobStatus.succeeded.value
        gen.error = None
    ctx.progress(1.0, "Done")
    return {"generation_id": inp.gen_id, "image_ids": image_ids, "provider": provider_name, "model": model}


def _verify(ctx: JobContext, runner: EditRunner, quality: Any, req: EditRequest, result: EditResult, index: int,
            edit_mask: np.ndarray, max_retries: int) -> tuple[EditResult, dict[str, Any]]:
    """Structure check with regeneration (new seed, strength −0.1) and paste-back as the last resort."""
    original = req.image
    attempts = 1
    current = result
    while True:
        effective = edit_mask
        own = current.meta.get("edited_mask") if isinstance(current.meta, dict) else None
        if isinstance(own, np.ndarray) and own.shape[:2] == edit_mask.shape:
            effective = np.maximum(edit_mask, np.where(own > 0, np.uint8(255), np.uint8(0)))
        check = quality.structure(original, current.image, protected_mask(effective))
        if check.get("passed") or attempts > max_retries:
            break
        ctx.check_cancelled()
        attempts += 1
        seed = (int(current.seed) + RETRY_SEED_STRIDE) % (2**31)
        retry_req = replace(
            req, seed=seed, num_variations=1, strength=max(MIN_STRENGTH, req.strength - STRENGTH_STEP * (attempts - 1)),
            brief={**req.brief, "variation_index_offset": index},
        )
        log.info("variation %s failed the structure check (ssim=%s, edge_f1=%s); retry %s",
                 index, check.get("ssim"), check.get("edge_f1"), attempts)
        current = runner.run(retry_req)[0]
    structure = {**{k: check.get(k) for k in ("ssim", "edge_f1", "passed", "protected_fraction")},
                 "attempts": attempts, "pasted_back": False}
    if check.get("note"):
        structure["note"] = check["note"]
    if not check.get("passed"):
        pasted = paste_back(original, current.image, edit_mask)
        again = quality.structure(original, pasted, protected_mask(edit_mask))
        structure.update({k: again.get(k) for k in ("ssim", "edge_f1", "passed", "protected_fraction")})
        structure["pasted_back"] = True
        current = replace(current, image=pasted)
    return current, structure
