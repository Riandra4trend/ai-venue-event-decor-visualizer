"""app.scripts.download_models — optional model files into MODELS_DIR (offline: fetch is injected)."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.ai.licenses import get_license
from app.ai.privacy.detectors import YUNET_FILENAME
from app.scripts import download_models as dm

PAYLOAD = b"model-bytes-" * 1000


def spec(name: str = "fake", payload: bytes = PAYLOAD, urls: tuple[str, ...] = ("https://a.test/m", "https://b.test/m"),
         loader: str = "none") -> dm.ModelFile:
    return dm.ModelFile(key=name, filename=f"{name}.bin", urls=urls, sha256=hashlib.sha256(payload).hexdigest(),
                        size=len(payload), license_id="opencv", description="test model", loader=loader)


class Fetcher:
    def __init__(self, responses: dict[str, list[bytes | Exception]]) -> None:
        self.responses = responses
        self.calls: list[str] = []

    def __call__(self, url: str, timeout: float) -> Iterator[bytes]:
        self.calls.append(url)
        queue = self.responses[url]
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        for i in range(0, len(item), 4096):
            yield item[i : i + 4096]


def run(tmp: Path, specs: dict[str, dm.ModelFile], fetch: Fetcher, **kw: object) -> list[dm.Result]:
    sleeps: list[float] = []
    lines: list[str] = []
    results = dm.download_models(None, tmp, fetch=fetch, sleep=sleeps.append, log=lines.append, specs=specs, **kw)  # type: ignore[arg-type]
    run.sleeps, run.lines = sleeps, lines  # type: ignore[attr-defined]
    return results


def test_download_verify_and_idempotency(tmp_path: Path) -> None:
    specs = {"fake": spec()}
    fetch = Fetcher({"https://a.test/m": [PAYLOAD]})
    [result] = run(tmp_path, specs, fetch)
    assert result.ok and result.status == "downloaded" and "https://a.test/m" in result.detail
    assert (tmp_path / "fake.bin").read_bytes() == PAYLOAD
    assert not list(tmp_path.glob("*.part"))
    assert any(line.startswith("OK   [fake]") for line in run.lines)  # type: ignore[attr-defined]
    [again] = run(tmp_path, specs, fetch)
    assert again.status == "present" and again.ok and len(fetch.calls) == 1  # nothing downloaded twice
    [forced] = run(tmp_path, specs, fetch, force=True)
    assert forced.status == "replaced" and len(fetch.calls) == 2


def test_invalid_existing_file_is_replaced(tmp_path: Path) -> None:
    (tmp_path / "fake.bin").write_bytes(b"truncated")
    fetch = Fetcher({"https://a.test/m": [PAYLOAD]})
    [result] = run(tmp_path, {"fake": spec()}, fetch)
    assert result.status == "replaced" and (tmp_path / "fake.bin").read_bytes() == PAYLOAD
    assert any("invalid" in line for line in run.lines)  # type: ignore[attr-defined]


def test_retries_then_next_mirror(tmp_path: Path) -> None:
    tampered = PAYLOAD[:-1] + b"X"
    fetch = Fetcher({
        "https://a.test/m": [ConnectionError("reset"), tampered, PAYLOAD + b"extra"],
        "https://b.test/m": [PAYLOAD],
    })
    [result] = run(tmp_path, {"fake": spec()}, fetch, retries=3)
    assert result.ok and "https://b.test/m" in result.detail
    assert fetch.calls == ["https://a.test/m"] * 3 + ["https://b.test/m"]
    assert run.sleeps == [1.5, 3.0]  # type: ignore[attr-defined]
    assert (tmp_path / "fake.bin").read_bytes() == PAYLOAD


def test_all_mirrors_failing_leaves_nothing_behind(tmp_path: Path) -> None:
    fetch = Fetcher({"https://a.test/m": [b"short"], "https://b.test/m": [OSError("disk full")]})
    [result] = run(tmp_path, {"fake": spec()}, fetch, retries=2)
    assert not result.ok and result.status == "failed"
    assert "expected" in result.detail or "disk full" in result.detail
    assert not (tmp_path / "fake.bin").exists() and not list(tmp_path.glob("*.part"))
    assert any(line.startswith("FAIL [fake]") for line in run.lines)  # type: ignore[attr-defined]


def test_copy_from_local_directory(tmp_path: Path) -> None:
    src, dest = tmp_path / "usb", tmp_path / "models"
    src.mkdir()
    (src / "fake.bin").write_bytes(PAYLOAD)
    fetch = Fetcher({"https://a.test/m": [RuntimeError("must not be called")]})
    [result] = run(dest, {"fake": spec()}, fetch, source_dir=src)
    assert result.ok and result.status == "copied" and fetch.calls == []
    (src / "fake.bin").write_bytes(b"corrupt")
    [bad] = run(tmp_path / "other", {"fake": spec()}, fetch, source_dir=src)
    assert not bad.ok and "size" in bad.detail


def test_load_check_warning_does_not_fail(tmp_path: Path) -> None:
    fetch = Fetcher({"https://a.test/m": [PAYLOAD]})
    [result] = run(tmp_path, {"fake": spec(loader="tensorflow")}, fetch, load_check=True)
    assert result.ok and "OpenCV" in result.warning


def test_unknown_keys_and_real_specs(tmp_path: Path) -> None:
    with pytest.raises(KeyError):
        dm.download_models(["nope"], tmp_path, fetch=Fetcher({}), log=lambda s: None)
    assert set(dm.MODEL_FILES) == {"yunet", "fsrcnn-x2"}
    assert dm.MODEL_FILES["yunet"].filename == YUNET_FILENAME
    assert dm.MODEL_FILES["fsrcnn-x2"].filename == "FSRCNN_x2.pb"
    for model in dm.MODEL_FILES.values():
        assert re.fullmatch(r"[0-9a-f]{64}", model.sha256) and model.size > 10_000
        assert all(u.startswith("https://") for u in model.urls)
        lic = get_license(model.license_id)
        assert lic is not None and lic.commercial_ok is True
    ok, reason = dm.verify_file(tmp_path / "missing.onnx", dm.MODEL_FILES["yunet"])
    assert not ok and reason == "missing"


def test_cli_list_and_failures(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert dm.main(["--list", "--dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "yunet" in out and "fsrcnn-x2" in out and "not installed (missing)" in out and "MIT" in out
    empty = tmp_path / "empty"
    empty.mkdir()
    assert dm.main(["--dir", str(tmp_path / "models"), "--from-dir", str(empty), "--no-load-check"]) == 1
    out = capsys.readouterr().out
    assert "0/2 model(s) ready" in out and "FAIL [yunet]" in out
    with pytest.raises(SystemExit) as exc:
        dm.main(["--retries", "0"])
    assert exc.value.code == 2
    with pytest.raises(SystemExit):
        dm.main(["--only", "unknown-model"])
    with pytest.raises(SystemExit):
        dm.main(["--from-dir", str(tmp_path / "does-not-exist")])
