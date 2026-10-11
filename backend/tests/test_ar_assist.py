"""Placement assist ``POST /scenes/{id}/assist`` (rules EN/ID, Gemini function calling) + parser unit tests."""

from __future__ import annotations

import math
from collections.abc import Iterator
from typing import Any

import pytest
from conftest import API
from google.genai import errors as genai_errors
from google.genai import types
from test_ar_common import alignment_point, catalog_item, place, seed_scene

from app.ai.gemini import GeminiClient, reset_gemini
from app.core.config import get_settings, reset_settings
from app.db.models import PlacedItem, Scene
from app.services.ar import assist as A


# ---------------------------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------------------------
@pytest.fixture
def room(db: Any, owner: Any) -> dict[str, Any]:
    """20 × 30 m venue (aisle from (0, 14) to (0, -12)), arch + chandelier already placed."""
    venue, event, scene = seed_scene(db, owner.org_id, dimensions={"width_m": 20.0, "length_m": 30.0,
                                                                   "ceiling_height_m": 8.0})
    stand = catalog_item(db, owner.org_id, name="Standing Flower Putih", category="flower_stand",
                         colors=[{"hex": "#FFFFFF", "name": "white"}])
    arch = catalog_item(db, owner.org_id, name="Red Rose Arch", category="arch",
                        dimensions={"width_m": 2.4, "height_m": 2.6, "depth_m": 0.6})
    chandelier = catalog_item(db, owner.org_id, name="Crystal Chandelier", category="chandelier")
    catalog_item(db, owner.org_id, name="Concept Unicorn", category="props", is_concept=True)
    placed_arch = place(db, scene, arch, position=[0.0, 0.0, 5.0])
    placed_chandelier = place(db, scene, chandelier, position=[0.0, 5.0, 0.0])
    db.commit()
    return {"venue": venue, "event": event, "scene": scene, "stand": stand, "arch": arch, "chandelier": chandelier,
            "placed_arch": placed_arch, "placed_chandelier": placed_chandelier}


def ask(client: Any, actor: Any, scene_id: str, text: str, locale: str | None = "en") -> dict[str, Any]:
    body: dict[str, Any] = {"text": text}
    if locale:
        body["locale"] = locale
    response = client.post(f"{API}/scenes/{scene_id}/assist", json=body, headers=actor.headers)
    assert response.status_code == 200, response.text
    return response.json()


def positions(result: dict[str, Any]) -> list[list[float]]:
    return [op["item"]["position"] for op in result["ops"] if op["op"] == "item.add"]


# ---------------------------------------------------------------------------------------------
# rules (no Gemini key in tests)
# ---------------------------------------------------------------------------------------------
def test_en_flower_stands_at_aisle_start(client: Any, owner: Any, db: Any, room: dict[str, Any]) -> None:
    result = ask(client, owner, room["scene"].id, "two flower stands at the start of the aisle")
    assert result["source"] == "rules" and result["model"] is None and result["warnings"] == []
    assert result["scene_id"] == room["scene"].id and result["revision"] == 0
    assert positions(result) == [[-1.15, 0.0, 14.0], [1.15, 0.0, 14.0]]
    for op in result["ops"]:
        item = op["item"]
        assert item["catalog_item_id"] == room["stand"].id and item["space"] == "venue3d"
        assert item["rotation"] == [0.0, 0.0, 0.0, 1.0] and item["scale"] == [1.0, 1.0, 1.0]
        assert item["anchor"] == "aisle_start" and item["quantity"] == 1 and len(item["id"]) == 32
        assert op["name"] == "Standing Flower Putih" and op["category"] == "flower_stand" and op["op_id"]
        assert op["summary"] == "Add 2 × Standing Flower Putih at the start of the aisle"
    assert result["explanation"] == (
        "Proposed changes: Add 2 × Standing Flower Putih at the start of the aisle. Review them, then apply.")
    # proposals only: nothing was applied
    db.expire_all()
    assert db.get(Scene, room["scene"].id).revision == 0
    assert db.query(PlacedItem).filter_by(scene_id=room["scene"].id).count() == 2


