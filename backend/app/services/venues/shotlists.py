"""Guided capture shot lists per event type (DV-FR-01) with empty-venue guidance (DV-FR-03).

``shot_list(event_type)`` returns ``{"event_type", "guidance": {en, id}, "shots": [...]}``; every shot is
``{shot_type, title: {en, id}, tips: {en, id}, required, min_photos}`` in capture order. Tips say where to
stand and repeat the capture basics (chest height ≈ 1.5 m, landscape, level horizon, floor and ceiling edge
in frame, empty venue – people are blurred automatically) so each step works on its own on a phone.
"""

from __future__ import annotations

from typing import Any

from app.core.enums import EventType, ShotType

GUIDANCE: dict[str, str] = {
    "en": (
        "Photograph the venue empty – before guests, crew or decor arrive – so previews show the real space. "
        "For every shot hold the phone at chest height (about 1.5 m), in landscape, with the horizon level, "
        "and keep the floor and the ceiling edge in the frame. People who still appear in a photo are blurred "
        "automatically before anything is processed or stored. Photos from your gallery can be uploaded too."
    ),
    "id": (
        "Foto venue dalam keadaan kosong – sebelum tamu, kru, atau dekorasi datang – agar pratinjau menampilkan "
        "ruang yang sebenarnya. Untuk setiap foto, pegang ponsel setinggi dada (sekitar 1,5 m), posisi lanskap, "
        "horizon lurus, dan pastikan lantai serta tepi plafon ikut terlihat. Orang yang masih terfoto akan "
        "diburamkan otomatis sebelum foto diproses atau disimpan. Foto dari galeri juga dapat diunggah."
    ),
}

_BASICS = {
    "en": (
        " Hold the phone at chest height (about 1.5 m), in landscape, horizon level, with the floor and the "
        "ceiling edge in the frame. Capture the venue empty – people are blurred automatically."
    ),
    "id": (
        " Pegang ponsel setinggi dada (sekitar 1,5 m), posisi lanskap, horizon lurus, dengan lantai dan tepi "
        "plafon terlihat. Ambil saat venue kosong – orang akan diburamkan otomatis."
    ),
}


def _shot(title_en: str, title_id: str, where_en: str, where_id: str, *, basics: bool = True,
          min_photos: int = 1) -> dict[str, Any]:
    return {
        "title": {"en": title_en, "id": title_id},
        "tips": {
            "en": where_en + (_BASICS["en"] if basics else ""),
            "id": where_id + (_BASICS["id"] if basics else ""),
        },
        "min_photos": min_photos,
    }


