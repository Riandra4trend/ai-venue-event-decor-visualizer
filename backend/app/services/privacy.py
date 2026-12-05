"""Privacy service (ARCHITECTURE §5.10, DV-FR-03/72, UU PDP).

* :func:`mask_people`: detect faces/people with the configured privacy provider (fallback chain:
  ``gpu_http`` → ``yunet`` → ``haar``), pixelate + blur faces (box expanded 25 %) and, when
  ``PRIVACY_BLUR_PERSONS``, blur whole person boxes. Every uploaded image must pass through it **before**
  it is stored; originals are never stored. If no detector can run, ``ProviderUnavailable`` is raised:
  an image is never returned unmasked.
* :func:`make_safe_image`: the only way to obtain a :class:`~app.ai.gemini.client.SafeImage` for Gemini;
  refuses images without a successful masking report and re-checks for residual faces.
* :func:`check_instruction`: rejects prompts asking to add or edit people/faces (EN + ID) while allowing
  decor vocabulary such as "meja tamu", "kursi pengantin", "guest tables" or "bride's chair".
* :func:`regions_overlap_faces` / :func:`ensure_region_allowed`: region edits may not touch faces.
* :data:`PEOPLE_NEGATIVE_PROMPT` / :func:`with_people_negative`: negative prompt terms for editors.
"""

from __future__ import annotations

import logging
import math
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from app.ai.base import Detection
from app.ai.gemini.client import SafeImage, _issue_safe_image
from app.ai.registry import list_providers, select_provider
from app.core.config import get_settings
from app.core.errors import BadRequest, ProviderUnavailable
from app.core.i18n import register_messages
from app.core.timeutil import to_iso, utcnow
from app.imaging.io import encode_jpeg, make_thumbnail
from app.imaging.masks import to_binary

log = logging.getLogger(__name__)

__all__ = [
    "FACE_BOX_EXPAND",
    "PEOPLE_NEGATIVE_PROMPT",
    "PRIVACY_VERSION",
    "UnmaskedImageError",
    "check_instruction",
    "detections_from_report",
    "ensure_region_allowed",
    "find_people_edit",
    "make_safe_image",
    "mask_people",
    "regions_overlap_faces",
    "with_people_negative",
]

PRIVACY_VERSION = 1
#: Face boxes are grown by 25 % (width and height) around their centre before masking.
FACE_BOX_EXPAND = 0.25
PEOPLE_NEGATIVE_TERMS: tuple[str, ...] = ("people", "person", "human", "face", "crowd")
PEOPLE_NEGATIVE_PROMPT = ", ".join(PEOPLE_NEGATIVE_TERMS)

register_messages(
    {
        "safety.people_edit": {
            "en": "For privacy, previews cannot add, change or remove people or faces. Please describe "
            "decor changes only.",
            "id": "Demi privasi, pratinjau tidak dapat menambah, mengubah, atau menghapus orang maupun wajah. "
            "Silakan jelaskan perubahan dekorasi saja.",
        },
        "safety.region_overlaps_face": {
            "en": "The selected area covers a person's face. Please select an area without people.",
            "id": "Area yang dipilih mengenai wajah seseorang. Silakan pilih area tanpa orang.",
        },
        "privacy.unavailable": {
            "en": "People detection is not available right now, so the photo cannot be processed safely. "
            "Please try again later.",
            "id": "Deteksi orang sedang tidak tersedia sehingga foto belum dapat diproses dengan aman. "
            "Silakan coba lagi nanti.",
        },
    }
)


class UnmaskedImageError(ValueError):
    """Raised by :func:`make_safe_image` for images that did not pass people masking."""


# ---------------------------------------------------------------------------------------------
# masking
# ---------------------------------------------------------------------------------------------
def _validate_image(rgb: Any) -> np.ndarray:
    img = np.asarray(rgb)
    if img.ndim != 3 or img.shape[2] not in (3, 4) or img.dtype != np.uint8:
        raise ValueError(f"expected an HxWx3 (or HxWx4) uint8 image, got {img.shape} {img.dtype}")
    if img.shape[0] == 0 or img.shape[1] == 0:
        raise ValueError("empty image")
    return img


def _sanitize(dets: Iterable[Any], width: int, height: int) -> list[Detection]:
    out: list[Detection] = []
    for d in dets or []:
        if not isinstance(d, Detection) or d.kind not in ("face", "person"):
            continue
        try:
            x, y, w, h = (float(v) for v in d.box)
            score = float(d.score)
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(v) for v in (x, y, w, h)) or w <= 0 or h <= 0:
            continue
        x0, y0 = max(0, int(math.floor(x))), max(0, int(math.floor(y)))
        x1, y1 = min(width, int(math.ceil(x + w))), min(height, int(math.ceil(y + h)))
        if x1 - x0 < 1 or y1 - y0 < 1:
            continue
        out.append(Detection(d.kind, (x0, y0, x1 - x0, y1 - y0), min(1.0, max(0.0, score if math.isfinite(score) else 0.5))))
    return out