def test_id_flower_stands_at_aisle_start(client: Any, owner: Any, room: dict[str, Any]) -> None:
    result = ask(client, owner, room["scene"].id, "dua standing flower di awal aisle", locale="id")
    assert positions(result) == [[-1.15, 0.0, 14.0], [1.15, 0.0, 14.0]]
    assert result["ops"][0]["summary"] == "Tambah 2 × Standing Flower Putih di awal aisle"
    assert result["explanation"].startswith("Usulan perubahan: Tambah 2 × Standing Flower Putih di awal aisle")


def test_default_locale_comes_from_the_user(client: Any, owner: Any, room: dict[str, Any]) -> None:
    result = ask(client, owner, room["scene"].id, "tambahkan sebuah standing bunga di awal aisle", locale=None)
    assert result["ops"][0]["summary"] == "Tambah 1 × Standing Flower Putih di awal aisle"  # owner locale: id
    assert positions(result) == [[-1.15, 0.0, 14.0]]


def test_anchor_from_alignment_points(client: Any, owner: Any, db: Any, room: dict[str, Any]) -> None:
    alignment_point(db, room["venue"], "Aisle start", [3.0, 0.0, 10.0])
    alignment_point(db, room["venue"], "Pelaminan", [3.0, 0.0, -10.0])
    db.commit()
    result = ask(client, owner, room["scene"].id, "add two flower stands at the beginning of the aisle")
    assert positions(result) == [[1.85, 0.0, 10.0], [4.15, 0.0, 10.0]]
    result = ask(client, owner, room["scene"].id, "dua standing flower di awal aisle", locale="id")
    assert positions(result) == [[1.85, 0.0, 10.0], [4.15, 0.0, 10.0]]


def test_custom_point_label_and_item_anchor(client: Any, owner: Any, db: Any, room: dict[str, Any]) -> None:
    alignment_point(db, room["venue"], "Photo corner", [-6.0, 0.0, 8.0])
    db.commit()
    result = ask(client, owner, room["scene"].id, "put a flower stand near the photo corner")
    assert positions(result) == [[-6.0, 0.0, 8.0]]
    assert "near “Photo corner”" in result["ops"][0]["summary"]
    result = ask(client, owner, room["scene"].id, "put two flower stands next to the arch")
    assert positions(result) == [[-1.65, 0.0, 5.0], [1.65, 0.0, 5.0]]


def test_stage_offset_and_hanging_items(client: Any, owner: Any, room: dict[str, Any]) -> None:
    result = ask(client, owner, room["scene"].id, "add 2 flower stands 2 meters in front of the pelaminan")
    assert positions(result) == [[-0.4, 0.0, -11.25], [0.4, 0.0, -11.25]]
    result = ask(client, owner, room["scene"].id, "add a chandelier in the middle of the room")
    assert positions(result) == [[0.0, 6.7, 0.0]]  # 8 m ceiling − 1 m chandelier − 0.3 m


def test_multi_clause_request(client: Any, owner: Any, room: dict[str, Any]) -> None:
    text = "add an arch and two flower stands at the start of the aisle, then remove the chandelier"
    result = ask(client, owner, room["scene"].id, text)
    kinds = [op["op"] for op in result["ops"]]
    assert kinds == ["item.add", "item.add", "item.add", "item.remove"]
    assert result["ops"][0]["item"]["catalog_item_id"] == room["arch"].id
    assert result["ops"][0]["item"]["position"] == [0.0, 0.0, 14.0]  # arches span the aisle
    assert result["ops"][3]["item_id"] == room["placed_chandelier"].id
    assert len({op["op_id"] for op in result["ops"]}) == 4


