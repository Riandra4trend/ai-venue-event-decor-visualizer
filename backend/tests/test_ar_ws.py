"""Live sync WebSocket ``/api/v1/ws/scenes/{scene_id}`` (ARCHITECTURE §5.9, DV-FR-106)."""

from __future__ import annotations

import time
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

import pytest
from conftest import API
from starlette.websockets import WebSocketDisconnect
from test_ar_common import (
    add_scene,
    asset_for,
    catalog_item,
    place,
    seed_scene,
    share_link,
    voter_for,
    ws_quiet,
    ws_recv,
    ws_recv_type,
)

from app.core.timeutil import utcnow
from app.db.models import PlacedItem, Scene, SceneVersion
from app.services.ar import live


def ws_url(scene_id: str, **params: Any) -> str:
    query = urlencode({k: v for k, v in params.items() if v is not None})
    return f"{API}/ws/scenes/{scene_id}" + (f"?{query}" if query else "")


def vendor(actor: Any, **extra: Any) -> dict[str, Any]:
    return {"access_token": actor.access_token, "org_id": actor.org_id, **extra}


@pytest.fixture
def live_scene(db: Any, owner: Any) -> dict[str, Any]:
    venue, event, scene = seed_scene(db, owner.org_id, status="client_visible")
    arch = catalog_item(db, owner.org_id, name="Red Rose Arch", category="arch")
    asset_for(db, arch)
    stand = catalog_item(db, owner.org_id, name="Standing Flower Putih", category="flower_stand")
    concept = catalog_item(db, owner.org_id, name="Concept Gate", category="gate", is_concept=True)
    placed = place(db, scene, arch, position=[0.0, 0.0, 5.0])
    locked = place(db, scene, stand, position=[1.0, 0.0, 5.0], locked=True)
    photo = place(db, scene, arch, space="photo")
    link = share_link(db, event)
    _voter, voter_token = voter_for(db, link)
    db.commit()
    return {"venue": venue, "event": event, "scene": scene, "arch": arch, "stand": stand, "concept": concept,
            "placed": placed, "locked": locked, "photo": photo, "link": link, "voter_token": voter_token}


def expect_close(ws: Any, code: int, error_code: str) -> dict[str, Any]:
    message = ws_recv(ws)
    assert message["type"] == "error" and message["error"]["code"] == error_code, message
    assert message["error"]["message"]
    with pytest.raises(WebSocketDisconnect) as exc:
        ws_recv(ws)
    assert exc.value.code == code
    assert exc.value.reason == error_code
    return message


def add_op(op_id: str, catalog_item_id: str, position: list[float], **item: Any) -> dict[str, Any]:
    return {"type": "op", "op_id": op_id, "op": "item.add",
            "item": {"catalog_item_id": catalog_item_id, "position": position, **item}}


def wait_presence(ws: Any, predicate: Any, timeout: float = 3.0) -> dict[str, Any]:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        message = ws_recv_type(ws, "presence", max(0.05, end - time.monotonic()))
        if predicate(message["clients"]):
            return message
    raise AssertionError("expected presence broadcast not received")


# ---------------------------------------------------------------------------------------------
# authentication & close codes
# ---------------------------------------------------------------------------------------------
def test_rejects_missing_and_invalid_credentials(client: Any, live_scene: dict[str, Any]) -> None:
    scene_id = live_scene["scene"].id
    with client.websocket_connect(ws_url(scene_id)) as ws:
        expect_close(ws, 4401, "auth.unauthorized")
    with client.websocket_connect(ws_url(scene_id, access_token="garbage")) as ws:
        expect_close(ws, 4401, "auth.invalid_token")
    with client.websocket_connect(ws_url(scene_id, lang="id")) as ws:
        message = expect_close(ws, 4401, "auth.unauthorized")
        assert message["error"]["message"] == "Silakan masuk untuk melanjutkan."