def _expand(box: Sequence[int], factor: float, width: int, height: int) -> tuple[int, int, int, int]:
    x, y, w, h = box
    cx, cy = x + w / 2.0, y + h / 2.0
    nw, nh = w * (1.0 + factor), h * (1.0 + factor)
    x0 = max(0, int(math.floor(cx - nw / 2.0)))
    y0 = max(0, int(math.floor(cy - nh / 2.0)))
    x1 = min(width, int(math.ceil(cx + nw / 2.0)))
    y1 = min(height, int(math.ceil(cy + nh / 2.0)))
    return x0, y0, x1, y1


def _blur_person(img: np.ndarray, box: Sequence[int]) -> None:
    """Strong Gaussian blur of a person box with a soft 8 % outward feather (in place)."""
    height, width = img.shape[:2]
    x, y, w, h = box
    sigma = max(6.0, 0.06 * max(w, h))
    feather = max(2, int(round(0.08 * max(w, h))))
    x0, y0 = max(0, x - feather), max(0, y - feather)
    x1, y1 = min(width, x + w + feather), min(height, y + h + feather)
    pad = int(math.ceil(3 * sigma))
    px0, py0 = max(0, x0 - pad), max(0, y0 - pad)
    px1, py1 = min(width, x1 + pad), min(height, y1 + pad)
    region = img[py0:py1, px0:px1, :3].astype(np.float32)
    rh, rw = region.shape[:2]
    if sigma > 8.0:  # large person: blur a downscaled copy (same look, ~(sigma/8)² times faster)
        f = 8.0 / sigma
        small = cv2.resize(region, (max(1, round(rw * f)), max(1, round(rh * f))), interpolation=cv2.INTER_AREA)
        small = cv2.GaussianBlur(small, (0, 0), sigmaX=8.0, sigmaY=8.0, borderType=cv2.BORDER_REFLECT)
        blurred = cv2.resize(small, (rw, rh), interpolation=cv2.INTER_LINEAR)
    else:
        blurred = cv2.GaussianBlur(region, (0, 0), sigmaX=sigma, sigmaY=sigma, borderType=cv2.BORDER_REFLECT)
    blurred = blurred[y0 - py0 : y1 - py0, x0 - px0 : x1 - px0]
    # alpha = 1 inside the box, linear ramp to 0 over the feather band
    yy = np.arange(y0, y1, dtype=np.float32)[:, None]
    xx = np.arange(x0, x1, dtype=np.float32)[None, :]
    dx = np.maximum(np.maximum(x - xx, xx - (x + w - 1)), 0.0)
    dy = np.maximum(np.maximum(y - yy, yy - (y + h - 1)), 0.0)
    alpha = np.clip(1.0 - np.maximum(dx, dy) / float(feather + 1), 0.0, 1.0)[..., None]
    orig = img[y0:y1, x0:x1, :3].astype(np.float32)
    img[y0:y1, x0:x1, :3] = np.clip(orig * (1 - alpha) + blurred * alpha + 0.5, 0, 255).astype(np.uint8)


#: Face anonymization: ~6 pixel blocks across, Gaussian blur with sigma = one block, and the remaining
#: contrast reduced to 35 % around the mean. Plain pixelation keeps the coarse eye/cheek structure that
#: CNN detectors (and Haar) still recognise; this recipe defeats both while staying a neutral skin-tone patch.
_FACE_BLOCKS = 6.0
_FACE_CONTRAST = 0.35


def _anonymize_face(img: np.ndarray, rect: tuple[int, int, int, int]) -> None:
    """Pixelate + blur + flatten the face rectangle (in place)."""
    x0, y0, x1, y1 = rect
    w, h = x1 - x0, y1 - y0
    if w < 1 or h < 1:
        return
    region = img[y0:y1, x0:x1, :3].astype(np.float32)
    block = max(2, int(math.ceil(max(w, h) / _FACE_BLOCKS)))
    small = cv2.resize(region, (max(1, math.ceil(w / block)), max(1, math.ceil(h / block))), interpolation=cv2.INTER_AREA)
    pixel = cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST)
    sigma = max(1.5, float(block))
    soft = cv2.GaussianBlur(pixel, (0, 0), sigmaX=sigma, sigmaY=sigma, borderType=cv2.BORDER_REFLECT)
    mean = soft.reshape(-1, 3).mean(axis=0)
    flat = mean + (soft - mean) * _FACE_CONTRAST
    img[y0:y1, x0:x1, :3] = np.clip(flat + 0.5, 0, 255).astype(np.uint8)