@pytest.mark.parametrize(
    ("text", "locale", "summary"),
    [
        ("move the arch 1 meter left", "en", "Move Red Rose Arch 1 m to the left"),
        ("geser gapura 1 meter ke kiri", "id", "Geser Red Rose Arch 1 m ke kiri"),
        ("please shift the arch 100 cm to the left", "en", "Move Red Rose Arch 1 m to the left"),
    ],
)
def test_move_left(client: Any, owner: Any, room: dict[str, Any], text: str, locale: str, summary: str) -> None:
    result = ask(client, owner, room["scene"].id, text, locale=locale)
    assert [op["op"] for op in result["ops"]] == ["item.update"]
    op = result["ops"][0]
    assert op["item_id"] == room["placed_arch"].id and op["patch"]["position"] == [-1.0, 0.0, 5.0]
    assert op["patch"]["rotation"] is None and op["summary"] == summary


def test_move_forward_and_rotate(client: Any, owner: Any, room: dict[str, Any]) -> None:
    result = ask(client, owner, room["scene"].id, "move the arch half a meter toward the stage")
    assert result["ops"][0]["patch"]["position"] == [0.0, 0.0, 4.5]
    result = ask(client, owner, room["scene"].id, "majukan gapura 2 meter", locale="id")
    assert result["ops"][0]["patch"]["position"] == [0.0, 0.0, 3.0]
    result = ask(client, owner, room["scene"].id, "rotate the arch 90 degrees")
    rotation = result["ops"][0]["patch"]["rotation"]
    assert rotation == pytest.approx([0.0, math.sqrt(0.5), 0.0, math.sqrt(0.5)], abs=1e-5)
    assert result["ops"][0]["summary"] == "Rotate Red Rose Arch by 90°"
    result = ask(client, owner, room["scene"].id, "make the arch face the stage")
    assert result["ops"][0]["patch"]["rotation"] == pytest.approx([0.0, 1.0, 0.0, 0.0], abs=1e-5)
    result = ask(client, owner, room["scene"].id, "move the arch 1 m to the right and rotate it 90 degrees")
    assert [op["op"] for op in result["ops"]] == ["item.update", "item.update"]
    assert result["ops"][0]["patch"]["position"] == [1.0, 0.0, 5.0]
    assert result["ops"][1]["item_id"] == room["placed_arch"].id and result["ops"][1]["patch"]["rotation"]


@pytest.mark.parametrize(("text", "locale"), [("remove the chandelier", "en"), ("hapus lampu gantung", "id"),
                                               ("tolong singkirkan chandeliernya", "id")])
def test_remove(client: Any, owner: Any, room: dict[str, Any], text: str, locale: str) -> None:
    result = ask(client, owner, room["scene"].id, text, locale=locale)
    assert [(op["op"], op["item_id"]) for op in result["ops"]] == [("item.remove", room["placed_chandelier"].id)]


def test_plural_and_qualified_references(client: Any, owner: Any, db: Any, room: dict[str, Any]) -> None:
    left = place(db, room["scene"], room["stand"], position=[-1.0, 0.0, 10.0])
    right = place(db, room["scene"], room["stand"], position=[1.0, 0.0, 10.0])
    db.commit()
    result = ask(client, owner, room["scene"].id, "remove all flower stands")
    assert {op["item_id"] for op in result["ops"]} == {left.id, right.id}
    result = ask(client, owner, room["scene"].id, "remove the left flower stand")
    assert [op["item_id"] for op in result["ops"]] == [left.id]
    result = ask(client, owner, room["scene"].id, "hapus standing bunga kanan", locale="id")
    assert [op["item_id"] for op in result["ops"]] == [right.id]
    result = ask(client, owner, room["scene"].id, "remove the flower stand")
    assert len(result["ops"]) == 1 and [w["code"] for w in result["warnings"]] == ["ar.assist.ambiguous"]


