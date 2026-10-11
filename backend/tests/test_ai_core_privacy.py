"""Privacy: detectors, people masking, the Gemini gate, region checks and instruction safety
(ARCHITECTURE §5.10, DV-FR-03/72)."""

from __future__ import annotations

import io
from collections.abc import Iterator
from typing import Any

import numpy as np
import pytest
from PIL import Image
from skimage import data

from app.ai.base import Detection, PrivacyProvider
from app.ai.privacy.detectors import (
    HOG_STRONG_WEIGHT,
    corroborate_persons,
    detect_faces_haar,
    detect_persons_hog,
    haar_available,
    hog_score,
    merge_detections,
    yunet_model_path,
)
from app.ai.registry import register_provider, reset_instances, unregister_provider
from app.core.config import reset_settings
from app.core.errors import BadRequest, ProviderUnavailable
from app.services.privacy import (
    PEOPLE_NEGATIVE_PROMPT,
    UnmaskedImageError,
    check_instruction,
    detections_from_report,
    ensure_region_allowed,
    find_people_edit,
    make_safe_image,
    mask_people,
    regions_overlap_faces,
    with_people_negative,
)


@pytest.fixture(scope="module")
def astronaut() -> np.ndarray:
    return data.astronaut()


@pytest.fixture(scope="module")
def masked_astronaut(astronaut: np.ndarray) -> tuple[np.ndarray, dict[str, Any]]:
    return mask_people(astronaut)


# ---------------------------------------------------------------------------------------------
# detectors
# ---------------------------------------------------------------------------------------------
def test_haar_finds_the_astronaut_face(astronaut: np.ndarray) -> None:
    ok, reason = haar_available()
    assert ok and "frontal_alt2" in reason
    faces = detect_faces_haar(astronaut)
    assert len(faces) == 1
    x, y, w, h = faces[0].box
    assert faces[0].kind == "face" and 0.5 <= faces[0].score <= 0.95
    assert 150 <= x <= 200 and 40 <= y <= 90 and 70 <= w <= 130 and 70 <= h <= 130  # head at ~(220, 110)
    assert detect_faces_haar(astronaut[..., 0]) == detect_faces_haar(np.dstack([astronaut[..., 0]] * 3))  # gray ok


def test_haar_on_lfw_faces_and_non_faces() -> None:
    import cv2

    lfw = data.lfw_subset()  # 100 faces followed by 100 non-faces (25×25)
    found = false_alarms = 0
    for k, im in enumerate(lfw):
        canvas = np.full((192, 192), 128, np.uint8)
        canvas[48:144, 48:144] = cv2.resize((im * 255).astype(np.uint8), (96, 96), interpolation=cv2.INTER_CUBIC)
        n = len(detect_faces_haar(np.dstack([canvas] * 3)))
        if k < 100:
            found += n > 0
        else:
            false_alarms += n
    assert found >= 80, f"recall {found}/100"
    assert false_alarms == 0


def test_no_people_on_empty_synthetic_venues() -> None:
    import synth

    for variant, seed in (("ballroom", 0), ("ballroom", 1), ("garden", 0)):
        rgb, _ = synth.synth_venue(seed=seed, variant=variant)  # the default upload fixture size
        candidates = detect_persons_hog(rgb)  # aisle runners / chair backs may look person-like to HOG …
        assert all(c.score < hog_score(HOG_STRONG_WEIGHT) for c in candidates)
        assert corroborate_persons(candidates, []) == []  # … but are never accepted without a face
        masked, report = mask_people(rgb)  # Haar faces + HOG persons
        assert report["provider"] == "haar" and report["faces"] == 0 and report["persons"] == 0
        assert np.array_equal(masked, rgb)  # an empty venue photo is stored unchanged


def test_corroborate_persons() -> None:
    weak = Detection("person", (100, 50, 80, 200), hog_score(1.0))
    strong = Detection("person", (300, 40, 80, 200), hog_score(HOG_STRONG_WEIGHT + 0.5))
    face_in_head = Detection("face", (125, 60, 30, 30), 0.8)
    face_at_feet = Detection("face", (125, 220, 30, 30), 0.8)
    assert corroborate_persons([weak, strong], []) == [strong]
    assert corroborate_persons([weak], [face_in_head]) == [weak]
    assert corroborate_persons([weak], [face_at_feet]) == []
    assert corroborate_persons([face_in_head], [face_in_head]) == []  # only persons are returned
    assert hog_score(0) == 0.0 and 0 < hog_score(1.0) < hog_score(2.0) < 1.0