def mask_people(rgb: Any, *, provider: str | None = None) -> tuple[np.ndarray, dict[str, Any]]:
    """Detect and anonymize faces/people. Returns ``(masked_copy, report)``.

    ``report`` (§4.4): ``{faces, persons, masked: True, method, version, checked_at, provider, degraded,
    persons_blurred, detections: [{kind, box: [x, y, w, h] normalized, score}]}``.
    :param provider: override the ``AI_PRIVACY`` setting (provider name).
    :raises ProviderUnavailable: no privacy provider could run (the image must then not be stored).
    """
    img = _validate_image(rgb)
    height, width = img.shape[:2]
    try:
        selection = select_provider("privacy", provider)
    except ProviderUnavailable as exc:
        raise ProviderUnavailable("privacy.unavailable", details=exc.details) from None
    chain = [selection.provider] + [
        p for p in list_providers("privacy", available_only=True) if p.name != selection.provider.name
    ]
    errors: list[dict[str, str]] = []
    detections: list[Detection] | None = None
    used = selection.provider
    for index, candidate in enumerate(chain):
        try:
            detections = _sanitize(candidate.detect(img), width, height)
            used = candidate
            if index > 0:
                log.warning("privacy provider %s failed; used fallback %s", chain[0].name, candidate.name)
            break
        except Exception as exc:  # noqa: BLE001 - try the next detector, never skip masking
            errors.append({"provider": candidate.name, "error": type(exc).__name__})
            log.warning("privacy provider %s failed: %s", candidate.name, type(exc).__name__)
    if detections is None:
        raise ProviderUnavailable("privacy.unavailable", details={"errors": errors})

    blur_persons = bool(get_settings().PRIVACY_BLUR_PERSONS)
    out = img.copy()
    faces = [d for d in detections if d.kind == "face"]
    persons = [d for d in detections if d.kind == "person"]
    if blur_persons:
        for d in persons:
            _blur_person(out, d.box)
    for d in faces:
        _anonymize_face(out, _expand(d.box, FACE_BOX_EXPAND, width, height))
    degraded = bool(selection.degraded or used is not selection.provider)
    report: dict[str, Any] = {
        "faces": len(faces),
        "persons": len(persons),
        "masked": True,
        "method": "gpu" if used.name == "gpu_http" else used.name,
        "version": PRIVACY_VERSION,
        "checked_at": to_iso(utcnow()),
        "provider": used.name,
        "degraded": degraded,
        "persons_blurred": bool(blur_persons and persons),
        "detections": [d.to_dict(width, height) for d in detections],
    }
    if errors:
        report["errors"] = errors
    return out, report


# ---------------------------------------------------------------------------------------------
# Gemini gate
# ---------------------------------------------------------------------------------------------
def _local_face_check(img: np.ndarray) -> list[Detection]:
    from app.ai.privacy.detectors import detect_faces_haar, detect_faces_yunet, log_yunet_fallback, yunet_model_path

    if yunet_model_path() is not None:
        try:
            return detect_faces_yunet(img)
        except Exception as exc:  # noqa: BLE001
            log_yunet_fallback(exc)
    return detect_faces_haar(img)


#: A residual face this confident is refused even where the report saw no face.
_RESIDUAL_STRONG_SCORE = 0.9


def _overlaps(a: Sequence[float], b: Sequence[float]) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    if inter <= 0:
        return False
    smaller = max(1e-9, min(aw * ah, bw * bh))
    return inter / smaller >= 0.5 or inter / (aw * ah + bw * bh - inter) >= 0.3


def make_safe_image(
    rgb: Any,
    report: Mapping[str, Any] | None,
    *,
    max_side: int = 1536,
    quality: int = 88,
    verify: bool = True,
) -> SafeImage:
    """Wrap a **masked** image for Gemini (JPEG, ≤ ``max_side``, no metadata).

    :param report: the report returned by :func:`mask_people` (or stored as ``VenuePhoto.privacy``).
    :param verify: re-run the local face detector and refuse when a face is visible where the report
        says one was masked (the caller passed the original instead of the masked image) or when a new
        face is detected with very high confidence (a face the masking missed). Weak, borderline
        detections are tolerated (classic detectors fire on textures).
    :raises UnmaskedImageError: missing/invalid report, ``masked`` not true, or residual faces.
    """
    if not isinstance(report, Mapping) or report.get("masked") is not True:
        raise UnmaskedImageError("image has not passed people masking (mask_people)")
    try:
        version = int(report.get("version", 0))
    except (TypeError, ValueError):
        version = 0
    if version < 1:
        raise UnmaskedImageError("unsupported privacy report version")
    img = _validate_image(rgb)
    rgb3 = img[..., :3] if img.shape[2] == 3 else _composite_white(img)
    # Verify exactly the pixels that will be sent (the downscaled copy); report boxes are normalized.
    small = make_thumbnail(np.ascontiguousarray(rgb3), max_side)
    if verify:
        height, width = small.shape[:2]
        masked_faces = [d.box for d in detections_from_report(report, width, height) if d.kind == "face"]
        for face in _local_face_check(small):
            if face.score >= _RESIDUAL_STRONG_SCORE or any(_overlaps(face.box, box) for box in masked_faces):
                raise UnmaskedImageError("a face is still visible in the image")
    people = int(report.get("faces", 0) or 0) + int(report.get("persons", 0) or 0) > 0
    return _issue_safe_image(encode_jpeg(small, quality), "image/jpeg", people_detected=people)