def test_side_words_qualify_or_direct(client: Any, owner: Any, db: Any, room: dict[str, Any]) -> None:
    left = place(db, room["scene"], room["stand"], position=[-1.0, 0.0, 10.0])
    right = place(db, room["scene"], room["stand"], position=[1.0, 0.0, 10.0])
    db.commit()
    result = ask(client, owner, room["scene"].id, "move the left flower stand forward 1 m")
    assert [(op["item_id"], op["patch"]["position"]) for op in result["ops"]] == [(left.id, [-1.0, 0.0, 9.0])]
    result = ask(client, owner, room["scene"].id, "geser standing bunga kiri ke kanan 1 meter", locale="id")
    assert [(op["item_id"], op["patch"]["position"]) for op in result["ops"]] == [(left.id, [0.0, 0.0, 10.0])]
    result = ask(client, owner, room["scene"].id, "move the right flower stand left")
    assert [(op["item_id"], op["patch"]["position"]) for op in result["ops"]] == [(right.id, [0.5, 0.0, 10.0])]
    result = ask(client, owner, room["scene"].id, "rotate the arch 45 degrees to the right")
    half = math.radians(-45) / 2
    assert result["ops"][0]["patch"]["rotation"] == pytest.approx([0.0, math.sin(half), 0.0, math.cos(half)],
                                                                  abs=1e-5)


@pytest.mark.parametrize(("text", "locale", "preset"), [
    ("switch to day lighting", "en", "day"),
    ("evening mode please", "en", "evening"),
    ("ganti ke suasana malam", "id", "evening"),
])
def test_lighting(client: Any, owner: Any, room: dict[str, Any], text: str, locale: str, preset: str) -> None:
    result = ask(client, owner, room["scene"].id, text, locale=locale)
    assert [(op["op"], op["preset"]) for op in result["ops"]] == [("lighting.set", preset)]


def test_locked_items_unknown_items_and_catalog_misses(client: Any, owner: Any, db: Any,
                                                      room: dict[str, Any]) -> None:
    room["placed_arch"].locked = True
    db.commit()
    result = ask(client, owner, room["scene"].id, "move the arch 1 meter left")
    assert result["ops"] == [] and [w["code"] for w in result["warnings"]] == ["ar.assist.item_locked"]
    result = ask(client, owner, room["scene"].id, "remove the arch")
    assert result["ops"] == [] and result["warnings"][0]["code"] == "ar.assist.item_locked"
    result = ask(client, owner, room["scene"].id, "move the piano 1 meter left")
    assert result["ops"] == [] and result["warnings"][0]["code"] == "ar.assist.item_not_found"
    result = ask(client, owner, room["scene"].id, "add three unicorns")  # concept items are never proposed
    assert result["ops"] == [] and result["warnings"][0]["code"] == "ar.assist.no_catalog_match"
    assert result["explanation"].startswith("I could not find a placement request")
    result = ask(client, owner, room["scene"].id, "hello there")
    assert result["ops"] == [] and result["warnings"] == []


def test_count_limit_and_room_clamping(client: Any, owner: Any, room: dict[str, Any]) -> None:
    result = ask(client, owner, room["scene"].id, "add 50 flower stands along the aisle")
    assert len(result["ops"]) == A.MAX_ADD_COUNT
    assert "ar.assist.count_limited" in [w["code"] for w in result["warnings"]]
    for x, _y, z in positions(result):
        assert -10.0 <= x <= 10.0 and -15.0 <= z <= 15.0
    result = ask(client, owner, room["scene"].id, "add a flower stand 40 meters in front of the stage")
    (x, _y, z), = positions(result)
    assert z == pytest.approx(14.65)  # clamped inside the 30 m room


def test_assumed_layout_without_venue_data(client: Any, owner: Any, db: Any) -> None:
    _venue, _event, scene = seed_scene(db, owner.org_id, dimensions={})
    catalog_item(db, owner.org_id, name="Standing Flower Putih", category="flower_stand")
    db.commit()
    result = ask(client, owner, scene.id, "two flower stands at the start of the aisle")
    assert positions(result) == [[-1.15, 0.0, 5.0], [1.15, 0.0, 5.0]]
    assert [w["code"] for w in result["warnings"]] == ["ar.assist.assumed_layout"]