#: Default title/tips per shot type (event lists may override them).
SHOTS: dict[str, dict[str, Any]] = {
    ShotType.entrance: _shot(
        "Entrance", "Pintu masuk",
        "Stand 4–6 m in front of the entrance and face it straight on, so the whole doorway, the walls beside it "
        "and the floor in front of it are visible.",
        "Berdirilah 4–6 m di depan pintu masuk dan menghadap lurus, sehingga seluruh pintu, dinding di sampingnya, "
        "dan lantai di depannya terlihat.",
    ),
    ShotType.aisle: _shot(
        "Aisle", "Aisle (jalur pengantin)",
        "Stand at the start of the aisle where the couple will walk in, in the middle, looking toward the "
        "pelaminan or stage so the full length of the aisle is visible.",
        "Berdirilah di awal aisle tempat pengantin masuk, tepat di tengah, menghadap pelaminan atau panggung "
        "sehingga seluruh panjang aisle terlihat.",
    ),
    ShotType.pelaminan: _shot(
        "Pelaminan / main stage", "Pelaminan / panggung utama",
        "Stand in the middle of the room 6–10 m from the pelaminan and face it straight on; include the full width "
        "of the platform, the wall behind it and some floor in front of it.",
        "Berdirilah di tengah ruangan 6–10 m dari pelaminan dan menghadap lurus; sertakan seluruh lebar panggung, "
        "dinding di belakangnya, dan sebagian lantai di depannya.",
    ),
    ShotType.stage: _shot(
        "Stage", "Panggung",
        "Stand in the centre of the audience area and face the stage straight on; include the whole stage, the wall "
        "or screen behind it and the floor in front of it.",
        "Berdirilah di tengah area penonton dan menghadap panggung lurus; sertakan seluruh panggung, dinding atau "
        "layar di belakangnya, dan lantai di depannya.",
    ),
    ShotType.ceiling: _shot(
        "Ceiling", "Plafon",
        "Stand in the centre of the room and tilt the phone up about 45°, so the ceiling, its hooks or rigging "
        "points, chandeliers and the top of the walls are visible. Keep the phone in landscape and the room's "
        "centre line straight up the frame. Capture the venue empty – people are blurred automatically.",
        "Berdirilah di tengah ruangan dan miringkan ponsel ke atas sekitar 45°, sehingga plafon, kait atau titik "
        "gantung, lampu gantung, dan bagian atas dinding terlihat. Tetap posisi lanskap dan garis tengah ruangan "
        "lurus ke atas. Ambil saat venue kosong – orang akan diburamkan otomatis.",
        basics=False,
    ),
    ShotType.guest_tables: _shot(
        "Guest tables", "Meja tamu",
        "Stand in a corner of the seating area and capture the floor where the guest tables will stand, with the "
        "side walls; take a second photo from the opposite corner.",
        "Berdirilah di salah satu sudut area meja tamu dan foto lantai tempat meja tamu akan diletakkan beserta "
        "dinding sampingnya; ambil foto kedua dari sudut seberangnya.",
        min_photos=2,
    ),
    ShotType.photo_booth: _shot(
        "Photo booth spot", "Area photo booth",
        "Stand 3–4 m in front of the wall or corner planned for the photo booth and face it straight on; include "
        "the floor in front of it and the wall up to the ceiling edge.",
        "Berdirilah 3–4 m di depan dinding atau sudut yang direncanakan untuk photo booth dan menghadap lurus; "
        "sertakan lantai di depannya dan dinding hingga tepi plafon.",
    ),
    ShotType.backdrop: _shot(
        "Backdrop wall", "Dinding backdrop",
        "Stand 4–6 m from the wall where the backdrop will stand and face it straight on; include the full width "
        "of the wall and the floor in front of it.",
        "Berdirilah 4–6 m dari dinding tempat backdrop akan dipasang dan menghadap lurus; sertakan seluruh lebar "
        "dinding dan lantai di depannya.",
    ),
    ShotType.seating: _shot(
        "Seating area", "Area duduk",
        "Stand at the back of the hall, behind the last row of seats, facing the stage, so the whole seating floor "
        "is visible.",
        "Berdirilah di bagian belakang ruangan, di belakang baris kursi terakhir, menghadap panggung, sehingga "
        "seluruh area duduk terlihat.",
    ),
    ShotType.registration: _shot(
        "Registration desk", "Meja registrasi / penerima tamu",
        "Stand in the foyer 3–5 m from the spot planned for the registration desk and face it; include the floor, "
        "the wall behind it and the way guests arrive.",
        "Berdirilah di foyer 3–5 m dari lokasi meja registrasi dan menghadap ke sana; sertakan lantai, dinding di "
        "belakangnya, dan arah kedatangan tamu.",
    ),
    ShotType.booth_area: _shot(
        "Booth area", "Area booth",
        "Stand in the aisle at one corner of the booth plot so the whole floor plot and the nearby columns or walls "
        "are visible; take a second photo from the opposite corner.",
        "Berdirilah di lorong pada salah satu sudut lahan booth sehingga seluruh lahan dan kolom atau dinding di "
        "dekatnya terlihat; ambil foto kedua dari sudut seberangnya.",
        min_photos=2,
    ),
    ShotType.window_display: _shot(
        "Window display", "Etalase",
        "Stand outside 2–3 m from the shop window and face it straight on; include the whole window frame, the "
        "display floor and the entrance next to it. Shoot slightly from the side if reflections are strong.",
        "Berdirilah di luar 2–3 m dari etalase dan menghadap lurus; sertakan seluruh bingkai etalase, lantai "
        "display, dan pintu masuk di sebelahnya. Ambil sedikit dari samping jika pantulan kaca kuat.",
    ),
    ShotType.room: _shot(
        "Whole room", "Seluruh ruangan",
        "Stand in a corner or in the doorway and capture as much of the room as possible – floor, walls and "
        "ceiling edge; take a second photo from the opposite corner.",
        "Berdirilah di sudut ruangan atau di ambang pintu dan foto sebanyak mungkin bagian ruangan – lantai, "
        "dinding, dan tepi plafon; ambil foto kedua dari sudut seberangnya.",
        min_photos=2,
    ),
    ShotType.general: _shot(
        "General view", "Tampak umum",
        "Stand at the back of the venue near the main entrance and capture the whole space; add any area that the "
        "other shots do not cover.",
        "Berdirilah di bagian belakang venue dekat pintu utama dan foto seluruh ruangan; tambahkan area yang belum "
        "tercakup oleh foto lainnya.",
    ),
}