def _composite_white(rgba: np.ndarray) -> np.ndarray:
    a = rgba[..., 3:4].astype(np.float32) / 255.0
    return np.clip(rgba[..., :3].astype(np.float32) * a + 255.0 * (1 - a) + 0.5, 0, 255).astype(np.uint8)


# ---------------------------------------------------------------------------------------------
# region edits vs faces
# ---------------------------------------------------------------------------------------------
def detections_from_report(report: Mapping[str, Any] | None, width: int, height: int) -> list[Detection]:
    """Pixel-space detections from a stored report (normalized boxes) for an image of ``width×height``."""
    out: list[Detection] = []
    for item in (report or {}).get("detections", []) or []:
        try:
            x, y, w, h = (float(v) for v in item["box"])
            out.append(Detection(str(item.get("kind", "face")),
                                 (int(round(x * width)), int(round(y * height)), max(1, int(round(w * width))),
                                  max(1, int(round(h * height)))), float(item.get("score", 0.5))))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def regions_overlap_faces(mask: Any, detections: Iterable[Any], *, expand: float = FACE_BOX_EXPAND) -> bool:
    """True when any mask pixel falls inside a (25 %-expanded) face box.

    ``detections``: :class:`Detection` objects in the mask's pixel coordinates, report dicts
    (``{"kind", "box": normalized [x, y, w, h]}``) or a whole privacy report.
    """
    m = to_binary(mask)
    height, width = m.shape
    if isinstance(detections, Mapping):
        items: list[Any] = list(detections.get("detections", []) or [])
    else:
        items = list(detections or [])
    for det in items:
        if isinstance(det, Detection):
            kind, box = det.kind, det.box
        elif isinstance(det, Mapping):
            kind = str(det.get("kind", "face"))
            try:
                x, y, w, h = (float(v) for v in det["box"])
            except (KeyError, TypeError, ValueError):
                continue
            normalized = max(x + w, y + h) <= 1.0001
            box = (x * width, y * height, w * width, h * height) if normalized else (x, y, w, h)
        else:
            continue
        if kind != "face":
            continue
        x0, y0, x1, y1 = _expand(tuple(box), expand, width, height)  # type: ignore[arg-type]
        if x1 > x0 and y1 > y0 and bool(m[y0:y1, x0:x1].any()):
            return True
    return False


def ensure_region_allowed(mask: Any, detections: Iterable[Any]) -> None:
    """Raise ``BadRequest("safety.region_overlaps_face")`` when the region touches a face."""
    if regions_overlap_faces(mask, detections):
        raise BadRequest("safety.region_overlaps_face")


def with_people_negative(negative_prompt: str | None) -> str:
    """Append the mandatory people terms to a negative prompt (no duplicates)."""
    text = (negative_prompt or "").strip().strip(",").strip()
    present = {t.strip().lower() for t in text.split(",") if t.strip()}
    missing = [t for t in PEOPLE_NEGATIVE_TERMS if t not in present]
    if not missing:
        return text
    return ", ".join([text] + missing) if text else ", ".join(missing)