def test_rejects_foreign_and_unknown_scenes(
    client: Any, owner: Any, other_org: Any, live_scene: dict[str, Any]
) -> None:
    scene_id = live_scene["scene"].id
    with client.websocket_connect(ws_url(scene_id, **vendor(other_org))) as ws:
        expect_close(ws, 4404, "scene.not_found")
    with client.websocket_connect(ws_url("f" * 32, **vendor(owner))) as ws:
        expect_close(ws, 4404, "scene.not_found")
    # a member asking for an organization they do not belong to
    with client.websocket_connect(ws_url(scene_id, access_token=owner.access_token, org_id=other_org.org_id)) as ws:
        expect_close(ws, 4403, "org.not_member")


def test_share_link_rejections(client: Any, db: Any, live_scene: dict[str, Any]) -> None:
    event, scene = live_scene["event"], live_scene["scene"]
    draft = add_scene(db, event, "B", status="draft")
    no_ar = share_link(db, event, permissions={"view_ar": False})
    expired = share_link(db, event, expires_in=timedelta(seconds=-1))
    pinned = share_link(db, event, pin="4321")
    db.commit()
    token = live_scene["link"].token
    with client.websocket_connect(ws_url(scene.id, share_token=no_ar.token)) as ws:
        expect_close(ws, 4403, "share.permission_denied")
    with client.websocket_connect(ws_url(draft.id, share_token=token)) as ws:
        expect_close(ws, 4404, "scene.not_found")
    with client.websocket_connect(ws_url(scene.id, share_token=expired.token)) as ws:
        expect_close(ws, 4404, "share.expired")
    with client.websocket_connect(ws_url(scene.id, share_token="nope" * 10)) as ws:
        expect_close(ws, 4404, "share.not_found")
    with client.websocket_connect(ws_url(scene.id, share_token=token, voter_token="stale-token")) as ws:
        expect_close(ws, 4401, "ar.voter_invalid")
    with client.websocket_connect(ws_url(scene.id, share_token=pinned.token)) as ws:
        expect_close(ws, 4401, "share.pin_required")


# ---------------------------------------------------------------------------------------------
# hello & presence
# ---------------------------------------------------------------------------------------------
def test_hello_payload_for_vendor(client: Any, owner: Any, live_scene: dict[str, Any]) -> None:
    scene = live_scene["scene"]
    with client.websocket_connect(ws_url(scene.id, **vendor(owner))) as ws:
        hello = ws_recv(ws)
        assert hello["type"] == "hello" and hello["scene_id"] == scene.id and hello["revision"] == 0
        you = hello["you"]
        assert you == {"client_id": you["client_id"], "name": "Owner One", "role": "owner", "can_edit": True,
                       "kind": "user"}
        assert [p["client_id"] for p in hello["presence"]] == [you["client_id"]]
        assert hello["presence"][0]["status"] == "viewing" and hello["presence"][0]["pose"] is None
        items = {i["id"]: i for i in hello["items"]}
        assert set(items) == {live_scene["placed"].id, live_scene["locked"].id}  # venue3d items only
        assert items[live_scene["placed"].id]["glb_url"].startswith("/files/")
        assert items[live_scene["locked"].id]["locked"] is True
        assert hello["limits"]["max_message_bytes"] == 64 * 1024 and hello["limits"]["max_clients"] == 50
        ws.send_json({"type": "ping"})
        assert ws_recv_type(ws, "pong")["type"] == "pong"


def test_bearer_header_and_crew_and_share_viewer_hello(client: Any, owner: Any, make_member: Any,
                                                      live_scene: dict[str, Any]) -> None:
    scene = live_scene["scene"]
    with client.websocket_connect(ws_url(scene.id), headers={"Authorization": f"Bearer {owner.access_token}"}) as ws:
        assert ws_recv(ws)["you"]["can_edit"] is True
    crew = make_member("crew", full_name="Kru Satu")
    with client.websocket_connect(ws_url(scene.id, **vendor(crew))) as ws:
        you = ws_recv(ws)["you"]
        assert you["role"] == "crew" and you["can_edit"] is False and you["name"] == "Kru Satu"
    params = {"share_token": live_scene["link"].token, "voter_token": live_scene["voter_token"]}
    with client.websocket_connect(ws_url(scene.id, **params)) as ws:
        hello = ws_recv(ws)
        assert hello["you"]["kind"] == "voter" and hello["you"]["name"] == "Ibu Sari"
        assert hello["you"]["role"] == "parent" and hello["you"]["can_edit"] is False
    with client.websocket_connect(ws_url(scene.id, share_token=live_scene["link"].token, lang="id")) as ws:
        you = ws_recv(ws)["you"]
        assert you["kind"] == "guest" and you["name"] == "Tamu" and you["role"] == "guest"