def test_merge_detections_unions_overlaps() -> None:
    merged = merge_detections([
        Detection("face", (10, 10, 20, 20), 0.6),
        Detection("face", (14, 12, 20, 20), 0.9),
        Detection("face", (200, 200, 10, 10), 0.5),
        Detection("person", (12, 10, 20, 20), 0.7),
    ])
    faces = [d for d in merged if d.kind == "face"]
    assert len(faces) == 2 and len(merged) == 3
    big = next(d for d in faces if d.box[0] == 10)
    assert big.box == (10, 10, 24, 22) and big.score == 0.9


def test_detector_input_validation() -> None:
    with pytest.raises(ValueError):
        detect_faces_haar(np.zeros((10, 10, 3), np.float32))
    with pytest.raises(ValueError):
        detect_persons_hog(np.zeros((10, 10, 2), np.uint8))
    assert detect_persons_hog(np.zeros((60, 40, 3), np.uint8)) == []  # smaller than the HOG window
    assert yunet_model_path() is None  # tests run with an empty MODELS_DIR


# ---------------------------------------------------------------------------------------------
# mask_people
# ---------------------------------------------------------------------------------------------
def test_mask_people_anonymizes_the_face(astronaut: np.ndarray, masked_astronaut: tuple[np.ndarray, dict]) -> None:
    masked, report = masked_astronaut
    assert masked.shape == astronaut.shape and masked.dtype == np.uint8
    assert report["faces"] == 1 and report["persons"] == 0
    assert report["masked"] is True and report["version"] == 1
    assert report["method"] == "haar" and report["provider"] == "haar" and report["degraded"] is False
    assert report["checked_at"].endswith("Z")
    det = report["detections"][0]
    assert det["kind"] == "face" and all(0 <= v <= 1 for v in det["box"])
    # nothing recognisable is left: neither Haar nor the face region's detail survive
    assert detect_faces_haar(masked) == []
    x, y, w, h = detections_from_report(report, 512, 512)[0].box
    face = masked[y : y + h, x : x + w].astype(np.float64)
    assert face.std(axis=(0, 1)).max() < astronaut[y : y + h, x : x + w].astype(np.float64).std(axis=(0, 1)).max() / 3
    # the 25 % expanded box is the only change
    changed = np.any(masked != astronaut, axis=2)
    ys, xs = np.nonzero(changed)
    cx, cy = x + w / 2, y + h / 2
    assert xs.min() >= cx - 0.63 * w - 1 and xs.max() <= cx + 0.63 * w + 1
    assert ys.min() >= cy - 0.63 * h - 1 and ys.max() <= cy + 0.63 * h + 1
    assert np.array_equal(masked[300:], astronaut[300:])
    assert (astronaut == data.astronaut()).all()  # input untouched


class _FakePrivacy(PrivacyProvider):
    """Configurable privacy provider for tests (registered under the 'privacy' kind)."""

    name = "test-fake-privacy"
    priority = 1
    detections: list[Detection] = []
    fail = False

    def is_available(self) -> tuple[bool, str]:
        return True, "ok"

    def detect(self, image: np.ndarray) -> list[Detection]:
        if type(self).fail:
            raise RuntimeError("detector crashed")
        return list(type(self).detections)


@pytest.fixture
def fake_privacy() -> Iterator[type[_FakePrivacy]]:
    _FakePrivacy.detections = []
    _FakePrivacy.fail = False
    register_provider(_FakePrivacy)
    yield _FakePrivacy
    unregister_provider("privacy", _FakePrivacy.name)
    reset_instances()


def _textured(h: int = 240, w: int = 320) -> np.ndarray:
    rng = np.random.default_rng(0)
    return (rng.random((h, w, 3)) * 255).astype(np.uint8)