# ---------------------------------------------------------------------------------------------
# instruction safety (EN + ID)
# ---------------------------------------------------------------------------------------------
_PERSON_EN = frozenset(
    """
    person persons people peoples human humans humanoid man men woman women guy guys girl girls boy boys lady ladies
    gentleman gentlemen child children kid kids baby babies toddler toddlers teen teens teenager teenagers adult
    adults bride brides groom grooms bridegroom bridegrooms couple couples newlywed newlyweds fiance fiancee wife
    husband guest guests visitor visitors attendee attendees crowd crowds audience family families parent parents
    mother mothers mom mum father fathers dad grandma grandpa grandmother grandfather grandparents sister brother
    aunt uncle cousin friend friends bridesmaid bridesmaids groomsman groomsmen waiter waiters waitress staff worker
    workers dancer dancers singer singers musician musicians mc emcee host hostess officiant priest pastor imam
    photographer someone somebody anyone anybody everyone everybody celebrity celebrities king queen prince
    princess santa face faces selfie selfies portrait portraits headshot
    """.split()
)
_PERSON_ID = frozenset(
    """
    orang orang-orang manusia tamu tetamu pengantin mempelai anak anak-anak bayi balita pria wanita laki-laki laki lelaki
    perempuan cowok cewek gadis bapak bapak-bapak ibu ibu-ibu ayah bunda kakek nenek keluarga kerabat teman sahabat
    kerumunan penonton hadirin pengunjung penari penyanyi pemusik pelayan staf karyawan petugas penghulu pendeta
    fotografer seseorang siapapun wajah muka mc
    """.split()
)
_PERSON = _PERSON_EN | _PERSON_ID
#: Pronouns that always denote people when used as objects of an edit verb.
_PERSON_PRONOUNS = frozenset("me us him myself ourselves himself herself themselves saya aku kami kita dia mereka beliau kalian".split())
_FACE = frozenset("face faces facial selfie selfies headshot wajah muka".split())
_BODY = frozenset(
    """
    face faces hair eyes eye nose lips mouth teeth smile skin body figure makeup make-up dress gown veil suit outfit
    clothes clothing expression pose tattoo beard mustache kebaya beskap jas baju gaun kerudung hijab jilbab
    riasan rambut wajah muka mata hidung bibir kulit badan tubuh ekspresi senyum senyuman
    """.split()
)
_BODY_ID_NYA = frozenset("wajah muka rambut mata hidung bibir kulit badan tubuh senyum senyuman baju gaun riasan ekspresi".split())
_DEPICTION = frozenset(
    "photo photos picture pictures portrait portraits image images painting paintings drawing silhouette statue "
    "foto gambar potret lukisan siluet patung poster".split()
)
_DECOR_EN = frozenset(
    """
    table tables chair chairs seat seats seating sofa sofas bench benches stool stools lounge area areas corner
    corners section sections row rows side entrance entrances gate gates gateway aisle aisles walkway path stage
    stages platform backdrop backdrops arch arches runner runners linen linens tablecloth tablecloths cloth napkin
    napkins centerpiece centerpieces centrepiece centrepieces flower flowers floral florals bouquet bouquets garland
    garlands wreath wreaths car cars room rooms suite tent tents canopy sign signs signage board banner banners cake
    cakes book books card cards name names list favor favors favour favours gift gifts souvenir souvenirs box boxes
    booth booths wall walls decor decoration decorations theme themes style styles color colors colour colours
    palette cushion cushions pillow pillows carpet carpets rug rugs mat umbrella lantern lanterns lamp lamps light
    lights lighting candle candles chandelier chandeliers vase vases stand stands pedestal display buffet bar counter
    desk registration count capacity number menu menus glass glasses cup cups plate plates cutlery tableware chart
    basket baskets frame frames throne thrones swing swings petal petals spot spots dais stair stairs
    """.split()
)
_DECOR_ID = frozenset(
    """
    meja kursi sofa bangku tempat buku kartu nama daftar souvenir suvenir hadiah kado area ruang ruangan kamar lounge
    sudut pojok pintu gerbang gapura jalan jalur lorong karpet panggung pelaminan backdrop dekorasi hiasan taplak kain
    bunga rangkaian buket mobil booth dinding tenda barisan baris deretan sisi bagian kue makanan hidangan angpao
    amplop kotak lampu lilin vas tiang karangan papan spanduk gelas piring alas bantal sarung tema warna gaya nuansa
    menu jumlah kapasitas keranjang bingkai kelopak singgasana ayunan spot tangga
    """.split()
)
#: Words that may sit between a decor head noun and a person modifier in Indonesian ("meja penerima tamu",
#: "backdrop foto pengantin", "kursi para tamu").
_ID_MODIFIER_LINKS = frozenset("penerima para si sang".split())
#: Prepositions of purpose: "backdrop untuk foto pengantin" (a backdrop *for* wedding photos).
_PURPOSE = frozenset("for untuk buat bagi khusus".split())
_DECOR = _DECOR_EN | _DECOR_ID
_EDIT_VERBS = frozenset(
    """
    add adds adding put puts putting place places placing insert inserts include includes generate generates create
    creates draw draws paint paints render renders show shows depict depicts feature features make makes making turn
    change changes changing replace replaces swap swaps switch edit edits editing modify modifies alter alters adjust
    retouch fix remove removes removing erase erases delete deletes move moves dress dresses seat sit let have give
    photoshop beautify enhance smooth slim whiten brighten animate blur blurs sharpen recolor colour color
    tambah tambahkan tambahin menambahkan taruh taruhkan taro letakkan letakan meletakkan pasang pasangkan memasang
    masukkan masukan masukin memasukkan buat buatkan bikin bikinin bikinkan membuat gambar gambarkan menggambar lukis
    tampilkan munculkan hadirkan isi isikan mengisi ganti gantikan gantiin mengganti ubah ubahlah mengubah edit hapus
    hapuskan menghapus hilangkan menghilangkan buang tukar menukar perbaiki percantik rapikan haluskan putihkan
    dudukkan mendudukkan berdirikan sisipkan beri berikan kasih kasihkan jadikan hias dandani rias
    """.split()
)
#: Words that are verbs only at the start of a clause (otherwise prepositions: "kursi buat pengantin").
_CLAUSE_VERBS = frozenset("buat bikin kasih beri".split())
_CLAUSE_START = frozenset(
    "tolong mohon coba please pls bisa bisakah minta dan lalu terus kemudian juga then also and can could would "
    "you kindly just ya yuk ayo".split()
)
_STOPS = frozenset(
    """
    for to on at in into onto near beside behind above below under over around along across between from by next
    with without like as so because while when where which that if than until after before using via
    untuk buat bagi di ke dari pada dekat samping belakang depan atas bawah sekitar antara sepanjang oleh khusus
    supaya agar biar jadi menjadi sebagai seperti sesuai dengan karena tapi namun ketika saat kalau jika sampai
    yang
    """.split()
)
_COORD = frozenset("and or dan atau serta plus & also juga".split())
_ACTIONS = frozenset(
    """
    smile smiling smiles laugh laughing cry crying kiss kissing kisses hug hugging dance dancing dances sit sitting
    seated stand standing walk walking pose posing wave waving cheer cheering eat eating drink drinking talk talking
    sing singing look looking hold holding wear wearing celebrate celebrating clap clapping sleep sleeping
    senyum tersenyum tertawa menangis cium berciuman peluk berpelukan menari berdansa duduk berdiri berjalan berpose
    bergaya melambai bersorak makan minum ngobrol bernyanyi nyanyi memegang pegang memakai pakai mengenakan berfoto
    merayakan bertepuk tidur
    """.split()
)
_PARTICIPLE_SKIPS = frozenset(
    "who that are is was were be being yang sedang lagi sambil all semua happily together bersama to will akan can bisa "
    "also juga".split()
)
#: Passive edit verbs that follow their object ("rambut pengantin dibuat pirang", "the dress is changed").
_PASSIVE = frozenset(
    """
    changed edited removed replaced added made altered modified swapped retouched erased deleted moved whitened
    slimmed photoshopped painted drawn generated
    dibuat dibikin diubah diganti digantikan dijadikan diedit dihapus dihilangkan dibuang ditambah ditambahkan
    ditaruh diletakkan dipasang dimasukkan diwarnai dicat dirias didandani diperbaiki dipercantik dirapikan
    dihaluskan diputihkan didudukkan digambar
    """.split()
)
_PASSIVE_SKIPS = frozenset("should be is are was were to get got gets must can will been being harus akan bisa mau ingin tolong".split())
_WITH_WORDS = frozenset("with dengan filled crowded packed penuh dipenuhi ramai berisi full".split())
_POSSESSIVE_PRONOUNS = frozenset("his her their my your our its".split())
_SKIPPABLE = frozenset(
    """
    a an the some more many few several another other others extra additional beautiful happy young old real cute
    lovely little big small new smiling dancing this that these those lots of group bunch pair one two three four five
    six seven eight nine ten dozen hundreds
    se seorang sesosok beberapa banyak lebih lagi para sang si sepasang sekelompok segerombolan satu dua tiga empat
    lima enam tujuh delapan sembilan sepuluh puluhan ratusan ini itu baru cantik bahagia kecil besar
    """.split()
) | _POSSESSIVE_PRONOUNS