def test_presence_join_update_and_throttle(client: Any, owner: Any, make_member: Any,
                                          live_scene: dict[str, Any]) -> None:
    scene = live_scene["scene"]
    designer = make_member("designer", full_name="Dina Desainer")
    with client.websocket_connect(ws_url(scene.id, **vendor(owner))) as a:
        a_id = ws_recv(a)["you"]["client_id"]
        with client.websocket_connect(ws_url(scene.id, **vendor(designer))) as b:
            b_id = ws_recv(b)["you"]["client_id"]
            joined = wait_presence(a, lambda clients: len(clients) == 2)
            assert {c["client_id"] for c in joined["clients"]} == {a_id, b_id}
            entry = next(c for c in joined["clients"] if c["client_id"] == b_id)
            assert entry["name"] == "Dina Desainer" and entry["role"] == "designer" and entry["kind"] == "user"

            b.send_json({"type": "presence", "status": "editing",
                         "pose": {"position": [1, 1.6, 2], "rotation": [0, 0, 0, 1]}})
            moved = wait_presence(a, lambda clients: any(c["client_id"] == b_id and c["pose"] for c in clients))
            entry = next(c for c in moved["clients"] if c["client_id"] == b_id)
            assert entry["status"] == "editing" and entry["pose"] == {"position": [1.0, 1.6, 2.0],
                                                                      "rotation": [0.0, 0.0, 0.0, 1.0]}
            time.sleep(1.1)  # fresh throttle window
            ws_quiet(a, 0.3)
            for i in range(10):  # only 5 per second are accepted
                b.send_json({"type": "presence", "pose": {"position": [float(i), 1.6, 0.0]}})
            broadcasts = [m for m in ws_quiet(a, 0.8) if m["type"] == "presence"]
            assert 1 <= len(broadcasts) <= 3  # coalesced (≥ 200 ms apart)
            last = next(c for c in broadcasts[-1]["clients"] if c["client_id"] == b_id)
            assert last["pose"]["position"] == [4.0, 1.6, 0.0]
            b.send_json({"type": "presence", "pose": {"position": [1, 2]}})
            assert ws_recv_type(b, "error")["error"]["code"] == "ar.invalid_presence"
            b.send_json({"type": "presence", "status": "dancing"})
            assert ws_recv_type(b, "error")["error"]["code"] == "ar.invalid_presence"
        left = wait_presence(a, lambda clients: len(clients) == 1)
        assert left["clients"][0]["client_id"] == a_id


def test_viewer_cannot_claim_editing_status(client: Any, owner: Any, live_scene: dict[str, Any]) -> None:
    scene = live_scene["scene"]
    with client.websocket_connect(ws_url(scene.id, **vendor(owner))) as a:
        ws_recv(a)
        with client.websocket_connect(ws_url(scene.id, share_token=live_scene["link"].token)) as viewer:
            viewer_id = ws_recv(viewer)["you"]["client_id"]
            viewer.send_json({"type": "presence", "status": "editing", "pose": {"position": [0, 1.5, 3]}})
            message = wait_presence(a, lambda cs: any(c["client_id"] == viewer_id and c["pose"] for c in cs))
            entry = next(c for c in message["clients"] if c["client_id"] == viewer_id)
            assert entry["status"] == "viewing" and entry["kind"] == "guest"


