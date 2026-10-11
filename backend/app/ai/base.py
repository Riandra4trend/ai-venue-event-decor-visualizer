"""Shared AI data types and provider base classes (ARCHITECTURE §2.9).

Every AI capability is a *provider kind* with a CPU fallback. A provider class declares ``kind``,
``name``, ``priority`` (remote GPU ``gpu_http`` 100 > local heavy 50 > CPU classical 10) and the model
ids it uses (``models``, looked up in :mod:`app.ai.licenses`), implements ``is_available()`` and the
kind's method, and registers itself with :func:`app.ai.registry.register_provider`::

    from app.ai.base import PrivacyProvider, Detection
    from app.ai.registry import register_provider

    @register_provider
    class MyDetector(PrivacyProvider):
        name = "my_detector"
        priority = 10
        models = ["opencv"]

        def is_available(self) -> tuple[bool, str]:
            return True, "ok"

        def detect(self, image):
            return [Detection("face", (10, 10, 40, 40), 0.9)]

``is_available`` must be cheap and must not raise (the registry also guards against exceptions).
Provider instances are created once and shared between threads; keep per-call state local.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from typing import Any, ClassVar

import numpy as np

__all__ = [
    "PROVIDER_KINDS",
    "CameraModel",
    "CutoutProvider",
    "DepthProvider",
    "DepthResult",
    "Detection",
    "EditProvider",
    "EditRequest",
    "EditResult",
    "Model3DProvider",
    "PrivacyProvider",
    "Provider",
    "QualityProvider",
    "RefImage",
    "SegmentationProvider",
    "UpscaleProvider",
    "ZoneMask",
]

#: Provider kinds with a matching ``AI_<KIND>`` setting.
PROVIDER_KINDS: tuple[str, ...] = (
    "segmentation",
    "depth",
    "edit",
    "upscale",
    "privacy",
    "cutout",
    "model3d",
    "quality",
)


# ---------------------------------------------------------------------------------------------
# data types
# ---------------------------------------------------------------------------------------------
@dataclass
class ZoneMask:
    """A segmented region. ``mask`` is uint8 ``HxW`` with values 0/255 (same size as the image)."""

    label: str
    mask: np.ndarray
    confidence: float
    source: str
    display_name: str | None = None


@dataclass
class CameraModel:
    """Single-view ground-plane camera (see :mod:`app.imaging.geometry`).

    Pinhole camera, principal point at the image centre, level except for ``roll_deg``; image ``y`` points
    down; the horizon is the row ``horizon_v · height``; the camera is ``camera_height_m`` above the floor.
    ``focal_px = max(width, height) · f35_mm / 36``.

    ``source``: ``"exif" | "default" | "user" | "model"`` (§4.5).
    """

    width: int
    height: int
    f35_mm: float = 26.0
    horizon_v: float = 0.5
    camera_height_m: float = 1.5
    roll_deg: float = 0.0
    calibrated: bool = False
    source: str = "default"

    def __post_init__(self) -> None:
        self.width = int(self.width)
        self.height = int(self.height)
        if self.width <= 0 or self.height <= 0:
            raise ValueError(f"camera size must be positive, got {self.width}x{self.height}")
        for name in ("f35_mm", "horizon_v", "camera_height_m", "roll_deg"):
            value = float(getattr(self, name))
            if not math.isfinite(value):
                raise ValueError(f"{name} must be finite")
            setattr(self, name, value)
        if not 1.0 <= self.f35_mm <= 2000.0:
            raise ValueError(f"f35_mm out of range (1..2000): {self.f35_mm}")
        if not -1.0 <= self.horizon_v <= 2.0:
            raise ValueError(f"horizon_v out of range (-1..2): {self.horizon_v}")
        if not 0.01 <= self.camera_height_m <= 1000.0:
            raise ValueError(f"camera_height_m out of range (0.01..1000): {self.camera_height_m}")
        if not -90.0 <= self.roll_deg <= 90.0:
            raise ValueError(f"roll_deg out of range (-90..90): {self.roll_deg}")
        self.calibrated = bool(self.calibrated)
        self.source = str(self.source or "default")

    # --- derived quantities ---------------------------------------------------------------------
    @property
    def focal_px(self) -> float:
        """Focal length in pixels: ``max(width, height) · f35_mm / 36``."""
        return max(self.width, self.height) * self.f35_mm / 36.0

    @property
    def cx(self) -> float:
        return self.width / 2.0

    @property
    def cy(self) -> float:
        return self.height / 2.0

    @property
    def horizon_px(self) -> float:
        """Horizon row ``v_h = horizon_v · height`` (pixels)."""
        return self.horizon_v * self.height

    # --- conversions ----------------------------------------------------------------------------
    def replace(self, **changes: Any) -> CameraModel:
        """Copy with some fields changed (validated)."""
        return replace(self, **changes)

    def scaled_to(self, width: int, height: int) -> CameraModel:
        """Same camera for a resized copy of the image (``f35_mm`` and ``horizon_v`` are size-invariant).

        :raises ValueError: when the aspect ratio differs by more than 2 % (not a pure resize).
        """
        width, height = int(width), int(height)
        if width <= 0 or height <= 0:
            raise ValueError("size must be positive")
        if (width, height) == (self.width, self.height):
            return self
        if abs(width / height - self.width / self.height) > 0.02 * (self.width / self.height):
            raise ValueError(
                f"aspect ratio of {width}x{height} differs from the camera image {self.width}x{self.height}"
            )
        return replace(self, width=width, height=height)

    def to_dict(self) -> dict[str, Any]:
        """JSON shape of ``VenuePhoto.camera`` (§4.5) — without width/height (stored on the photo)."""
        return {
            "f35_mm": round(self.f35_mm, 3),
            "horizon_v": round(self.horizon_v, 5),
            "camera_height_m": round(self.camera_height_m, 4),
            "roll_deg": round(self.roll_deg, 3),
            "calibrated": self.calibrated,
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None, width: int, height: int) -> CameraModel:
        """Build from a stored §4.5 dict, tolerating missing or invalid values (defaults are used)."""
        data = data if isinstance(data, dict) else {}
        defaults = cls(width=width, height=height)
        values: dict[str, Any] = {}
        for name in ("f35_mm", "horizon_v", "camera_height_m", "roll_deg"):
            raw = data.get(name)
            try:
                candidate = float(raw) if raw is not None else None
            except (TypeError, ValueError):
                candidate = None
            if candidate is not None and math.isfinite(candidate):
                values[name] = candidate
        cam = defaults
        for name, value in values.items():
            try:
                cam = replace(cam, **{name: value})
            except ValueError:
                continue
        return replace(cam, calibrated=bool(data.get("calibrated", False)), source=str(data.get("source") or "default"))


@dataclass
class DepthResult:
    """``depth``: float32 ``HxW`` (meters if ``metric`` else relative; larger = farther)."""

    depth: np.ndarray
    metric: bool
    camera: CameraModel


@dataclass
class Detection:
    """A detected face/person. ``box`` = ``(x, y, w, h)`` in pixels of the analysed image."""

    kind: str  # 'face' | 'person'
    box: tuple[int, int, int, int]
    score: float

    def to_dict(self, width: int | None = None, height: int | None = None) -> dict[str, Any]:
        """``{kind, box, score}``; with ``width``/``height`` the box is normalized to 0..1."""
        x, y, w, h = (int(v) for v in self.box)
        if width and height:
            box: list[float] = [
                round(x / width, 5),
                round(y / height, 5),
                round(w / width, 5),
                round(h / height, 5),
            ]
        else:
            box = [x, y, w, h]
        return {"kind": self.kind, "box": box, "score": round(float(self.score), 4)}


@dataclass
class RefImage:
    """A reference image for catalog-mode editing (a cut-out of a catalog item)."""

    name: str
    rgba: np.ndarray
    category: str
    real_size: dict[str, Any] | None = None
    item_id: str | None = None
    variant_id: str | None = None
    target_zone: str | None = None
    placement: dict[str, Any] | None = None  # {u, v, scale, rotation_deg} if placed on the photo


@dataclass
class EditRequest:
    """Input of ``edit`` providers (see ARCHITECTURE §2.9)."""

    image: np.ndarray  # RGB uint8
    edit_mask: np.ndarray  # uint8 0/255, union of editable regions
    zone_masks: dict[str, np.ndarray] = field(default_factory=dict)  # zone_id -> mask
    zone_labels: dict[str, str] = field(default_factory=dict)  # zone_id -> label
    prompt: str = ""
    negative_prompt: str = ""
    zone_prompts: dict[str, str] = field(default_factory=dict)  # zone_id -> prompt
    references: list[RefImage] = field(default_factory=list)
    brief: dict[str, Any] = field(default_factory=dict)
    palette: list[str] = field(default_factory=list)
    seed: int = 0
    num_variations: int = 1
    mode: str = "catalog"
    quality: str = "draft"  # 'draft' | 'final'
    camera: CameraModel | None = None
    strength: float = 0.85
    region_instruction: str | None = None


@dataclass
class EditResult:
    """One generated variation (RGB uint8, same size as the input image)."""

    image: np.ndarray
    seed: int
    provider: str
    model: str
    meta: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------------------------
# provider base classes
# ---------------------------------------------------------------------------------------------
#: Per-context (thread / request / job) "selected as a degraded fallback" flags, keyed by provider
#: instance id. Provider instances are shared process-wide singletons, so the flag must not live on the
#: instance itself: two threads selecting the same instance with different configurations would
#: otherwise overwrite each other's flag.
_DEGRADED: ContextVar[dict[int, bool] | None] = ContextVar("ai_provider_degraded", default=None)


class Provider(ABC):
    """Base class of every AI provider. Subclasses set the class attributes and implement the kind API."""

    kind: ClassVar[str]
    name: ClassVar[str]
    priority: ClassVar[int]
    models: ClassVar[list[str]] = []

    @property
    def degraded(self) -> bool:
        """True when the registry selected this provider (in the current thread/context) as the fallback
        for an unavailable, explicitly configured provider. Callers add ``degraded: true`` to result
        metadata (see :meth:`result_meta`)."""
        state = _DEGRADED.get()
        return bool(state.get(id(self), False)) if state else False

    @degraded.setter
    def degraded(self, value: bool) -> None:
        state = dict(_DEGRADED.get() or {})
        if value:
            state[id(self)] = True
        else:
            state.pop(id(self), None)
        _DEGRADED.set(state)

    @abstractmethod
    def is_available(self) -> tuple[bool, str]:
        """``(ok, reason)`` — cheap, never raises (e.g. ``(False, "GPU_SERVER_URL not set")``)."""

    def describe(self) -> dict[str, Any]:
        return {"kind": self.kind, "name": self.name, "priority": self.priority, "models": list(self.models)}

    def result_meta(self) -> dict[str, Any]:
        """Metadata to merge into results: ``{"provider": name, "degraded": bool}``."""
        return {"provider": self.name, "degraded": bool(self.degraded)}

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<{type(self).__name__} {getattr(self, 'kind', '?')}/{getattr(self, 'name', '?')}>"


class SegmentationProvider(Provider):
    kind: ClassVar[str] = "segmentation"

    @abstractmethod
    def segment(self, image: np.ndarray, classes: list[str], hints: dict[str, Any]) -> list[ZoneMask]: ...


class DepthProvider(Provider):
    kind: ClassVar[str] = "depth"

    @abstractmethod
    def estimate(self, image: np.ndarray, camera: CameraModel) -> DepthResult: ...


class EditProvider(Provider):
    kind: ClassVar[str] = "edit"

    @abstractmethod
    def edit(self, req: EditRequest) -> list[EditResult]: ...


class UpscaleProvider(Provider):
    kind: ClassVar[str] = "upscale"

    @abstractmethod
    def upscale(self, image: np.ndarray, scale: int = 2) -> np.ndarray: ...


class PrivacyProvider(Provider):
    kind: ClassVar[str] = "privacy"

    @abstractmethod
    def detect(self, image: np.ndarray) -> list[Detection]: ...


class CutoutProvider(Provider):
    kind: ClassVar[str] = "cutout"

    @abstractmethod
    def cutout(self, image: np.ndarray, hint_box: tuple[int, int, int, int] | None = None) -> np.ndarray: ...


class Model3DProvider(Provider):
    kind: ClassVar[str] = "model3d"

    @abstractmethod
    def generate(self, images: list[np.ndarray], real_size: dict[str, Any], category: str) -> bytes: ...


class QualityProvider(Provider):
    kind: ClassVar[str] = "quality"

    @abstractmethod
    def structure(self, original: np.ndarray, generated: np.ndarray, protected_mask: np.ndarray) -> dict[str, Any]: ...

    @abstractmethod
    def similarity(self, a_rgba: np.ndarray, b_rgba: np.ndarray) -> float: ...


def camera_dict(cam: CameraModel) -> dict[str, Any]:
    """Full dict including size (handy for job payloads)."""
    return asdict(cam)