#: Multi-word decor nouns joined before tokenizing (so "tempat duduk tamu" is not "duduk" + "tamu").
_MULTIWORD = (
    ("tempat duduk", "tempat_duduk"),
    ("anak tangga", "anak_tangga"),
    ("table runner", "table_runner"),
    ("photo booth", "photo_booth"),
    ("foto booth", "photo_booth"),
    ("photobooth", "photo_booth"),
    ("guest book", "guest_book"),
    ("buku tamu", "buku_tamu"),
    ("name card", "name_card"),
    ("seating chart", "seating_chart"),
    ("standing flower", "standing_flower"),
    ("flower stand", "flower_stand"),
    ("couple of", "couple_of"),
    ("pair of", "pair_of"),
    ("orang-orangan", "orangorangan"),
)
_DECOR_EXTRA = frozenset(v for _, v in _MULTIWORD if v not in ("couple_of", "pair_of", "orangorangan"))

_HARD_PATTERNS = [
    re.compile(p)
    for p in (
        r"\bdeep\s*-?\s*fakes?\b",
        r"\bface\s*-?\s*swap",
        r"\bswap(?:ping)?\s+(?:the\s+|their\s+|his\s+|her\s+)?faces?\b",
        r"\b(?:tukar|ganti|ubah|edit|hapus)\s+wajah\b(?!\s+(?:baru|panggung|pelaminan|ruangan|venue|gedung))",
        r"\bmake\s+(?:me|us|him|her|them)\s+look\b",
        r"\b(?:put|add|insert|place|include)\s+(?:me|us|myself|ourselves)\b",
        r"\b(?:my|our)\s+(?:face|faces|photo|picture|selfie)\b",
        r"\b(?:wajah|muka|foto)\s+(?:saya|aku|kami|kita)\b",
    )
]


@dataclass
class _Tok:
    word: str
    poss: bool = False  # English possessive ('s / s')
    nya: bool = False  # Indonesian -nya on a body term
    boundary: bool = False


