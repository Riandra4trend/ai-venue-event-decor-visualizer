"""CPU face / person detectors shared by the privacy providers (ARCHITECTURE §5.10).

* **Haar**: OpenCV 5's wheel no longer ships the cascade XMLs, so the three classic cascades
  (``frontalface_default``, ``frontalface_alt2``, ``profileface``; Intel BSD-style license, notice kept
  inside each file) are bundled gzipped in ``app/ai/privacy/cascades/``. ``MODELS_DIR/haarcascades`` and
  ``cv2.data.haarcascades`` are searched first, so newer files can be dropped in. The profile cascade only
  finds faces turned one way, so it also runs on the mirrored image. Detections of all passes are grouped
  and accepted by an ensemble rule calibrated on real faces vs. face-like venue textures (see
  :func:`detect_faces_haar`).
* **YuNet**: ``cv2.FaceDetectorYN`` with ``MODELS_DIR/face_detection_yunet_2023mar.onnx`` (optional;
  ``python -m app.scripts.download_models``). Loaded from memory (no path-encoding issues).
* **HOG**: OpenCV's default people detector on a copy whose long side is ≤ 800 px. Venue photos are
  full of person-shaped structure (aisle runners narrowing into the distance, chair spindles, pillars)
  that the linear HOG model scores up to ~1.7, so a person box is only accepted
  (:func:`corroborate_persons`) when the detector is confident (SVM weight ≥ :data:`HOG_STRONG_WEIGHT`)
  or a face was found in its head region. Faces are always anonymized independently; this rule keeps
  false positives from permanently blurring decor in stored venue photos (originals are never kept).

OpenCV detector objects are not thread-safe, so every thread gets its own instances.
"""

from __future__ import annotations

import contextlib
import gzip
import logging
import math
import threading
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app.ai.base import Detection
from app.core.config import get_settings
from app.core.log_throttle import LogThrottle, log_throttled

log = logging.getLogger(__name__)
_FALLBACKS = LogThrottle(300.0)

__all__ = [
    "CASCADE_FILES",
    "HOG_MIN_WEIGHT",
    "HOG_STRONG_WEIGHT",
    "YUNET_FILENAME",
    "corroborate_persons",
    "detect_faces_haar",
    "detect_faces_yunet",
    "detect_persons_hog",
    "find_cascade",
    "haar_available",
    "hog_score",
    "log_yunet_fallback",
    "merge_detections",
    "quiet_opencv",
    "yunet_model_path",
]

CASCADE_DIR = Path(__file__).resolve().parent / "cascades"
CASCADE_FILES = {
    "frontal_default": "haarcascade_frontalface_default.xml",
    "frontal_alt2": "haarcascade_frontalface_alt2.xml",
    "profile": "haarcascade_profileface.xml",
}
YUNET_FILENAME = "face_detection_yunet_2023mar.onnx"

#: Long side of the image analysed by the Haar cascades (faces down to ~20 px at this scale).
HAAR_MAX_SIDE = 1600
#: Long side for YuNet.
YUNET_MAX_SIDE = 1920
#: Long side for the HOG people detector (contract: ≤ 800 px).
HOG_MAX_SIDE = 800
#: Minimum SVM weight (after grouping) for a HOG person *candidate*.
HOG_MIN_WEIGHT = 0.5
#: SVM weight from which a HOG person is accepted without a face inside it. Empty synthetic and real
#: venue scenes (aisle runners, chair backs, pillars) produce candidates up to ~1.7.
HOG_STRONG_WEIGHT = 2.0

_tls = threading.local()
_cascade_text_cache: dict[str, str] = {}
_cache_lock = threading.Lock()
_cv_log_lock = threading.Lock()


@contextlib.contextmanager
def quiet_opencv() -> Iterator[None]:
    """Silence OpenCV's native log while loading models (OpenCV 5 prints engine-fallback warnings such as
    "Targets are not supported by the new graph engine" for perfectly usable models)."""
    utils = getattr(getattr(cv2, "utils", None), "logging", None)
    if utils is None or not hasattr(utils, "setLogLevel"):
        yield
        return
    with _cv_log_lock:
        previous = utils.getLogLevel()
        utils.setLogLevel(utils.LOG_LEVEL_SILENT)
        try:
            yield
        finally:
            utils.setLogLevel(previous)