def test_permissions_and_validation(client: Any, owner: Any, other_org: Any, make_member: Any,
                                    room: dict[str, Any]) -> None:
    url = f"{API}/scenes/{room['scene'].id}/assist"
    body = {"text": "remove the chandelier"}
    for role, expected in (("designer", 200), ("sales", 403), ("crew", 403)):
        response = client.post(url, json=body, headers=make_member(role).headers)
        assert response.status_code == expected, (role, response.text)
    assert client.post(url, json=body, headers=other_org.headers).status_code == 404
    assert client.post(url, json=body).status_code == 401
    assert client.post(f"{API}/scenes/{'f' * 32}/assist", json=body, headers=owner.headers).status_code == 404
    for bad in ({"text": ""}, {"text": "   "}, {"text": "x" * 501}, {"text": "ok", "extra": 1}, {"locale": "en"},
                {"text": "ok", "locale": "fr"}):
        response = client.post(url, json=bad, headers=owner.headers)
        assert response.status_code == 422, bad
        assert response.json()["error"]["code"] == "validation_error"


# ---------------------------------------------------------------------------------------------
# Gemini function calling (scripted fake SDK client)
# ---------------------------------------------------------------------------------------------
class _FakeModels:
    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, *, model: str, contents: list[Any], config: Any) -> Any:
        self.calls.append({"model": model, "contents": list(contents), "config": config})
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class _FakeClient:
    def __init__(self, script: list[Any]) -> None:
        self.models = _FakeModels(script)


def _text(text: str) -> types.GenerateContentResponse:
    return types.GenerateContentResponse(candidates=[types.Candidate(
        content=types.Content(role="model", parts=[types.Part.from_text(text=text)]), finish_reason="STOP")])


def _calls(*calls: tuple[str, dict[str, Any]]) -> types.GenerateContentResponse:
    parts = [types.Part(function_call=types.FunctionCall(name=n, args=a, id=f"c{i}")) for i, (n, a) in enumerate(calls)]
    return types.GenerateContentResponse(candidates=[types.Candidate(
        content=types.Content(role="model", parts=parts), finish_reason="STOP")])