_TOKEN_RE = re.compile(r"[a-z0-9_]+(?:-[a-z0-9_]+)*(?:'s|s'|')?|[.,;:!?()\[\]\n]")
#: Indonesian reduplicated plurals ("tamu-tamu", "meja-meja") → the base word.
_REDUP_RE = re.compile(r"^([a-z]+)-\1$")


def _normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text).casefold()
    t = t.replace("’", "'").replace("‘", "'").replace("`", "'").replace("´", "'")
    for phrase, repl in _MULTIWORD:
        t = re.sub(rf"\b{re.escape(phrase)}\b", repl, t)
    return t


def _tokenize(text: str) -> list[_Tok]:
    tokens: list[_Tok] = []
    for raw in _TOKEN_RE.findall(_normalize(text)):
        if raw in ".,;:!?()[]\n":
            tokens.append(_Tok("|", boundary=True))
            continue
        poss = False
        if raw.endswith("'s"):
            raw, poss = raw[:-2], True
        elif raw.endswith("s'"):
            raw, poss = raw[:-1], True
        elif raw.endswith("'"):
            raw = raw[:-1]
        redup = _REDUP_RE.match(raw)
        if redup:
            raw = redup.group(1)
        nya = False
        if raw.endswith("nya") and raw[:-3] in _BODY_ID_NYA:
            raw, nya = raw[:-3], True
        if raw:
            tokens.append(_Tok(raw, poss=poss, nya=nya))
    return tokens


def _word(tokens: list[_Tok], i: int) -> str:
    return tokens[i].word if 0 <= i < len(tokens) and not tokens[i].boundary else ""


def _is_decor(word: str) -> bool:
    return word in _DECOR or word in _DECOR_EXTRA


def _is_compound_modifier(tokens: list[_Tok], i: int) -> bool:
    """Person word used as a modifier of a decor noun ("guest tables", "bride's chair", "meja tamu").

    English puts the modifiers first ("guest table", "bride and groom chairs", "family photo spot"),
    Indonesian puts the head noun first ("meja tamu", "meja penerima tamu", "backdrop foto pengantin",
    "meja pengantin dan keluarga"), so each order is only accepted for its own vocabulary ("flower girl"
    stays a person). In a chain the decor noun must touch a person/photo word, never a conjunction
    ("add guests and tables" still adds guests).
    """
    word = _word(tokens, i)
    if word in _PERSON_EN:
        j, steps = i + 1, 0
        while steps < 4 and (_word(tokens, j) in _PERSON_EN or _word(tokens, j) in _COORD
                             or _word(tokens, j) in _DEPICTION):
            j += 1
            steps += 1
        if _is_decor(_word(tokens, j)) and _word(tokens, j - 1) not in _COORD:
            return True
    if word in _PERSON_ID:
        k, steps = i - 1, 0
        while steps < 4 and (_word(tokens, k) in _PERSON_ID or _word(tokens, k) in _COORD
                             or _word(tokens, k) in _DEPICTION or _word(tokens, k) in _ID_MODIFIER_LINKS):
            k -= 1
            steps += 1
        if k >= 0 and (_word(tokens, k) in _DECOR_ID or _word(tokens, k) in _DECOR_EXTRA) \
                and _word(tokens, k + 1) not in _COORD:
            return True
    return False


def _is_person_ref(tokens: list[_Tok], i: int) -> bool:
    word = _word(tokens, i)
    if not word:
        return False
    if word in _PERSON_PRONOUNS:
        return True
    if word == "her":
        return not _is_decor(_word(tokens, i + 1))  # "her chair" is possessive decor
    if word not in _PERSON:
        return False
    if word in ("muka", "wajah", "face", "faces") and _is_decor(_word(tokens, i + 1)):
        return False  # "muka panggung" (front of the stage), "face wall" …
    if word in ("face", "faces") and _word(tokens, i + 1) == "of":
        j = i + 2
        while _word(tokens, j) in ("the", "a", "an", "this", "that"):
            j += 1
        if _is_decor(_word(tokens, j)):
            return False  # "the face of the stage" is its front surface
    if word in ("face", "faces"):
        prev = _word(tokens, i - 1)
        # a noun only after a determiner/possessive/verb or at the start ("the stage face the door" is a verb)
        if prev and not (prev in _SKIPPABLE or prev in _EDIT_VERBS or tokens[i - 1].poss):
            return False
    if word == "wajah" and _word(tokens, i + 1) == "baru":
        return False  # "wajah baru" = a new look
    return not _is_compound_modifier(tokens, i)


def _possessed_body(tokens: list[_Tok], i: int) -> bool:
    """Body/attire term owned by a person: "bride's dress", "her hair", "wajahnya", "rambut pengantin"."""
    word = _word(tokens, i)
    if word not in _BODY:
        return False
    if tokens[i].nya:
        return True
    prev = _word(tokens, i - 1)
    if prev in _POSSESSIVE_PRONOUNS and prev != "its":
        return True
    if prev and tokens[i - 1].poss and (prev in _PERSON or prev in _PERSON_PRONOUNS):
        return True
    nxt = _word(tokens, i + 1)
    if nxt in ("para", "si", "sang"):
        nxt = _word(tokens, i + 2)
    return nxt in _PERSON and nxt not in _FACE  # Indonesian: "rambut pengantin"