# ---------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------
def _gray(rgb: np.ndarray) -> np.ndarray:
    if rgb.ndim == 2:
        return rgb
    if rgb.shape[2] == 4:
        return cv2.cvtColor(rgb, cv2.COLOR_RGBA2GRAY)
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)


def _downscale(img: np.ndarray, max_side: int) -> tuple[np.ndarray, float]:
    h, w = img.shape[:2]
    longest = max(h, w)
    if longest <= max_side:
        return img, 1.0
    s = max_side / float(longest)
    small = cv2.resize(img, (max(1, round(w * s)), max(1, round(h * s))), interpolation=cv2.INTER_AREA)
    return small, s


def _validate(image: Any) -> np.ndarray:
    img = np.asarray(image)
    if img.ndim not in (2, 3) or img.dtype != np.uint8 or img.shape[0] == 0 or img.shape[1] == 0:
        raise ValueError(f"expected an HxWx3 uint8 image, got {img.shape} {img.dtype}")
    if img.ndim == 3 and img.shape[2] not in (3, 4):
        raise ValueError(f"expected 3 or 4 channels, got {img.shape[2]}")
    return np.ascontiguousarray(img)


def _clip_box(x: float, y: float, w: float, h: float, width: int, height: int) -> tuple[int, int, int, int] | None:
    x0 = max(0, int(math.floor(x)))
    y0 = max(0, int(math.floor(y)))
    x1 = min(width, int(math.ceil(x + w)))
    y1 = min(height, int(math.ceil(y + h)))
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    return x0, y0, x1 - x0, y1 - y0