# ---------------------------------------------------------------------------------------------
# ops
# ---------------------------------------------------------------------------------------------
def test_two_clients_receive_op_applied_within_one_second(client: Any, owner: Any, make_member: Any, db: Any,
                                                          live_scene: dict[str, Any]) -> None:
    scene = live_scene["scene"]
    designer = make_member("designer")
    with client.websocket_connect(ws_url(scene.id, **vendor(owner))) as a, \
            client.websocket_connect(ws_url(scene.id, **vendor(designer))) as b:
        a_id = ws_recv(a)["you"]["client_id"]
        ws_recv(b)
        started = time.monotonic()
        a.send_json(add_op("op-1", live_scene["arch"].id, [1.5, 0, 2.5]))
        applied_a = ws_recv_type(a, "op_applied", 1.0)
        applied_b = ws_recv_type(b, "op_applied", 1.0)
        assert time.monotonic() - started <= 1.0
        assert applied_a == applied_b
        assert applied_a["op_id"] == "op-1" and applied_a["op"] == "item.add" and applied_a["by"] == a_id
        assert applied_a["by_name"] == "Owner One" and applied_a["revision"] == 1
        item = applied_a["item"]
        assert item["id"] == applied_a["item_id"] and item["position"] == [1.5, 0.0, 2.5]
        assert item["name"] == "Red Rose Arch" and item["glb_url"].startswith("/files/")
        assert item["real_size"]["source"] in ("asset", "item", "default")

        # persisted immediately with a revision bump
        db.expire_all()
        stored = db.get(PlacedItem, item["id"])
        assert stored is not None and stored.position == [1.5, 0.0, 2.5] and stored.space == "venue3d"
        assert stored.updated_by == owner.user_id
        assert db.get(Scene, scene.id).revision == 1

        b.send_json({"type": "op", "op_id": "op-2", "op": "item.update", "item_id": item["id"],
                     "patch": {"position": [2, 0, 2.5], "rotation": [0, 1, 0, 1], "name": "ignored"}})
        updated = ws_recv_type(a, "op_applied")
        assert ws_recv_type(b, "op_applied") == updated
        assert updated["revision"] == 2 and updated["item"]["position"] == [2.0, 0.0, 2.5]
        assert updated["item"]["rotation"] == pytest.approx([0.0, 0.70710678, 0.0, 0.70710678])
        a.send_json({"type": "op", "op_id": "op-3", "op": "item.remove", "item_id": item["id"]})
        removed = ws_recv_type(b, "op_applied")
        assert removed["revision"] == 3 and removed["op"] == "item.remove" and "item" not in removed
        assert removed["item_id"] == item["id"]
        db.expire_all()
        assert db.get(PlacedItem, item["id"]) is None and db.get(Scene, scene.id).revision == 3


def test_share_viewer_and_crew_ops_are_rejected(client: Any, owner: Any, make_member: Any, db: Any,
                                                live_scene: dict[str, Any]) -> None:
    scene = live_scene["scene"]
    crew = make_member("crew")
    viewer_params = {"share_token": live_scene["link"].token, "voter_token": live_scene["voter_token"]}
    with client.websocket_connect(ws_url(scene.id, **viewer_params)) as viewer, \
            client.websocket_connect(ws_url(scene.id, **vendor(crew))) as kru, \
            client.websocket_connect(ws_url(scene.id, **vendor(owner))) as editor:
        ws_recv(viewer), ws_recv(kru), ws_recv(editor)
        viewer.send_json(add_op("v-1", live_scene["arch"].id, [0, 0, 0]))
        rejected = ws_recv_type(viewer, "op_rejected")
        assert rejected["op_id"] == "v-1" and rejected["error"]["code"] == "ar.read_only"
        kru.send_json({"type": "op", "op_id": "k-1", "op": "item.remove", "item_id": live_scene["placed"].id})
        assert ws_recv_type(kru, "op_rejected")["error"]["code"] == "ar.read_only"
        # rejected ops are not broadcast; the viewer still receives the editor's changes
        editor.send_json(add_op("e-1", live_scene["arch"].id, [3, 0, 3]))
        seen = ws_recv_type(viewer, "op_applied")
        assert seen["op_id"] == "e-1" and seen["item"]["position"] == [3.0, 0.0, 3.0]
        # concept items reach vendors but never share viewers
        editor.send_json(add_op("e-2", live_scene["concept"].id, [4, 0, 4]))
        assert "item" in ws_recv_type(editor, "op_applied")
        hidden = ws_recv_type(viewer, "op_applied")
        assert hidden["op_id"] == "e-2" and "item" not in hidden
    db.expire_all()
    assert db.get(PlacedItem, live_scene["placed"].id) is not None
    assert db.get(Scene, scene.id).revision == 2