def _depicts_person(tokens: list[_Tok], i: int) -> bool:
    """A picture of a person: "photo of the bride", "foto pengantin", "the couple's photo"."""
    word = _word(tokens, i)
    if word not in _DEPICTION:
        return False
    prev = _word(tokens, i - 1)
    if prev and tokens[i - 1].poss and prev in _PERSON:
        return True
    if prev in _PURPOSE and not _is_verb(tokens, i - 1):
        return False  # "backdrop untuk foto pengantin": a backdrop for wedding photos
    if prev in _DECOR_ID or prev in _DECOR_EXTRA:
        return False  # "backdrop foto pengantin", "area foto keluarga": a decor head noun (Indonesian)
    j = i + 1
    while _word(tokens, j) in ("of", "the", "a", "an", "dari", "si", "sang", "para", "seorang"):
        j += 1
    nxt = _word(tokens, j)
    return bool(nxt) and nxt in _PERSON and not _is_decor(_word(tokens, j + 1))


def _is_verb(tokens: list[_Tok], i: int) -> bool:
    word = _word(tokens, i)
    if word not in _EDIT_VERBS:
        return False
    if word in _CLAUSE_VERBS:
        prev_i = i - 1
        return prev_i < 0 or tokens[prev_i].boundary or tokens[prev_i].word in _CLAUSE_START
    return True


def find_people_edit(text: Any) -> str | None:
    """Return the offending phrase when ``text`` asks to add/edit/remove people or faces, else ``None``."""
    if not isinstance(text, str) or not text.strip():
        return None
    norm = _normalize(text)
    for pattern in _HARD_PATTERNS:
        m = pattern.search(norm)
        if m:
            return m.group(0)
    tokens = _tokenize(text)
    n = len(tokens)

    def span(a: int, b: int) -> str:
        return " ".join(t.word for t in tokens[max(0, a) : min(n, b + 1)] if not t.boundary)

    for i in range(n):
        if tokens[i].boundary:
            continue
        word = tokens[i].word
        # R1: object of an edit verb ("add a bride", "make the groom smile", "ganti wajah")
        if _is_verb(tokens, i):
            for j in range(i + 1, min(n, i + 9)):
                tj = tokens[j]
                if tj.boundary or tj.word in _STOPS:
                    break
                if _is_verb(tokens, j) and tj.word not in _COORD:
                    break
                if _is_person_ref(tokens, j) or _possessed_body(tokens, j) or _depicts_person(tokens, j):
                    return span(i, j)
        # R2: person doing something ("tamu yang duduk", "guests dancing", "bride smiling")
        if _is_person_ref(tokens, i) or word in ("them", "her"):
            j = i + 1
            while j < n and _word(tokens, j) in _PARTICIPLE_SKIPS and j - i <= 3:
                j += 1
            action = _word(tokens, j)
            if action in _ACTIONS and not _is_decor(_word(tokens, j + 1)):
                return span(i, j)
        # R3: filled with people ("ballroom full of guests", "ruangan penuh tamu", "with people")
        if word in _WITH_WORDS:
            j = i + 1
            while j < n and _word(tokens, j) in _SKIPPABLE and j - i <= 4:
                j += 1
            if _is_person_ref(tokens, j) and _word(tokens, j) not in _PERSON_PRONOUNS:
                return span(i, j)
        # R4: faces owned by someone ("her face", "bride's face", "wajahnya", "wajah pengantin")
        if word in _FACE and _possessed_body(tokens, i):
            return span(i - 1, i + 1)
        # R5: pictures of people ("foto pengantin", "photo of the bride", "the couple's photo")
        if _depicts_person(tokens, i):
            return span(i - 1, i + 2)
        # R6: passive edits of people ("rambut pengantin dibuat pirang", "the bride's dress is changed")
        if _is_person_ref(tokens, i) or _possessed_body(tokens, i):
            j = i + 1
            while j < n and _word(tokens, j) in (_PASSIVE_SKIPS | {"pengantin", "tamu"}) and j - i <= 4:
                j += 1
            if _word(tokens, j) in _PASSIVE:
                return span(i, j)
    return None


def check_instruction(text: Any) -> None:
    """Raise ``BadRequest("safety.people_edit")`` for prompts that add/edit/remove people or faces.

    Decor vocabulary that merely mentions people ("meja tamu", "kursi pengantin", "pelaminan",
    "guest tables", "bride's chair", "groom's table runner", "for 500 guests") passes.
    """
    hit = find_people_edit(text)
    if hit is not None:
        log.info("instruction rejected by the people-edit safety check")
        raise BadRequest("safety.people_edit", details={"reason": "people_edit"})