def _iou_ios(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> tuple[float, float]:
    ax0, ay0, aw, ah = a
    bx0, by0, bw, bh = b
    ix = max(0, min(ax0 + aw, bx0 + bw) - max(ax0, bx0))
    iy = max(0, min(ay0 + ah, by0 + bh) - max(ay0, by0))
    inter = ix * iy
    if inter == 0:
        return 0.0, 0.0
    union = aw * ah + bw * bh - inter
    return inter / union, inter / min(aw * ah, bw * bh)


def merge_detections(dets: Iterable[Detection], iou: float = 0.3, ios: float = 0.6) -> list[Detection]:
    """Merge overlapping boxes of the same kind (IoU > ``iou`` or intersection/smaller > ``ios``).

    Groups become the union box (privacy: cover everything any pass found) with the best score.
    """
    by_kind: dict[str, list[Detection]] = {}
    for d in dets:
        by_kind.setdefault(d.kind, []).append(d)
    out: list[Detection] = []
    for kind, items in by_kind.items():
        items = sorted(items, key=lambda d: -d.score)
        parent = list(range(len(items)))

        def find(i: int) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                a, b = items[i].box, items[j].box
                io, sm = _iou_ios(a, b)
                if io > iou or sm > ios:
                    parent[find(j)] = find(i)
        groups: dict[int, list[Detection]] = {}
        for i, d in enumerate(items):
            groups.setdefault(find(i), []).append(d)
        for group in groups.values():
            x0 = min(d.box[0] for d in group)
            y0 = min(d.box[1] for d in group)
            x1 = max(d.box[0] + d.box[2] for d in group)
            y1 = max(d.box[1] + d.box[3] for d in group)
            out.append(Detection(kind, (x0, y0, x1 - x0, y1 - y0), max(d.score for d in group)))
    out.sort(key=lambda d: (d.kind, d.box[1], d.box[0]))
    return out


# ---------------------------------------------------------------------------------------------
# Haar cascades
# ---------------------------------------------------------------------------------------------
def log_yunet_fallback(exc: BaseException) -> None:
    """YuNet failed on an image: say so (throttled) before the caller falls back to the Haar cascades."""
    log_throttled(log, _FALLBACKS, f"yunet:{type(exc).__name__}", logging.WARNING,
                  "YuNet face detection failed (%s); using the Haar cascades", type(exc).__name__, exc_info=True)


def _cascade_dirs() -> list[Path]:
    dirs: list[Path] = []
    try:
        models_dir = Path(get_settings().MODELS_DIR)
        dirs += [models_dir / "haarcascades", models_dir]
    except Exception:  # noqa: BLE001
        pass
    data = getattr(cv2, "data", None)
    if data is not None and getattr(data, "haarcascades", None):
        dirs.append(Path(data.haarcascades))
    dirs.append(CASCADE_DIR)
    return dirs


def find_cascade(filename: str) -> Path | None:
    """First existing ``filename`` (or ``filename.gz``) in the cascade search path."""
    for directory in _cascade_dirs():
        for candidate in (directory / filename, directory / (filename + ".gz")):
            if candidate.is_file():
                return candidate
    return None


def _cascade_text(path: Path) -> str:
    key = str(path)
    with _cache_lock:
        if key in _cascade_text_cache:
            return _cascade_text_cache[key]
    raw = path.read_bytes()
    if path.suffix == ".gz":
        raw = gzip.decompress(raw)
    text = raw.decode("utf-8")
    with _cache_lock:
        _cascade_text_cache[key] = text
    return text


def _load_cascade(name: str) -> cv2.CascadeClassifier | None:
    path = find_cascade(CASCADE_FILES[name])
    if path is None:
        return None
    try:
        # Read through Python (handles .gz and any path characters) and parse from memory.
        fs = cv2.FileStorage(_cascade_text(path), cv2.FILE_STORAGE_READ | cv2.FILE_STORAGE_MEMORY)
        clf = cv2.CascadeClassifier()
        ok = clf.read(fs.getFirstTopLevelNode())
        fs.release()
        if not ok or clf.empty():
            raise ValueError("empty cascade")
        return clf
    except Exception as exc:  # noqa: BLE001
        log.warning("cannot load Haar cascade %s from %s (%s)", name, path, type(exc).__name__,
                    exc_info=log.isEnabledFor(logging.DEBUG))
        return None


def _cascades() -> dict[str, cv2.CascadeClassifier]:
    cached = getattr(_tls, "cascades", None)
    if cached is None:
        cached = {}
        for name in CASCADE_FILES:
            clf = _load_cascade(name)
            if clf is not None:
                cached[name] = clf
        _tls.cascades = cached
    return cached


def haar_available() -> tuple[bool, str]:
    """True when at least one frontal cascade loads."""
    try:
        cascades = _cascades()
    except Exception as exc:  # noqa: BLE001
        return False, f"cascade loading failed: {type(exc).__name__}"
    if "frontal_default" in cascades or "frontal_alt2" in cascades:
        return True, f"cascades: {', '.join(sorted(cascades))}"
    return False, "no Haar face cascade found"


#: Passes after the ``alt2`` cascade: (cascade, mirrored, minNeighbors, cascade level weight from which a
#: *single-pass* detection is trusted on its own).
_HAAR_PASSES: tuple[tuple[str, bool, int, float], ...] = (
    ("frontal_default", False, 5, 3.0),
    ("profile", False, 5, 1.5),
    ("profile", True, 5, 1.5),
)
#: ``alt2`` alone is trusted when its neighbour count (number of overlapping raw hits) reaches
#: ``clip(box side / 6, 4, 9)`` (box side in pixels of the analysed copy). Calibration: real faces
#: (scikit-image LFW subset at 32–160 px) give 10th-percentile counts of 5 (32 px) and ≥ 9 (≥ 48 px);
#: face-like textures in venue photos (petals on aisle runners, carved panels) give 5–8.
_ALT2_MIN_NEIGHBOURS = 4
_ALT2_TRUST_DIV, _ALT2_TRUST_MIN, _ALT2_TRUST_MAX = 6.0, 4.0, 9.0


def detect_faces_haar(image: Any) -> list[Detection]:
    """Faces with the frontal (alt2 + default) and profile (+ mirrored) cascades on a ≤ 1600 px copy.

    Ensemble rule (privacy-first, but robust to the classic cascades' texture false positives): boxes of
    all passes are grouped by overlap; a group is a face when two different passes agree, when ``alt2``
    found it with enough neighbours for its size, or when a single other pass is confident (cascade level
    weight ≥ its threshold). A face's box is the union of its group (cover everything any pass found).
    """
    img = _validate(image)
    height, width = img.shape[:2]
    gray, s = _downscale(_gray(img), HAAR_MAX_SIDE)
    gray = cv2.equalizeHist(gray)
    gh, gw = gray.shape[:2]
    min_side = max(20, int(round(0.012 * min(gh, gw))))
    cascades = _cascades()
    raw: list[tuple[str, tuple[int, int, int, int], bool]] = []  # (pass, box, trusted on its own)
    alt2 = cascades.get("frontal_alt2")
    if alt2 is not None:
        boxes, counts = alt2.detectMultiScale2(gray, scaleFactor=1.1, minNeighbors=_ALT2_MIN_NEIGHBOURS,
                                               minSize=(min_side, min_side))
        for (x, y, w, h), n in zip(boxes if len(boxes) else [], np.ravel(counts) if len(boxes) else []):
            box = _clip_box(x / s, y / s, w / s, h / s, width, height)
            if box is not None:
                need = min(_ALT2_TRUST_MAX, max(_ALT2_TRUST_MIN, w / _ALT2_TRUST_DIV))
                raw.append(("frontal_alt2", box, float(n) >= need))
    flipped = None
    for name, mirrored, neighbours, threshold in _HAAR_PASSES:
        clf = cascades.get(name)
        if clf is None:
            continue
        if mirrored and flipped is None:
            flipped = cv2.flip(gray, 1)
        src = flipped if mirrored else gray
        boxes, _levels, weights = clf.detectMultiScale3(
            src, scaleFactor=1.1, minNeighbors=neighbours, minSize=(min_side, min_side), outputRejectLevels=True
        )
        for (x, y, w, h), weight in zip(boxes if len(boxes) else [], np.ravel(weights) if len(boxes) else []):
            if mirrored:
                x = gw - x - w
            box = _clip_box(x / s, y / s, w / s, h / s, width, height)
            if box is not None:
                raw.append((f"{name}{'_m' if mirrored else ''}", box, float(weight) >= threshold))
    if not raw:
        return []
    merged = merge_detections(Detection("face", box, 0.5) for _, box, _ in raw)
    out: list[Detection] = []
    for m in merged:
        members = [r for r in raw if _iou_ios(m.box, r[1])[1] > 0.5]
        passes = {r[0] for r in members}
        if len(passes) >= 2 or any(trusted for _, _, trusted in members):
            out.append(Detection("face", m.box, min(0.95, 0.5 + 0.15 * len(passes))))
    return out


# ---------------------------------------------------------------------------------------------
# YuNet
# ---------------------------------------------------------------------------------------------
def yunet_model_path() -> Path | None:
    try:
        path = Path(get_settings().MODELS_DIR) / YUNET_FILENAME
    except Exception:  # noqa: BLE001
        return None
    return path if path.is_file() and path.stat().st_size > 100_000 else None


_yunet_bytes: tuple[str, float, np.ndarray] | None = None


def _yunet_buffer(path: Path) -> np.ndarray:
    global _yunet_bytes
    mtime = path.stat().st_mtime
    with _cache_lock:
        if _yunet_bytes is not None and _yunet_bytes[0] == str(path) and _yunet_bytes[1] == mtime:
            return _yunet_bytes[2]
    buf = np.frombuffer(path.read_bytes(), dtype=np.uint8)
    with _cache_lock:
        _yunet_bytes = (str(path), mtime, buf)
    return buf


def _yunet(path: Path, size: tuple[int, int]) -> Any:
    det = getattr(_tls, "yunet", None)
    key = (str(path), path.stat().st_mtime)
    if det is None or getattr(_tls, "yunet_key", None) != key:
        with quiet_opencv():
            det = cv2.FaceDetectorYN.create("onnx", _yunet_buffer(path), np.array([], dtype=np.uint8), size,
                                            0.6, 0.3, 5000)
        _tls.yunet = det
        _tls.yunet_key = key
    det.setInputSize(size)
    return det


def yunet_status() -> tuple[bool, str]:
    path = yunet_model_path()
    if path is None:
        return False, f"{YUNET_FILENAME} not found in MODELS_DIR (run app.scripts.download_models)"
    try:
        _yunet(path, (320, 320))
    except Exception as exc:  # noqa: BLE001
        return False, f"YuNet model failed to load: {type(exc).__name__}"
    return True, str(path.name)


def detect_faces_yunet(image: Any, score_threshold: float = 0.6) -> list[Detection]:
    """Faces with YuNet (raises when the model is missing or broken)."""
    img = _validate(image)
    path = yunet_model_path()
    if path is None:
        raise RuntimeError("YuNet model not available")
    height, width = img.shape[:2]
    rgb = img if img.ndim == 3 else cv2.cvtColor(img, cv2.COLOR_GRAY2RGB)
    if rgb.shape[2] == 4:
        rgb = rgb[..., :3]
    small, s = _downscale(rgb, YUNET_MAX_SIDE)
    bgr = cv2.cvtColor(np.ascontiguousarray(small), cv2.COLOR_RGB2BGR)
    det = _yunet(path, (bgr.shape[1], bgr.shape[0]))
    det.setScoreThreshold(float(score_threshold))
    _, faces = det.detect(bgr)
    out: list[Detection] = []
    if faces is None:
        return out
    for row in faces:
        x, y, w, h = (float(v) / s for v in row[:4])
        score = float(row[-1])
        box = _clip_box(x, y, w, h, width, height)
        if box is not None:
            out.append(Detection("face", box, score))
    return merge_detections(out)


# ---------------------------------------------------------------------------------------------
# HOG people detector
# ---------------------------------------------------------------------------------------------
def _hog() -> cv2.HOGDescriptor:
    hog = getattr(_tls, "hog", None)
    if hog is None:
        hog = cv2.HOGDescriptor()
        hog.setSVMDetector(cv2.HOGDescriptor.getDefaultPeopleDetector())
        _tls.hog = hog
    return hog


def hog_score(weight: float) -> float:
    """Map a HOG SVM weight (0..∞) to a 0..1 detection score: ``1 − exp(−weight)``."""
    return float(1.0 - math.exp(-max(0.0, float(weight))))


def detect_persons_hog(image: Any, min_weight: float = HOG_MIN_WEIGHT) -> list[Detection]:
    """Upright people *candidates* with OpenCV's default HOG + linear SVM on a ≤ 800 px copy.

    ``score`` is :func:`hog_score` of the SVM weight. Use :func:`corroborate_persons` before treating
    a candidate as a person (venue structure produces weak candidates).
    """
    img = _validate(image)
    height, width = img.shape[:2]
    rgb = img if img.ndim == 3 else cv2.cvtColor(img, cv2.COLOR_GRAY2RGB)
    if rgb.shape[2] == 4:
        rgb = rgb[..., :3]
    small, s = _downscale(rgb, HOG_MAX_SIDE)
    if small.shape[0] < 128 or small.shape[1] < 64:
        return []
    bgr = cv2.cvtColor(np.ascontiguousarray(small), cv2.COLOR_RGB2BGR)
    rects, weights = _hog().detectMultiScale(bgr, winStride=(8, 8), padding=(16, 16), scale=1.05)
    if len(rects) == 0:
        return []
    weights = np.asarray(weights, dtype=np.float64).reshape(-1)
    boxes = [list(map(int, r)) for r in rects]
    keep = cv2.dnn.NMSBoxes(boxes, weights.tolist(), float(min_weight), 0.45)
    out: list[Detection] = []
    for i in np.asarray(keep).reshape(-1):
        x, y, w, h = boxes[int(i)]
        box = _clip_box(x / s, y / s, w / s, h / s, width, height)
        if box is not None:
            out.append(Detection("person", box, hog_score(weights[int(i)])))
    return merge_detections(out)


def corroborate_persons(persons: Iterable[Detection], faces: Iterable[Detection],
                        strong_weight: float = HOG_STRONG_WEIGHT) -> list[Detection]:
    """Accept HOG person candidates that are confident or contain a face in their head region.

    A candidate is kept when its score is ≥ ``hog_score(strong_weight)``, or when the centre of a face
    box lies inside the candidate's upper half (box widened by 15 % for loose HOG windows).
    """
    strong = hog_score(strong_weight)
    face_list = [f for f in faces if f.kind == "face"]
    out: list[Detection] = []
    for p in persons:
        if p.kind != "person":
            continue
        if p.score >= strong:
            out.append(p)
            continue
        x, y, w, h = p.box
        x0, x1 = x - 0.15 * w, x + 1.15 * w
        y0, y1 = y - 0.05 * h, y + 0.5 * h
        for f in face_list:
            fx = f.box[0] + f.box[2] / 2.0
            fy = f.box[1] + f.box[3] / 2.0
            if x0 <= fx <= x1 and y0 <= fy <= y1:
                out.append(p)
                break
    return out