def test_locked_item_rejects_changes(client: Any, owner: Any, db: Any, live_scene: dict[str, Any]) -> None:
    scene, locked = live_scene["scene"], live_scene["locked"]
    with client.websocket_connect(ws_url(scene.id, **vendor(owner))) as ws:
        ws_recv(ws)
        ws.send_json({"type": "op", "op_id": "l-1", "op": "item.update", "item_id": locked.id,
                      "patch": {"position": [9, 0, 9]}})
        rejected = ws_recv_type(ws, "op_rejected")
        assert rejected["op_id"] == "l-1" and rejected["error"]["code"] == "scene.item_locked"
        assert rejected["error"]["message"]
        ws.send_json({"type": "op", "op_id": "l-2", "op": "item.remove", "item_id": locked.id})
        assert ws_recv_type(ws, "op_rejected")["error"]["code"] == "scene.item_locked"
        # unlocking in the same patch is allowed
        ws.send_json({"type": "op", "op_id": "l-3", "op": "item.update", "item_id": locked.id,
                      "patch": {"locked": False, "position": [9, 0, 9]}})
        applied = ws_recv_type(ws, "op_applied")
        assert applied["item"]["locked"] is False and applied["item"]["position"] == [9.0, 0.0, 9.0]
    db.expire_all()
    assert db.get(Scene, scene.id).revision == 1


def test_invalid_ops_are_rejected_to_the_sender_only(client: Any, owner: Any, make_member: Any,
                                                     live_scene: dict[str, Any]) -> None:
    scene = live_scene["scene"]
    designer = make_member("designer")
    with client.websocket_connect(ws_url(scene.id, **vendor(owner))) as ws, \
            client.websocket_connect(ws_url(scene.id, **vendor(designer))) as other:
        ws_recv(ws), ws_recv(other)
        cases = [
            ({"type": "op", "op": "item.add", "item": {"catalog_item_id": live_scene["arch"].id}}, None,
             "ar.invalid_op"),
            ({"type": "op", "op_id": "x-1", "op": "item.explode"}, "x-1", "ar.invalid_op"),
            ({"type": "op", "op_id": "x-2", "op": "item.add"}, "x-2", "ar.invalid_op"),
            ({"type": "op", "op_id": "x-3", "op": "item.add",
              "item": {"catalog_item_id": live_scene["arch"].id, "space": "photo"}}, "x-3", "ar.space_unsupported"),
            ({"type": "op", "op_id": "x-4", "op": "item.update", "item_id": live_scene["placed"].id,
              "patch": {"space": "photo"}}, "x-4", "ar.invalid_op"),
            ({"type": "op", "op_id": "x-5", "op": "item.update", "item_id": live_scene["placed"].id}, "x-5",
             "ar.invalid_op"),
            ({"type": "op", "op_id": "x-6", "op": "item.update", "item_id": live_scene["photo"].id,
              "patch": {"locked": True}}, "x-6", "ar.space_unsupported"),
            ({"type": "op", "op_id": "x-7", "op": "item.update", "item_id": "f" * 32, "patch": {"locked": True}},
             "x-7", "events.item_not_found"),
            (add_op("x-8", live_scene["arch"].id, [999, 0, 0]), "x-8", "events.position_out_of_range"),
            (add_op("x-9", "0" * 32, [0, 0, 0]), "x-9", "catalog.item_not_found"),
            ({"type": "op", "op_id": "x" * 65, "op": "item.remove", "item_id": live_scene["placed"].id}, "x" * 65,
             "ar.invalid_op"),
            ({"type": "op", "op_id": {"nested": 1}, "op": "item.remove", "item_id": live_scene["placed"].id}, None,
             "ar.invalid_op"),
        ]
        for payload, op_id, code in cases:
            ws.send_json(payload)
            rejected = ws_recv_type(ws, "op_rejected")
            assert rejected["op_id"] == op_id and rejected["error"]["code"] == code, (payload, rejected)
        assert not [m for m in ws_quiet(other, 0.3) if m["type"] in ("op_applied", "op_rejected")]