@pytest.mark.parametrize("blur_persons", [True, False])
def test_mask_people_blurs_persons_when_enabled(fake_privacy: type[_FakePrivacy], monkeypatch: pytest.MonkeyPatch,
                                                blur_persons: bool) -> None:
    monkeypatch.setenv("PRIVACY_BLUR_PERSONS", "true" if blur_persons else "false")
    reset_settings()
    img = _textured()
    fake_privacy.detections = [Detection("person", (100, 40, 80, 160), 0.9), Detection("face", (125, 50, 30, 30), 0.9)]
    masked, report = mask_people(img, provider=fake_privacy.name)
    assert report["persons"] == 1 and report["faces"] == 1
    assert report["persons_blurred"] is blur_persons
    body = (slice(120, 190), slice(105, 175))  # inside the person box, below the face
    if blur_persons:
        assert masked[body].astype(float).std() < img[body].astype(float).std() / 3
    else:
        assert np.array_equal(masked[body], img[body])
    assert np.array_equal(masked[:, :80], img[:, :80])  # far from the person: untouched
    face = masked[52:78, 127:153].astype(float)
    assert face.std() < img[52:78, 127:153].astype(float).std() / 3  # face always anonymized


def test_mask_people_rgba_and_box_sanitizing(fake_privacy: type[_FakePrivacy]) -> None:
    rgba = np.dstack([_textured(100, 120), np.full((100, 120), 77, np.uint8)])
    fake_privacy.detections = [
        Detection("face", (-20, -10, 50, 50), 0.8),  # partly outside: clipped
        Detection("face", (500, 500, 10, 10), 0.8),  # completely outside: dropped
        Detection("face", (10, 10, 0, 5), 0.8),  # empty: dropped
        Detection("hand", (10, 10, 5, 5), 0.8),  # unknown kind: dropped
    ]
    masked, report = mask_people(rgba, provider=fake_privacy.name)
    assert masked.shape == (100, 120, 4) and (masked[..., 3] == 77).all()
    assert report["faces"] == 1 and report["detections"][0]["box"][0] == 0.0
    assert not np.array_equal(masked[:20, :20, :3], rgba[:20, :20, :3])


def test_mask_people_falls_back_when_the_provider_fails(fake_privacy: type[_FakePrivacy],
                                                        astronaut: np.ndarray) -> None:
    fake_privacy.fail = True
    masked, report = mask_people(astronaut, provider=fake_privacy.name)
    assert report["provider"] == "haar" and report["degraded"] is True
    assert report["errors"] == [{"provider": fake_privacy.name, "error": "RuntimeError"}]
    assert report["faces"] == 1 and detect_faces_haar(masked) == []


def test_mask_people_unknown_provider_is_degraded(astronaut: np.ndarray) -> None:
    _, report = mask_people(astronaut, provider="no-such-detector")
    assert report["provider"] == "haar" and report["degraded"] is True


def test_mask_people_never_returns_unmasked(fake_privacy: type[_FakePrivacy], monkeypatch: pytest.MonkeyPatch) -> None:
    import app.services.privacy as svc

    fake_privacy.fail = True
    monkeypatch.setattr(svc, "list_providers", lambda kind, available_only=False: [])
    with pytest.raises(ProviderUnavailable) as exc:
        mask_people(_textured(), provider=fake_privacy.name)
    assert exc.value.code == "privacy.unavailable" and exc.value.status == 503
    assert exc.value.details["errors"][0]["provider"] == fake_privacy.name

    def no_provider(kind: str, name: str | None = None) -> Any:
        raise ProviderUnavailable("ai.provider_unavailable", params={"kind": kind})

    monkeypatch.setattr(svc, "select_provider", no_provider)
    with pytest.raises(ProviderUnavailable) as exc2:
        mask_people(_textured())
    assert exc2.value.code == "privacy.unavailable"


def test_mask_people_input_validation() -> None:
    for bad in (np.zeros((10, 10), np.uint8), np.zeros((10, 10, 3), np.float32), np.zeros((0, 10, 3), np.uint8)):
        with pytest.raises(ValueError):
            mask_people(bad)