#: Event-specific titles/tips (shot type → override).
_OVERRIDES: dict[str, dict[str, dict[str, Any]]] = {
    EventType.sangjit: {
        ShotType.backdrop: _shot(
            "Sangjit backdrop & gift table", "Backdrop & meja seserahan sangjit",
            "Stand 4–6 m from the wall where the sangjit backdrop and the gift table will stand and face it "
            "straight on; include the full wall width and the floor in front of it.",
            "Berdirilah 4–6 m dari dinding tempat backdrop dan meja seserahan sangjit akan diletakkan dan menghadap "
            "lurus; sertakan seluruh lebar dinding dan lantai di depannya.",
        ),
    },
    EventType.birthday: {
        ShotType.backdrop: _shot(
            "Party backdrop", "Backdrop pesta",
            "Stand 3–5 m from the wall where the party backdrop and cake table will stand and face it straight on; "
            "include the full wall width and the floor in front of it.",
            "Berdirilah 3–5 m dari dinding tempat backdrop pesta dan meja kue akan diletakkan dan menghadap lurus; "
            "sertakan seluruh lebar dinding dan lantai di depannya.",
        ),
    },
    EventType.interior: {
        # The interior "window" shot uses the window_display shot type (ShotType has no plain "window").
        ShotType.window_display: _shot(
            "Windows", "Jendela",
            "Stand on the opposite side of the room and face the main window wall straight on; include the whole "
            "window, the curtain rail and the floor below it. Avoid shooting straight into bright sunlight.",
            "Berdirilah di sisi seberang ruangan dan menghadap dinding jendela utama secara lurus; sertakan seluruh "
            "jendela, rel gorden, dan lantai di bawahnya. Hindari memotret langsung ke arah sinar matahari terang.",
        ),
    },
}

_WEDDING = [
    (ShotType.entrance, True),
    (ShotType.aisle, True),
    (ShotType.pelaminan, True),
    (ShotType.ceiling, True),
    (ShotType.guest_tables, True),
    (ShotType.photo_booth, True),
    (ShotType.general, False),
]
_CORPORATE = [
    (ShotType.registration, True),
    (ShotType.stage, True),
    (ShotType.seating, True),
    (ShotType.ceiling, True),
    (ShotType.backdrop, True),
    (ShotType.booth_area, True),
]

#: Ordered ``(shot_type, required)`` per event type.
SHOT_LISTS: dict[str, list[tuple[str, bool]]] = {
    EventType.wedding: _WEDDING,
    EventType.engagement: _WEDDING,
    EventType.sangjit: [
        (ShotType.entrance, True),
        (ShotType.backdrop, True),
        (ShotType.guest_tables, True),
        (ShotType.ceiling, True),
    ],
    EventType.corporate: _CORPORATE,
    EventType.product_launch: _CORPORATE,
    EventType.exhibition: [(ShotType.booth_area, True), (ShotType.entrance, True), (ShotType.ceiling, True)],
    EventType.retail: [(ShotType.window_display, True), (ShotType.entrance, True), (ShotType.room, True)],
    EventType.interior: [(ShotType.room, True), (ShotType.window_display, True)],
    EventType.birthday: [
        (ShotType.backdrop, True),
        (ShotType.guest_tables, True),
        (ShotType.entrance, True),
        (ShotType.photo_booth, True),
    ],
    EventType.other: [(ShotType.general, True)],
}


def shot_list(event_type: str) -> dict[str, Any]:
    """Ordered shot list of *event_type* (``KeyError`` for unknown types)."""
    key = EventType(event_type)
    overrides = _OVERRIDES.get(key, {})
    shots = []
    for shot_type, required in SHOT_LISTS[key]:
        spec = overrides.get(shot_type) or SHOTS[shot_type]
        shots.append(
            {
                "shot_type": str(shot_type),
                "title": dict(spec["title"]),
                "tips": dict(spec["tips"]),
                "required": bool(required),
                "min_photos": int(spec["min_photos"]),
            }
        )
    return {"event_type": str(key), "guidance": dict(GUIDANCE), "shots": shots}


__all__ = ["GUIDANCE", "SHOTS", "SHOT_LISTS", "shot_list"]