def test_malformed_and_oversized_messages(client: Any, owner: Any, live_scene: dict[str, Any]) -> None:
    scene = live_scene["scene"]
    with client.websocket_connect(ws_url(scene.id, **vendor(owner, lang="en"))) as ws:
        ws_recv(ws)
        ws.send_text("{not json")
        error = ws_recv_type(ws, "error")
        assert error["error"]["code"] == "ar.invalid_json"
        assert error["error"]["message"] == "The message is not valid JSON."
        ws.send_text("[1, 2, 3]")
        assert ws_recv_type(ws, "error")["error"]["code"] == "ar.invalid_message"
        ws.send_json({"type": "dance"})
        assert ws_recv_type(ws, "error")["error"]["code"] == "ar.invalid_message"
        ws.send_bytes(b"\xff\xfe")
        assert ws_recv_type(ws, "error")["error"]["code"] == "ar.invalid_message"
        ws.send_bytes(b'{"type": "ping"}')  # binary frames carrying JSON are accepted
        assert ws_recv_type(ws, "pong")["type"] == "pong"
        ws.send_text('{"type": "ping", "pad": "' + "x" * (64 * 1024) + '"}')
        expect_close(ws, 1009, "ar.message_too_large")


def test_idle_timeout(client: Any, owner: Any, live_scene: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live.CONFIG, "idle_timeout_sec", 0.4)
    with client.websocket_connect(ws_url(live_scene["scene"].id, **vendor(owner))) as ws:
        ws_recv(ws)
        ws.send_json({"type": "ping"})  # activity resets the timer
        ws_recv_type(ws, "pong")
        expect_close(ws, 4408, "ar.idle_timeout")


def test_room_capacity(client: Any, owner: Any, live_scene: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live.CONFIG, "max_clients_per_scene", 2)
    scene_id = live_scene["scene"].id
    with client.websocket_connect(ws_url(scene_id, **vendor(owner))) as first, \
            client.websocket_connect(ws_url(scene_id, share_token=live_scene["link"].token)) as second:
        ws_recv(first), ws_recv(second)
        assert live.ROOMS.stats()[scene_id] == 2
        with client.websocket_connect(ws_url(scene_id, **vendor(owner))) as third:
            expect_close(third, 1013, "ar.room_full")
    deadline = time.monotonic() + 2
    while scene_id in live.ROOMS.stats() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert scene_id not in live.ROOMS.stats()  # empty rooms are released


def test_op_rate_limit(client: Any, owner: Any, live_scene: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live.CONFIG, "ops_max_per_sec", 2)
    with client.websocket_connect(ws_url(live_scene["scene"].id, **vendor(owner))) as ws:
        ws_recv(ws)
        for i in range(3):
            ws.send_json({"type": "op", "op_id": f"r-{i}", "op": "item.update", "item_id": live_scene["placed"].id,
                          "patch": {"position": [float(i), 0, 5]}})
        results = [ws_recv_type(ws, "op_applied"), ws_recv_type(ws, "op_applied"), ws_recv_type(ws, "op_rejected")]
        assert results[2]["op_id"] == "r-2" and results[2]["error"]["code"] == "ar.too_many_ops"


def test_deleted_scene_rejects_ops(client: Any, owner: Any, db: Any, live_scene: dict[str, Any]) -> None:
    scene = live_scene["scene"]
    with client.websocket_connect(ws_url(scene.id, **vendor(owner))) as ws:
        ws_recv(ws)
        db.get(Scene, scene.id).deleted_at = utcnow()
        db.commit()
        ws.send_json(add_op("d-1", live_scene["arch"].id, [0, 0, 0]))
        assert ws_recv_type(ws, "op_rejected")["error"]["code"] == "scene.not_found"


def test_demoted_member_cannot_keep_editing(
    client: Any, owner: Any, make_member: Any, live_scene: dict[str, Any]
) -> None:
    designer = make_member("designer")
    with client.websocket_connect(ws_url(live_scene["scene"].id, **vendor(designer))) as ws:
        assert ws_recv(ws)["you"]["can_edit"] is True
        response = client.patch(f"{API}/org/members/{designer.membership_id}", json={"role": "crew"},
                                headers=owner.headers)
        assert response.status_code == 200, response.text
        ws.send_json(add_op("m-1", live_scene["arch"].id, [0, 0, 1]))
        assert ws_recv_type(ws, "op_rejected")["error"]["code"] == "auth.forbidden"