# ---------------------------------------------------------------------------------------------
# Gemini gate
# ---------------------------------------------------------------------------------------------
def test_make_safe_image_requires_a_masking_report(masked_astronaut: tuple[np.ndarray, dict]) -> None:
    masked, report = masked_astronaut
    for bad in (None, {}, {"masked": False}, {"masked": "yes"}, {**report, "version": 0}, {**report, "version": "x"}):
        with pytest.raises(UnmaskedImageError):
            make_safe_image(masked, bad)  # type: ignore[arg-type]


def test_make_safe_image_refuses_the_unmasked_original(astronaut: np.ndarray,
                                                       masked_astronaut: tuple[np.ndarray, dict]) -> None:
    _, report = masked_astronaut
    with pytest.raises(UnmaskedImageError):
        make_safe_image(astronaut, report)  # report says a face was masked there, but it is visible
    with pytest.raises(UnmaskedImageError):
        make_safe_image(astronaut, {"masked": True, "version": 1, "faces": 0, "persons": 0,
                                    "detections": [{"kind": "face", "box": [0.35, 0.13, 0.18, 0.18], "score": 0.8}]})


def test_make_safe_image_output(masked_astronaut: tuple[np.ndarray, dict]) -> None:
    masked, report = masked_astronaut
    safe = make_safe_image(masked, report, max_side=256)
    assert safe.mime == "image/jpeg" and safe.people_detected is True
    with Image.open(io.BytesIO(safe.data)) as im:
        assert im.format == "JPEG" and max(im.size) == 256
        assert not im.getexif() and "icc_profile" not in im.info
    empty = np.full((120, 160, 3), 200, np.uint8)
    clean = make_safe_image(empty, {"masked": True, "version": 1, "faces": 0, "persons": 0})
    assert clean.people_detected is False
    rgba = np.dstack([empty, np.zeros((120, 160), np.uint8)])
    assert make_safe_image(rgba, {"masked": True, "version": 1}).mime == "image/jpeg"
    assert make_safe_image(data.astronaut(), report, verify=False).people_detected  # explicit opt-out


# ---------------------------------------------------------------------------------------------
# region edits vs faces
# ---------------------------------------------------------------------------------------------
def test_regions_overlap_faces() -> None:
    mask = np.zeros((100, 200), np.uint8)
    face = Detection("face", (100, 20, 20, 20), 0.9)
    mask[60:90, 10:40] = 255
    assert regions_overlap_faces(mask, [face]) is False
    mask[42:44, 110:112] = 255  # just below the face box, inside the 25 % expansion
    assert regions_overlap_faces(mask, [face]) is True
    assert regions_overlap_faces(mask, [face], expand=0.0) is False
    assert regions_overlap_faces(mask, [Detection("person", (0, 0, 200, 100), 0.9)]) is False  # faces only
    report = {"detections": [{"kind": "face", "box": [0.5, 0.2, 0.1, 0.2], "score": 0.9}]}
    assert regions_overlap_faces(mask, report) is True
    assert regions_overlap_faces(mask, report["detections"]) is True
    assert regions_overlap_faces(mask, [{"kind": "face", "box": [100, 20, 20, 20]}]) is True  # pixel boxes
    assert regions_overlap_faces(mask, [{"kind": "face"}, "junk", None]) is False
    assert regions_overlap_faces(np.zeros((100, 200), bool), [face]) is False
    with pytest.raises(BadRequest) as exc:
        ensure_region_allowed(mask, [face])
    assert exc.value.code == "safety.region_overlaps_face"
    ensure_region_allowed(np.zeros((100, 200), np.uint8), [face])


def test_detections_from_report() -> None:
    dets = detections_from_report({"detections": [{"kind": "face", "box": [0.1, 0.2, 0.3, 0.4], "score": 0.7},
                                                   {"box": "bad"}, {"kind": "person"}]}, 200, 100)
    assert dets == [Detection("face", (20, 20, 60, 40), 0.7)]
    assert detections_from_report(None, 10, 10) == []


def test_people_negative_prompt() -> None:
    assert PEOPLE_NEGATIVE_PROMPT == "people, person, human, face, crowd"
    assert with_people_negative(None) == PEOPLE_NEGATIVE_PROMPT
    assert with_people_negative("blurry, low quality") == "blurry, low quality, people, person, human, face, crowd"
    once = with_people_negative("text, Face, watermark")
    assert once == "text, Face, watermark, people, person, human, crowd"
    assert with_people_negative(once) == once  # idempotent