@pytest.fixture
def gemini(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    reset_settings()
    holder: dict[str, Any] = {}

    def install(script: list[Any]) -> _FakeClient:
        fake = _FakeClient(script)
        reset_gemini(GeminiClient(client_factory=lambda key: fake, sleep=lambda s: None))
        holder["fake"] = fake
        return fake

    yield install
    reset_gemini()


def test_gemini_function_calls_become_proposals(client: Any, owner: Any, room: dict[str, Any], gemini: Any) -> None:
    fake = gemini([
        _calls(("add_items", {"query": "white flower stand", "count": 2, "anchor": "aisle_start"}),
               ("remove_item", {"item_ref": "chandelier"})),
        _calls(("set_lighting", {"preset": "day"}), ("move_item", {"item_ref": "arch", "dx": -1, "dz": 0})),
        _text('{"explanation": "Dua standing flower di awal aisle, chandelier dihapus."}'),
    ])
    result = ask(client, owner, room["scene"].id, "taruh 2 standing flower di awal aisle dan hapus chandelier",
                 locale="id")
    assert result["source"] == "gemini" and result["model"] == get_settings().GEMINI_MODEL_FLASH
    assert result["explanation"] == "Dua standing flower di awal aisle, chandelier dihapus."
    assert [op["op"] for op in result["ops"]] == ["item.add", "item.add", "item.remove", "lighting.set",
                                                  "item.update"]
    assert positions(result) == [[-1.15, 0.0, 14.0], [1.15, 0.0, 14.0]]
    assert result["ops"][4]["patch"]["position"] == [-1.0, 0.0, 5.0]
    first_call = fake.models.calls[0]
    assert first_call["model"] == get_settings().GEMINI_MODEL_FLASH
    prompt = first_call["contents"][0].parts[-1].text
    assert "awal aisle" in prompt and room["placed_arch"].id in prompt  # scene context, no images
    declared = {d.name for t in first_call["config"].tools for d in t.function_declarations}
    assert declared == {"add_items", "move_item", "remove_item", "set_lighting"}


def test_gemini_errors_fall_back_to_rules(client: Any, owner: Any, room: dict[str, Any], gemini: Any) -> None:
    gemini([genai_errors.ClientError(404, {"error": {"code": 404, "message": "no model", "status": "NOT_FOUND"}})])
    result = ask(client, owner, room["scene"].id, "remove the chandelier")
    assert result["source"] == "rules" and result["ops"][0]["item_id"] == room["placed_chandelier"].id


def test_gemini_without_calls_uses_rules_when_they_understand(client: Any, owner: Any, room: dict[str, Any],
                                                             gemini: Any) -> None:
    gemini([_text('{"explanation": "Nothing to do."}')])
    result = ask(client, owner, room["scene"].id, "remove the chandelier")
    assert result["source"] == "rules" and len(result["ops"]) == 1
    gemini([_text('{"explanation": "This is not a decor request."}')])
    result = ask(client, owner, room["scene"].id, "what time is it")
    assert result["source"] == "gemini" and result["ops"] == []
    assert result["explanation"] == "This is not a decor request."


def test_gemini_disabled_by_the_organization(client: Any, owner: Any, room: dict[str, Any], gemini: Any) -> None:
    fake = gemini([])
    response = client.patch(f"{API}/org", json={"settings": {"gemini_mode": "off"}}, headers=owner.headers)
    assert response.status_code == 200, response.text
    result = ask(client, owner, room["scene"].id, "remove the chandelier")
    assert result["source"] == "rules" and fake.models.calls == []


def test_gemini_bad_tool_arguments_are_harmless(client: Any, owner: Any, room: dict[str, Any], gemini: Any) -> None:
    gemini([
        _calls(("add_items", {"query": "nothing like this", "count": "many", "anchor": 5}),
               ("move_item", {"item_ref": None, "dx": "far"}), ("set_lighting", {"preset": "disco"})),
        _text('{"explanation": "Done."}'),
    ])
    result = ask(client, owner, room["scene"].id, "do something odd")
    assert result["ops"] == [] and result["source"] == "gemini"
    assert {w["code"] for w in result["warnings"]} == {"ar.assist.no_catalog_match", "ar.assist.item_not_found"}


# ---------------------------------------------------------------------------------------------
# unit tests
# ---------------------------------------------------------------------------------------------
def test_fold_and_split_clauses() -> None:
    assert A.fold("Café – “Pelaminan” 90°") == "cafe pelaminan 90 deg"
    assert A.split_clauses("add an arch and two flower stands; then remove the chandelier") == [
        "add an arch", "two flower stands", "remove the chandelier"]
    assert A.split_clauses("pasang gapura dan dua standing bunga, lalu hapus lampu gantung") == [
        "pasang gapura", "dua standing bunga", "hapus lampu gantung"]
    assert A.split_clauses("add a black and white arch") == ["add a black and white arch"]


@pytest.mark.parametrize(("clause", "intent"), [
    ("two flower stands at the start of the aisle", "add"),
    ("dua standing flower di awal aisle", "add"),
    ("move the arch 1 meter left", "move"),
    ("geser gapura 1 meter ke kiri", "move"),
    ("remove the chandelier", "remove"),
    ("hapus lampu gantung", "remove"),
    ("rotate the arch 90 degrees", "rotate"),
    ("make the arch face the entrance", "face"),
    ("switch to evening lighting", "lighting"),
    ("ganti ke suasana malam", "lighting"),
    ("hello there", None),
])
def test_detect_intent(clause: str, intent: str | None) -> None:
    assert A.detect_intent(A.fold(clause)) == intent


def test_counts_and_distances() -> None:
    assert A.parse_count("two flower stands")[0] == 2
    assert A.parse_count("dua pasang standing bunga")[0] == 4
    assert A.parse_count("a pair of flower stands")[0] == 2
    assert A.parse_count("sepasang gapura")[0] == 2
    assert A.parse_count("flower stands") == (None, "flower stands")
    assert A.parse_distance("move it 50 cm left")[0] == pytest.approx(0.5)
    assert A.parse_distance("geser setengah meter")[0] == pytest.approx(0.5)
    assert A.parse_distance("half a meter forward")[0] == pytest.approx(0.5)
    assert A.parse_distance("1,5 m ke kanan")[0] == pytest.approx(1.5)
    assert A.parse_distance("dua meja") == (None, "dua meja")
    assert A.category_of("standing bunga putih") == "flower_stand"
    assert A.category_of("lampu gantung kristal") == "chandelier"
    assert A.category_of("gapura mawar") == "arch"
    assert A.classify_anchor("the start of the aisle") == "aisle_start"
    assert A.classify_anchor("ujung aisle") == "aisle_end"
    assert A.classify_anchor("pintu masuk") == "entrance"
    assert A.classify_anchor("tengah ruangan") == "center"
    assert A.classify_anchor("photo corner") is None
    assert A.fmt_num(0.5, "id") == "0,5" and A.fmt_num(1.0, "en") == "1"
    assert A.side_direction("move the arch left") == (-1.0, "move the arch")
    assert A.side_direction("move the left stand forward") == (0.0, "move the left stand forward")
    assert A.side_direction("geser standing bunga kiri ke kanan") == (1.0, "geser standing bunga kiri")
    assert A.side_direction("move the right stand to the left") == (-1.0, "move the right stand")


def test_quaternions_and_facing() -> None:
    assert A.yaw_quat(0) == [0.0, 0.0, 0.0, 1.0]
    q90 = A.yaw_quat(90)
    assert A.quat_mul(q90, q90) == pytest.approx(A.yaw_quat(180), abs=1e-6)
    assert A.quat_mul([0, 0, 0, 1], q90) == pytest.approx(q90, abs=1e-6)
    assert A.facing_yaw(1.0, 0.0) == pytest.approx(90.0) and A.facing_yaw(0.0, -1.0) == pytest.approx(180.0)


def test_room_from_twin_and_layouts() -> None:
    meta = {"bounds": {"min": [0, 0, 0], "max": [10, 4, 20]},
            "to_venue": [1, 0, 0, -5, 0, 1, 0, 0, 0, 0, 1, -10, 0, 0, 0, 1]}
    room, ceiling = A.room_from_twin(meta)
    assert (room.min_x, room.max_x, room.min_z, room.max_z) == (-5, 5, -10, 10) and ceiling == 4
    assert A.room_from_twin({"bounds": [[0, 0, 0], [0.1, 1, 0.1]]}) == (None, None)
    assert A.room_from_twin({"bounds": "nope"}) == (None, None)
    layout = A.build_layout([], room, ceiling)
    assert layout.start == (0.0, 9.0) and layout.end == (0.0, -7.0) and layout.right == (1.0, 0.0)
    start_only = A.NamedPoint("Entrance", 2.0, 0.0, 6.0, "entrance", frozenset({"entrance"}))
    layout = A.build_layout([start_only], None, None)
    assert layout.start == (2.0, 6.0) and layout.end == (2.0, -4.0) and layout.source == "points"
    end_point = A.NamedPoint("Stage", 10.0, 0.0, 6.0, "stage", frozenset({"stage"}))
    layout = A.build_layout([start_only, end_point], None, None)  # aisle along +X
    assert layout.direction == (1.0, 0.0) and layout.right == (0.0, 1.0)
    assert A.build_layout([], None, None).assumed is True
