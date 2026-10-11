"""Download the optional local model files into ``MODELS_DIR`` (ARCHITECTURE §2.1, §5.10).

Examples::

    python -m app.scripts.download_models                 # every model
    python -m app.scripts.download_models --only yunet    # just the YuNet face detector
    python -m app.scripts.download_models --list          # what is known / installed
    python -m app.scripts.download_models --force         # re-download even when present and valid
    python -m app.scripts.download_models --from-dir /mnt/usb/models   # offline install (copy + verify)
    python -m app.scripts.download_models --dir ./data/models          # another target directory

Models (all optional — every AI capability has a CPU fallback without them):

* ``yunet`` — OpenCV Zoo face detector ``face_detection_yunet_2023mar.onnx`` (MIT). Enables the
  ``yunet`` privacy provider (more accurate than the bundled Haar cascades).
* ``fsrcnn-x2`` — ``FSRCNN_x2.pb`` for ``cv2.dnn_superres`` (Apache-2.0): CPU 2× detail upscaling.

Every file has a pinned size and SHA-256. Downloads stream to ``<name>.part`` in the target directory and
are moved into place atomically only after verification, so an interrupted or tampered download never
leaves a broken model behind. Files that are already present and valid are skipped (idempotent); an
invalid existing file is replaced. Each model is also test-loaded with OpenCV (a failure is reported as a
warning: the file is correct but this OpenCV build cannot use it).

Exit code: 0 when every requested model is present and valid afterwards, 1 otherwise, 2 for usage errors.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

__all__ = ["MODEL_FILES", "ModelFile", "Result", "download_models", "main", "verify_file"]

_CHUNK = 64 * 1024


@dataclass(frozen=True)
class ModelFile:
    key: str  # CLI name
    filename: str  # file name inside MODELS_DIR (what the providers look for)
    urls: tuple[str, ...]  # mirrors, tried in order
    sha256: str
    size: int  # exact size in bytes
    license_id: str  # entry in app.ai.licenses.MODEL_LICENSES
    description: str
    loader: str  # "yunet" | "tensorflow" — OpenCV load check


MODEL_FILES: dict[str, ModelFile] = {
    "yunet": ModelFile(
        key="yunet",
        filename="face_detection_yunet_2023mar.onnx",
        urls=(
            "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
            "face_detection_yunet_2023mar.onnx",
            "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/"
            "face_detection_yunet_2023mar.onnx",
        ),
        sha256="8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
        size=232_589,
        license_id="yunet",
        description="YuNet face detector (privacy masking)",
        loader="yunet",
    ),
    "fsrcnn-x2": ModelFile(
        key="fsrcnn-x2",
        filename="FSRCNN_x2.pb",
        urls=("https://raw.githubusercontent.com/Saafke/FSRCNN_Tensorflow/master/models/FSRCNN_x2.pb",),
        sha256="366b33f0084c7b3f2bf6724f0a2c77bca94fcec9d7b6d72389d330073b380d5c",
        size=38_973,
        license_id="fsrcnn-x2",
        description="FSRCNN x2 super-resolution (CPU 2x detail zoom)",
        loader="tensorflow",
    ),
}


@dataclass
class Result:
    key: str
    path: Path
    status: str  # "present" | "downloaded" | "copied" | "replaced" | "failed"
    ok: bool
    detail: str = ""
    warning: str = ""


class _DownloadError(Exception):
    pass


# ---------------------------------------------------------------------------------------------
# verification
# ---------------------------------------------------------------------------------------------
def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(_CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def verify_file(path: Path, spec: ModelFile) -> tuple[bool, str]:
    """``(ok, reason)``: the file exists with the pinned size and SHA-256."""
    if not path.is_file():
        return False, "missing"
    size = path.stat().st_size
    if size != spec.size:
        return False, f"size {size} B, expected {spec.size} B"
    digest = _sha256_file(path)
    if digest != spec.sha256:
        return False, f"sha256 {digest[:12]}..., expected {spec.sha256[:12]}..."
    return True, "sha256 ok"


def _load_check(path: Path, spec: ModelFile) -> str:
    """Empty string when OpenCV can load the model, else a warning (never raises)."""
    try:
        import cv2
        import numpy as np

        from app.ai.privacy.detectors import quiet_opencv

        buf = np.frombuffer(path.read_bytes(), dtype=np.uint8)
        with quiet_opencv():
            if spec.loader == "yunet":
                det = cv2.FaceDetectorYN.create("onnx", buf, np.array([], dtype=np.uint8), (320, 320), 0.6, 0.3, 5000)
                if det is None:
                    return "OpenCV returned no detector"
            elif spec.loader == "tensorflow":
                # OpenCV 5's new graph engine logs an error for DepthToSpace and falls back to the classic
                # importer (which is what cv2.dnn_superres uses); only the final result matters here.
                net = cv2.dnn.readNetFromTensorflow(buf)
                if net is None or net.empty():
                    return "OpenCV returned an empty network"
        return ""
    except Exception as exc:  # noqa: BLE001 - reported, not fatal
        return f"OpenCV cannot load it ({type(exc).__name__}: {str(exc)[:160]})"


# ---------------------------------------------------------------------------------------------
# fetching
# ---------------------------------------------------------------------------------------------
Fetch = Callable[[str, float], Iterator[bytes]]


def _http_fetch(url: str, timeout: float) -> Iterator[bytes]:
    """Stream ``url`` (redirects followed). Raises ``_DownloadError`` for HTTP/transport errors."""
    import httpx

    try:
        with httpx.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(timeout, connect=min(15.0, timeout)),
                          headers={"User-Agent": "decor-visualizer-model-downloader"}) as response:
            if response.status_code != 200:
                raise _DownloadError(f"HTTP {response.status_code}")
            yield from response.iter_bytes(_CHUNK)
    except httpx.HTTPError as exc:
        raise _DownloadError(f"{type(exc).__name__}: {exc}") from None


def _download_to(spec: ModelFile, part: Path, fetch: Fetch, *, timeout: float, retries: int,
                 sleep: Callable[[float], None], log: Callable[[str], None]) -> str:
    """Download the first mirror that yields a verified file into ``part``; returns the URL used."""
    errors: list[str] = []
    for url in spec.urls:
        for attempt in range(1, retries + 1):
            h = hashlib.sha256()
            size = 0
            try:
                with part.open("wb") as fh:
                    for block in fetch(url, timeout):
                        size += len(block)
                        if size > spec.size:
                            raise _DownloadError(f"larger than the expected {spec.size} B")
                        h.update(block)
                        fh.write(block)
                if size != spec.size:
                    raise _DownloadError(f"got {size} B, expected {spec.size} B")
                if h.hexdigest() != spec.sha256:
                    raise _DownloadError(f"sha256 mismatch ({h.hexdigest()[:12]}...)")
                return url
            except Exception as exc:  # noqa: BLE001 - any fetch/IO failure: retry, then next mirror
                errors.append(f"{url} (attempt {attempt}): {exc}")
                log(f"    attempt {attempt}/{retries} from {url} failed: {exc}")
                part.unlink(missing_ok=True)
                if attempt < retries:
                    sleep(min(8.0, 1.5 * 2 ** (attempt - 1)))
    raise _DownloadError("; ".join(errors[-3:]) or "no mirror configured")


def _copy_from(spec: ModelFile, source_dir: Path, part: Path) -> Path:
    src = source_dir / spec.filename
    ok, reason = verify_file(src, spec)
    if not ok:
        raise _DownloadError(f"{src}: {reason}")
    shutil.copyfile(src, part)
    return src


# ---------------------------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------------------------
def _default_models_dir() -> Path:
    from app.core.config import get_settings

    return Path(get_settings().MODELS_DIR)


def download_models(
    keys: Iterable[str] | None = None,
    dest: Path | None = None,
    *,
    force: bool = False,
    source_dir: Path | None = None,
    fetch: Fetch | None = None,
    timeout: float = 60.0,
    retries: int = 3,
    load_check: bool = True,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
    specs: dict[str, ModelFile] | None = None,
) -> list[Result]:
    """Ensure the requested models are present and valid in ``dest`` (default ``MODELS_DIR``).

    :param keys: model keys (default: all of ``specs``). Unknown keys raise ``KeyError``.
    :param source_dir: copy from this directory instead of downloading (offline installs).
    :param fetch: ``fetch(url, timeout) -> iterator of byte chunks`` (dependency injection for tests).
    """
    registry = specs if specs is not None else MODEL_FILES
    wanted = list(keys) if keys else list(registry)
    unknown = [k for k in wanted if k not in registry]
    if unknown:
        raise KeyError(f"unknown model(s): {', '.join(unknown)} (known: {', '.join(registry)})")
    target = Path(dest) if dest is not None else _default_models_dir()
    target.mkdir(parents=True, exist_ok=True)
    getter = fetch or _http_fetch
    results: list[Result] = []
    for key in dict.fromkeys(wanted):
        spec = registry[key]
        path = target / spec.filename
        ok, reason = verify_file(path, spec)
        if ok and not force:
            result = Result(key, path, "present", True, reason)
        else:
            existed = path.exists()
            if existed and not ok:
                log(f"[{key}] existing {spec.filename} is invalid ({reason}); replacing it")
            part = path.with_name(path.name + ".part")
            try:
                if source_dir is not None:
                    src = _copy_from(spec, Path(source_dir), part)
                    origin, status = f"copied from {src}", "copied"
                else:
                    url = _download_to(spec, part, getter, timeout=timeout, retries=max(1, retries), sleep=sleep, log=log)
                    origin, status = f"downloaded from {url}", "downloaded"
                os.replace(part, path)
                ok, reason = verify_file(path, spec)
                if not ok:  # pragma: no cover - verified before the move
                    raise _DownloadError(reason)
                result = Result(key, path, "replaced" if existed and status == "downloaded" else status, True,
                                f"{origin} ({reason})")
            except (_DownloadError, OSError) as exc:
                part.unlink(missing_ok=True)
                result = Result(key, path, "failed", False, str(exc))
        if result.ok and load_check:
            result.warning = _load_check(path, spec)
        results.append(result)
        _report(spec, result, log)
    return results


def _report(spec: ModelFile, result: Result, log: Callable[[str], None]) -> None:
    size = f"{spec.size / 1024:.1f} KB"
    mark = "OK  " if result.ok else "FAIL"
    log(f"{mark} [{spec.key}] {spec.filename} ({size}) - {result.status}: {result.detail}")
    if result.warning:
        log(f"     warning: {result.warning}")


def _list(dest: Path, log: Callable[[str], None]) -> None:
    from app.ai.licenses import get_license

    log(f"MODELS_DIR: {dest}")
    for spec in MODEL_FILES.values():
        ok, reason = verify_file(dest / spec.filename, spec)
        lic = get_license(spec.license_id)
        license_text = lic.license if lic else "unknown"
        state = "installed" if ok else f"not installed ({reason})"
        log(f"  {spec.key:<10} {spec.filename:<36} {spec.size / 1024:8.1f} KB  {license_text:<12} {state}")
        log(f"             {spec.description}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.scripts.download_models",
        description="Download optional local model files (YuNet face detector, FSRCNN x2) into MODELS_DIR.",
    )
    parser.add_argument("--only", action="append", choices=sorted(MODEL_FILES), metavar="MODEL",
                        help=f"model to fetch (repeatable; default all): {', '.join(MODEL_FILES)}")
    parser.add_argument("--dir", type=Path, default=None, help="target directory (default: MODELS_DIR)")
    parser.add_argument("--from-dir", type=Path, default=None, help="copy from a local directory instead of downloading")
    parser.add_argument("--force", action="store_true", help="re-download even when the file is present and valid")
    parser.add_argument("--timeout", type=float, default=60.0, help="per-request timeout in seconds (default 60)")
    parser.add_argument("--retries", type=int, default=3, help="attempts per mirror (default 3)")
    parser.add_argument("--no-load-check", action="store_true", help="skip the OpenCV load test")
    parser.add_argument("--list", action="store_true", help="show known models and their status, then exit")
    args = parser.parse_args(argv)
    if args.timeout <= 0 or args.retries < 1:
        parser.error("--timeout must be > 0 and --retries >= 1")
    dest = args.dir if args.dir is not None else _default_models_dir()
    if args.list:
        _list(Path(dest), print)
        return 0
    if args.from_dir is not None and not Path(args.from_dir).is_dir():
        parser.error(f"--from-dir {args.from_dir} is not a directory")
    print(f"MODELS_DIR: {Path(dest).resolve()}")
    results = download_models(args.only, Path(dest), force=args.force, source_dir=args.from_dir,
                              timeout=args.timeout, retries=args.retries, load_check=not args.no_load_check)
    failed = [r for r in results if not r.ok]
    print(f"{len(results) - len(failed)}/{len(results)} model(s) ready" + (f"; failed: {', '.join(r.key for r in failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