# ---------------------------------------------------------------------------------------------
# instruction safety (EN + ID)
# ---------------------------------------------------------------------------------------------
ALLOWED = [
    # decor vocabulary that mentions people
    "meja tamu", "kursi pengantin", "pelaminan", "guest tables", "bride's chair", "groom's table runner",
    "for 500 guests", "ballroom for 500 guests in a gold theme", "seating chart for guests", "add guest chairs",
    "add a sweetheart table for the couple", "add a cake table for the bride and groom", "table for the family",
    "tambahkan meja penerima tamu", "pasang backdrop foto pengantin", "add bride and groom chairs",
    "make the bride & groom's table gold", "add a family photo spot", "tambahkan kursi untuk pengantin",
    "make the kids corner colorful", "tambahkan meja anak-anak", "add a welcome sign with the couple's names",
    "meja-meja tamu dengan taplak putih", "dekorasi meja keluarga", "buat backdrop untuk foto pengantin",
    "change the face of the stage to gold", "add flower girl basket", "warna wajah baru untuk venue",
    # ordinary decor edits
    "add a red rose arch here", "make the carpet white", "tema merah, banyak mawar, nuansa Jawa modern",
    "tambahkan bunga mawar merah di meja tamu", "ganti warna kursi pengantin jadi emas", "ubah warna karpet jadi putih",
    "replace the backdrop with white roses", "remove the chairs on the left", "hapus tiang di kiri",
    "tambahkan gapura bunga di pintu masuk", "add string lights above the guest tables", "add a photo booth",
    "tambah buku tamu", "standing flower di samping pelaminan", "add lanterns along the aisle",
    "", "   ",
]
REJECTED = [
    "add a bride", "make the groom smile", "tambahkan orang di sini", "ganti wajah", "edit her face",
    "add guests sitting at the tables", "tambah tamu yang duduk", "add people", "put the couple on the stage",
    "change her face", "tambahkan pengantin di pelaminan", "add a crowd of guests", "remove the person on the left",
    "hapus orang di kiri", "make the bride smile", "ubah wajah pengantin", "add dancing guests",
    "add a man standing near the door", "tambahkan anak-anak bermain", "ganti baju pengantin jadi merah",
    "make her dress red", "change the bride's dress", "isi ruangan dengan tamu", "ballroom full of guests",
    "deepfake", "swap faces", "make me look thinner", "put me in the photo", "add a photo of the bride",
    "tambahkan foto pengantin", "rambut pengantin dibuat pirang", "wajahnya diganti",
    "the bride's face should be changed", "make the guests dance", "tambah penari di panggung",
    "add a waiter serving drinks", "remove the guests", "hilangkan orang-orang", "add a family photo",
    "edit wajah saya", "tamu-tamu duduk di meja", "add guests and tables", "tambahkan meja dan orang",
    "add the bride and groom to the stage", "buat foto pengantin", "pasang foto pengantin di backdrop",
    "add 2 people near the gate", "tambahkan 2 orang", "make everyone smile", "replace the groom with a mannequin",
    "show the couple dancing", "generate a crowd", "insert a person", "menambahkan tamu", "buat pengantin tersenyum",
    "ganti muka", "add a flower girl", "tambahkan laki-laki di pintu", "add a woman in a red dress",
    "ADD A BRIDE!!", "Tambahkan Orang Di Sini.",
]


@pytest.mark.parametrize("text", ALLOWED)
def test_check_instruction_allows_decor_requests(text: str) -> None:
    assert find_people_edit(text) is None
    check_instruction(text)


@pytest.mark.parametrize("text", REJECTED)
def test_check_instruction_rejects_people_edits(text: str) -> None:
    assert find_people_edit(text) is not None
    with pytest.raises(BadRequest) as exc:
        check_instruction(text)
    assert exc.value.code == "safety.people_edit" and exc.value.status == 400
    assert "privasi" in exc.value.message("id") and "privacy" in exc.value.message("en")


def test_check_instruction_non_text_inputs() -> None:
    for value in (None, 42, b"add a bride", ["add a bride"]):
        assert find_people_edit(value) is None
        check_instruction(value)
