"""In-process diffusers edit provider (``diffusers_local``, priority 50) for hosts with a CUDA GPU.

Available only when ``torch`` and ``diffusers`` import, CUDA is present and the GPU has enough memory
(≥ 12 GB; models that need more are loaded with CPU offload). Without torch (the default install)
:meth:`is_available` returns ``(False, "torch is not installed")`` cleanly and nothing heavy is imported.

Pipelines (diffusers 0.40) are loaded lazily, once, after :func:`enforce_commercial_license`:

* ``QwenImageEditPlusPipeline`` (``Qwen/Qwen-Image-Edit-2511``) — called with ``image=[photo, *refs]``,
  ``prompt``, ``negative_prompt``, ``true_cfg_scale``, ``num_inference_steps``, ``height``/``width``,
  ``generator``;
* ``Flux2KleinPipeline`` (``black-forest-labs/FLUX.2-klein-4B``) — ``image=[photo, *refs]``, ``prompt``,
  ``guidance_scale``, ``num_inference_steps``, ``height``/``width``, ``generator`` (no negative prompt).

Outputs are resized to the working size; the structure check / paste-back of the pipeline keeps the
venue outside the edit mask intact.
"""

from __future__ import annotations

import importlib.util
import logging
import threading
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app.ai.base import EditProvider, EditRequest, EditResult
from app.ai.edit.common import VARIATION_SEED_STRIDE
from app.ai.edit.gpu_http import FLUX, QWEN, assemble_prompt, choose_model, sampler_params
from app.ai.edit.placement import crop_to_alpha
from app.ai.licenses import commercial_status, enforce_commercial_license
from app.ai.registry import register_provider
from app.core.config import get_settings

log = logging.getLogger(__name__)

__all__ = ["DiffusersLocalEditProvider", "REPOS"]

REPOS: dict[str, str] = {QWEN: "Qwen/Qwen-Image-Edit-2511", FLUX: "black-forest-labs/FLUX.2-klein-4B"}
#: GPU memory (GB) to keep the whole pipeline on the GPU; below it the pipeline uses CPU offload.
FULL_VRAM_GB: dict[str, float] = {QWEN: 40.0, FLUX: 16.0}
MIN_VRAM_GB = 12.0
_MAX_REFS = 3


def _module_present(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


class DiffusersLocalEditProvider(EditProvider):
    name = "diffusers_local"
    priority = 50
    models = [QWEN, FLUX]

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pipes: dict[str, Any] = {}
        self._status: tuple[bool, str] | None = None

    # --- availability --------------------------------------------------------------------------
    def _gpu_status(self) -> tuple[bool, str, float]:
        if not _module_present("torch"):
            return False, "torch is not installed", 0.0
        if not _module_present("diffusers"):
            return False, "diffusers is not installed", 0.0
        try:
            import torch  # noqa: PLC0415 - optional heavy dependency

            if not torch.cuda.is_available():
                return False, "CUDA is not available", 0.0
            props = torch.cuda.get_device_properties(0)
            vram = float(props.total_memory) / 1e9
        except Exception as exc:  # noqa: BLE001 - broken CUDA installs must not break selection
            return False, f"torch/CUDA error: {type(exc).__name__}", 0.0
        if vram < MIN_VRAM_GB:
            return False, f"not enough GPU memory ({vram:.0f} GB < {MIN_VRAM_GB:.0f} GB)", vram
        return True, f"{props.name} ({vram:.0f} GB)", vram

    def is_available(self) -> tuple[bool, str]:
        if self._status is None:
            ok, reason, _ = self._gpu_status()
            self._status = (ok, reason)
        ok, reason = self._status
        if not ok:
            return ok, reason
        if not any(commercial_status(m)[0] for m in self.models):
            return False, commercial_status(self.models[0])[1]
        return ok, reason

    # --- pipelines -----------------------------------------------------------------------------
    def _pipeline(self, model: str) -> Any:
        enforce_commercial_license(model)
        with self._lock:
            if model in self._pipes:
                return self._pipes[model]
            import torch  # noqa: PLC0415
            import diffusers  # noqa: PLC0415

            cls = diffusers.QwenImageEditPlusPipeline if model == QWEN else diffusers.Flux2KleinPipeline
            cache_dir = Path(get_settings().MODELS_DIR) / "huggingface"
            log.info("loading %s from %s", model, REPOS[model])
            pipe = cls.from_pretrained(REPOS[model], torch_dtype=torch.bfloat16, cache_dir=str(cache_dir))
            _, _, vram = self._gpu_status()
            if vram >= FULL_VRAM_GB.get(model, 24.0):
                pipe.to("cuda")
            else:
                pipe.enable_model_cpu_offload()
            self._pipes[model] = pipe
            return pipe

    # --- editing -------------------------------------------------------------------------------
    def edit(self, req: EditRequest) -> list[EditResult]:
        import torch  # noqa: PLC0415
        from PIL import Image  # noqa: PLC0415

        from app.services.privacy import with_people_negative  # noqa: PLC0415

        image = np.ascontiguousarray(np.asarray(req.image)[..., :3])
        h, w = image.shape[:2]
        model = choose_model(req)
        pipe = self._pipeline(model)
        params = sampler_params(model, req.quality or "draft")
        # diffusers needs multiples of 16; keep the working aspect ratio
        gw, gh = max(256, (w // 16) * 16), max(256, (h // 16) * 16)
        photo = Image.fromarray(cv2.resize(image, (gw, gh), interpolation=cv2.INTER_AREA))
        refs = []
        for ref in (req.references or [])[:_MAX_REFS]:
            if ref.rgba is None:
                continue
            rgba = crop_to_alpha(np.asarray(ref.rgba))
            a = rgba[..., 3:4].astype(np.float32) / 255.0
            on_white = (rgba[..., :3].astype(np.float32) * a + 255.0 * (1 - a)).astype(np.uint8)
            refs.append(Image.fromarray(on_white))
        prompt = assemble_prompt(req)
        n = max(1, min(4, int(req.num_variations or 1)))
        results: list[EditResult] = []
        for i in range(n):
            seed = (int(req.seed) + i * VARIATION_SEED_STRIDE) % (2**31)
            generator = torch.Generator(device="cuda").manual_seed(seed)
            kwargs: dict[str, Any] = {
                "image": [photo, *refs],
                "prompt": prompt,
                "height": gh,
                "width": gw,
                "num_inference_steps": params["steps"],
                "generator": generator,
            }
            if model == QWEN:
                kwargs["negative_prompt"] = with_people_negative(req.negative_prompt)
                kwargs["true_cfg_scale"] = params["guidance"]
            else:
                kwargs["guidance_scale"] = params["guidance"]
            out = pipe(**kwargs).images[0]
            arr = np.asarray(out.convert("RGB"))
            if arr.shape[:2] != (h, w):
                arr = cv2.resize(arr, (w, h), interpolation=cv2.INTER_CUBIC)
            results.append(EditResult(image=np.ascontiguousarray(arr), seed=seed, provider=self.name, model=model,
                                      meta={**self.result_meta(), "steps": params["steps"]}))
        return results


register_provider(DiffusersLocalEditProvider)