def _wait_version(db: Any, scene_id: str, timeout: float = 5.0) -> SceneVersion | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        db.expire_all()
        version = db.query(SceneVersion).filter_by(scene_id=scene_id, source="ar_session").first()
        if version is not None:
            return version
        time.sleep(0.05)
    return None


def test_ar_session_version_when_the_last_editor_leaves(client: Any, owner: Any, db: Any,
                                                        live_scene: dict[str, Any]) -> None:
    scene = live_scene["scene"]
    with client.websocket_connect(ws_url(scene.id, share_token=live_scene["link"].token)) as viewer:
        ws_recv(viewer)
        with client.websocket_connect(ws_url(scene.id, **vendor(owner))) as editor:
            ws_recv(editor)
            editor.send_json(add_op("s-1", live_scene["arch"].id, [0, 0, 1]))
            ws_recv_type(editor, "op_applied")
            editor.send_json({"type": "op", "op_id": "s-2", "op": "item.update",
                              "item_id": live_scene["placed"].id, "patch": {"position": [0, 0, 6]}})
            ws_recv_type(editor, "op_applied")
            assert _wait_version(db, scene.id, timeout=0.3) is None  # still editing
        version = _wait_version(db, scene.id)  # the viewer is still connected
        assert version is not None
        assert version.message == "Sesi AR: 2 perubahan" and version.created_by_user_id == owner.user_id
        assert {i["id"] for i in version.snapshot["items"]} >= {live_scene["placed"].id}
    # a session without changes creates no version
    with client.websocket_connect(ws_url(scene.id, **vendor(owner))) as editor:
        ws_recv(editor)
    time.sleep(0.2)
    db.expire_all()
    assert db.query(SceneVersion).filter_by(scene_id=scene.id, source="ar_session").count() == 1


def test_assist_proposal_can_be_applied_over_the_socket(client: Any, owner: Any, db: Any,
                                                        live_scene: dict[str, Any]) -> None:
    scene = live_scene["scene"]
    response = client.post(f"{API}/scenes/{scene.id}/assist", json={"text": "add two flower stands at the aisle start",
                                                                   "locale": "en"}, headers=owner.headers)
    assert response.status_code == 200, response.text
    proposals = [op for op in response.json()["ops"] if op["op"] == "item.add"]
    assert len(proposals) == 2
    db.expire_all()
    assert db.get(Scene, scene.id).revision == 0  # nothing applied by the assist itself
    with client.websocket_connect(ws_url(scene.id, **vendor(owner))) as ws:
        ws_recv(ws)
        first = proposals[0]
        ws.send_json({"type": "op", "op_id": first["op_id"], "op": "item.add", "item": first["item"]})
        applied = ws_recv_type(ws, "op_applied")
        assert applied["item_id"] == first["item"]["id"] and applied["item"]["position"] == first["item"]["position"]
        ws.send_json({"type": "op", "op_id": "again", "op": "item.add", "item": first["item"]})
        assert ws_recv_type(ws, "op_rejected")["error"]["code"] == "events.item_exists"  # idempotent


def test_unit_helpers() -> None:
    assert live.parse_pose({"position": [1, 2, 3]}) == {"position": [1.0, 2.0, 3.0]}
    assert live.parse_pose({"position": [1, 2, 3], "rotation": [0, 0, 0, 1]})["rotation"] == [0.0, 0.0, 0.0, 1.0]
    assert live.parse_pose({"position": [1, 2]}) is None
    assert live.parse_pose({"position": [1, 2, float("inf")]}) is None
    assert live.parse_pose({"position": [1, 2, 3], "rotation": [0, 0, 1]}) is None
    assert live.parse_pose({"position": [True, 2, 3]}) is None and live.parse_pose("x") is None
    from app.core.errors import Forbidden, Gone, NotFound, RateLimited, Unauthorized, ValidationFailed

    assert live.close_code_for(Unauthorized()) == 4401
    assert live.close_code_for(Forbidden("x")) == 4403
    assert live.close_code_for(NotFound("x")) == 4404 and live.close_code_for(Gone("x")) == 4404
    assert live.close_code_for(RateLimited()) == 4429 and live.close_code_for(ValidationFailed("x")) == 4400
