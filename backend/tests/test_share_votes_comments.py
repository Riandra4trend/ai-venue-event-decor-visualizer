"""B7 votes (single preferred vote, summary math), comments pinned on image spots, change requests → versions,
replies, resolve, convert, inbox, favorites board and proposal gating."""

from __future__ import annotations

import json
from datetime import date

import pytest
from conftest import API
from sqlalchemy import select
from test_share_support import build_world, create_link, join, share_url, voter_headers

from app.core.timeutil import utcnow
from app.db.models import BillOfMaterials, Comment, Quote, Scene, SceneVersion, Vote


@pytest.fixture
def world(db, owner):
    return build_world(db, owner.org_id)


@pytest.fixture
def link(client, owner, world):
    return create_link(client, owner, world.event.id, label="Keluarga")


@pytest.fixture
def ayu(client, link):
    voter, token = join(client, link["token"], name="Ayu", role="couple")
    return {"voter": voter, "token": token, "headers": voter_headers(token)}


def _scene(db, scene_id) -> Scene:
    db.expire_all()
    return db.get(Scene, scene_id)


# =============================================================================================
# votes
# =============================================================================================
def test_single_preferred_vote_and_rating_upsert(client, db, world, link, ayu):
    url = share_url(link["token"], "/votes")
    a, c = world.scene("A").id, world.scene("C").id
    first = client.put(url, json={"scene_id": a, "preferred": True, "rating": 4}, headers=ayu["headers"])
    assert first.status_code == 200, first.text
    assert first.json()["vote"]["scene_id"] == a and first.json()["vote"]["preferred"] is True
    second = client.put(url, json={"scene_id": c, "preferred": True}, headers=ayu["headers"]).json()
    votes = {v["scene_id"]: v for v in second["votes"]}
    assert votes[c]["preferred"] is True and votes[c]["rating"] is None
    assert votes[a]["preferred"] is False and votes[a]["rating"] == 4  # the rating stays
    # rating-only update keeps the preference; rating null clears it
    third = client.put(url, json={"scene_id": c, "rating": 5}, headers=ayu["headers"]).json()
    assert third["vote"] == {**third["vote"], "preferred": True, "rating": 5}
    cleared = client.put(url, json={"scene_id": a, "rating": None}, headers=ayu["headers"]).json()
    assert cleared["vote"]["rating"] is None
    db.expire_all()
    rows = db.scalars(select(Vote).where(Vote.voter_id == ayu["voter"]["id"])).all()
    assert len(rows) == 2 and sum(1 for r in rows if r.preferred) == 1
    me = client.get(share_url(link["token"], "/me"), headers=ayu["headers"]).json()
    assert [(v["scene_id"], v["preferred"]) for v in me["votes"]] == [(a, False), (c, True)]
    page = client.get(share_url(link["token"]), headers=ayu["headers"]).json()
    assert page["my_votes"] == me["votes"]  # the page carries the voter's state (one round-trip on 4G)
    assert client.get(share_url(link["token"])).json()["my_votes"] == []


@pytest.mark.parametrize(
    "body",
    [
        {"rating": 0},
        {"rating": 6},
        {"rating": 2.5},
        {},
        {"preferred": None},
        {"preferred": "maybe"},
        {"extra": 1, "preferred": True},
    ],
)
def test_vote_validation(client, world, link, ayu, body):
    payload = {"scene_id": world.scene("A").id, **body}
    response = client.put(share_url(link["token"], "/votes"), json=payload, headers=ayu["headers"])
    assert response.status_code == 422, (body, response.text)


def test_vote_requires_visible_scene_and_voter(client, db, owner, world, link, ayu):
    url = share_url(link["token"], "/votes")
    for scene_id in (world.scene("B").id, world.scene("D").id, "unknown"):
        response = client.put(url, json={"scene_id": scene_id, "preferred": True}, headers=ayu["headers"])
        assert response.status_code == 404 and response.json()["error"]["code"] == "share.scene_not_found"
    anonymous = client.put(url, json={"scene_id": world.scene("A").id, "preferred": True})
    assert anonymous.status_code == 401 and anonymous.json()["error"]["code"] == "share.voter_required"
    restricted = create_link(client, owner, world.event.id, scene_ids=[world.scene("C").id])
    _v, token = join(client, restricted["token"])
    outside = client.put(share_url(restricted["token"], "/votes"), json={"scene_id": world.scene("A").id,
                                                                         "preferred": True},
                         headers=voter_headers(token))
    assert outside.status_code == 404


def test_delete_vote_is_idempotent(client, world, link, ayu):
    a = world.scene("A").id
    client.put(share_url(link["token"], "/votes"), json={"scene_id": a, "preferred": True}, headers=ayu["headers"])
    deleted = client.delete(share_url(link["token"], f"/votes/{a}"), headers=ayu["headers"])
    assert deleted.status_code == 200 and deleted.json() == {"votes": []}
    again = client.delete(share_url(link["token"], f"/votes/{a}"), headers=ayu["headers"])
    assert again.status_code == 200
    assert client.delete(share_url(link["token"], f"/votes/{a}")).status_code == 401


def test_vote_summary_math_and_vendor_summary(client, db, owner, world, link, ayu, make_member, other_org):
    url = share_url(link["token"], "/votes")
    a, c, e = (world.scene(x).id for x in "ACE")
    parents = create_link(client, owner, world.event.id, label="Orang tua")
    _budi, budi_token = join(client, link["token"], name="Budi", role="couple")
    _sari, sari_token = join(client, parents["token"], name="Ibu Sari", role="parent")
    join(client, link["token"], name="Om Joko", role="family")  # registered, never votes
    client.put(url, json={"scene_id": a, "preferred": True, "rating": 5}, headers=ayu["headers"])
    client.put(url, json={"scene_id": c, "preferred": True, "rating": 4}, headers=voter_headers(budi_token))
    client.put(url, json={"scene_id": a, "rating": 4}, headers=voter_headers(budi_token))
    client.put(share_url(parents["token"], "/votes"), json={"scene_id": a, "preferred": True, "rating": 4},
               headers=voter_headers(sari_token))

    summary = client.get(share_url(link["token"], "/votes/summary")).json()  # no voter needed to read it
    scenes = {s["label"]: s for s in summary["scenes"]}
    assert [s["label"] for s in summary["scenes"]] == ["A", "C", "E"]
    assert scenes["A"]["preferred_count"] == 2 and scenes["A"]["rating_count"] == 3
    assert scenes["A"]["rating_avg"] == 4.33
    assert scenes["A"]["voters"] == [
        {"name": "Ayu", "role": "couple", "preferred": True, "rating": 5},
        {"name": "Ibu Sari", "role": "parent", "preferred": True, "rating": 4},
        {"name": "Budi", "role": "couple", "preferred": False, "rating": 4},
    ]
    assert scenes["C"] == {"scene_id": c, "label": "C", "name": "Option C", "preferred_count": 1,
                           "rating_avg": 4.0, "rating_count": 1,
                           "voters": [{"name": "Budi", "role": "couple", "preferred": True, "rating": 4}]}
    assert scenes["E"]["preferred_count"] == 0 and scenes["E"]["rating_avg"] is None and scenes["E"]["voters"] == []
    assert summary["totals"] == {"voters": 3, "registered_voters": 4, "preferred_votes": 3, "ratings": 4,
                                 "leading_scene_ids": [a]}
    assert "voter_id" not in json.dumps(summary)

    vendor = client.get(f"{API}/events/{world.event.id}/votes/summary", headers=owner.headers)
    assert vendor.status_code == 200
    body = vendor.json()
    assert [s["label"] for s in body["scenes"]] == ["A", "B", "C", "D", "E"]  # every option for the vendor
    assert body["scenes"][0]["status"] == "client_visible"
    sari = next(v for v in body["scenes"][0]["voters"] if v["name"] == "Ibu Sari")
    assert sari["share_link_id"] == parents["id"] and sari["share_link_label"] == "Orang tua" and sari["voter_id"]
    assert body["totals"] == summary["totals"]
    crew = make_member("crew")
    assert client.get(f"{API}/events/{world.event.id}/votes/summary", headers=crew.headers).status_code == 200
    foreign = client.get(f"{API}/events/{world.event.id}/votes/summary", headers=other_org.headers)
    assert foreign.status_code == 404


def test_vote_summary_tie(client, world, link, ayu):
    a, c = world.scene("A").id, world.scene("C").id
    _b, budi = join(client, link["token"], name="Budi")
    client.put(share_url(link["token"], "/votes"), json={"scene_id": a, "preferred": True, "rating": 4},
               headers=ayu["headers"])
    client.put(share_url(link["token"], "/votes"), json={"scene_id": c, "preferred": True, "rating": 4},
               headers=voter_headers(budi))
    totals = client.get(share_url(link["token"], "/votes/summary")).json()["totals"]
    assert totals["leading_scene_ids"] == [a, c]


# =============================================================================================
# comments
# =============================================================================================
@pytest.mark.parametrize(
    "body",
    [
        {"body": "x", "image_id": "IMG", "x": 0.5},
        {"body": "x", "image_id": "IMG", "x": 1.5, "y": 0.2},
        {"body": "x", "image_id": "IMG", "x": 0.2, "y": -0.1},
        {"body": "x", "x": 0.2, "y": 0.2},
        {"body": "x", "image_id": "IMG", "photo_id": "PHOTO"},
        {"body": "   \n\t "},
        {"body": "\u0000\u0007‮"},
        {"body": "x" * 2001},
        {"body": "x", "is_change_request": "maybe"},
        {"body": "x", "author_type": "user"},
    ],
)
def test_comment_validation(client, world, link, ayu, body):
    payload = json.loads(json.dumps(body).replace("IMG", world.image("A", 0).id).replace("PHOTO", world.photos[0].id))
    response = client.post(share_url(link["token"], "/comments"), json=payload, headers=ayu["headers"])
    assert response.status_code == 422, (body, response.text)


def test_comment_pinned_on_preview_image(client, db, world, link, ayu):
    image = world.image("A", 0)
    response = client.post(
        share_url(link["token"], "/comments"),
        json={"image_id": image.id, "x": 0.25, "y": 0.75, "body": "  Bunganya lebih banyak\r\ndi sini\u0007  "},
        headers=ayu["headers"],
    )
    assert response.status_code == 201, response.text
    comment = response.json()
    assert comment["scene_id"] == world.scene("A").id and comment["photo_id"] == world.photos[0].id
    assert comment["image_id"] == image.id and (comment["x"], comment["y"]) == (0.25, 0.75)
    assert comment["body"] == "Bunganya lebih banyak\ndi sini"
    assert comment["version_number"] == 0 and comment["is_change_request"] is False
    assert comment["status"] == "open" and comment["is_mine"] is True
    assert comment["author"] == {"type": "voter", "name": "Ayu", "role": "couple"}
    assert "voter_id" not in comment and "user_id" not in comment
    page = client.get(share_url(link["token"])).json()
    counts = {(o["label"], a["photo_id"]): a["comments_count"] for o in page["options"] for a in o["areas"]}
    assert counts[("A", world.photos[0].id)] == 1 and counts[("A", world.photos[1].id)] == 0
    client.post(share_url(link["token"], "/comments"), json={"scene_id": world.scene("A").id, "body": "Umum"},
                headers=ayu["headers"])
    page = client.get(share_url(link["token"])).json()
    assert [o["comments_count"] for o in page["options"]] == [2, 0, 0]  # option-level count incl. general ones
    # explicitly naming the option of the image is fine; another option is not
    ok = client.post(share_url(link["token"], "/comments"),
                     json={"scene_id": world.scene("A").id, "image_id": image.id, "body": "ok"}, headers=ayu["headers"])
    assert ok.status_code == 201
    wrong = client.post(share_url(link["token"], "/comments"),
                        json={"scene_id": world.scene("C").id, "image_id": image.id, "body": "x"},
                        headers=ayu["headers"])
    assert wrong.status_code == 404 and wrong.json()["error"]["code"] == "share.image_not_found"


def test_comment_targets_visibility(client, world, link, ayu):
    url = share_url(link["token"], "/comments")
    headers = ayu["headers"]
    for image in (world.hidden_images[0], world.image("B", 0), world.image("D", 1)):
        response = client.post(url, json={"image_id": image.id, "body": "x"}, headers=headers)
        assert response.status_code == 404 and response.json()["error"]["code"] == "share.image_not_found"
    hidden_scene = client.post(url, json={"scene_id": world.scene("B").id, "body": "x"}, headers=headers)
    assert hidden_scene.status_code == 404 and hidden_scene.json()["error"]["code"] == "share.scene_not_found"
    photo = client.post(url, json={"photo_id": world.photos[2].id, "x": 0.1, "y": 0.9, "body": "Pintu ini"},
                        headers=headers)
    assert photo.status_code == 201 and photo.json()["scene_id"] is None
    photo_in_option = client.post(url, json={"scene_id": world.scene("E").id, "photo_id": world.photos[1].id,
                                             "body": "Aisle untuk opsi E"}, headers=headers)
    assert photo_in_option.status_code == 201 and photo_in_option.json()["scene_id"] == world.scene("E").id
    general = client.post(url, json={"body": "Kami suka semuanya!"}, headers=headers)
    assert general.status_code == 201 and general.json()["scene_id"] is None
    unknown = client.post(url, json={"photo_id": "nope", "body": "x"}, headers=headers)
    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "share.photo_not_found"


def test_change_request_creates_a_version(client, db, world, link, ayu):
    scene = world.scene("A")
    response = client.post(
        share_url(link["token"], "/comments"),
        json={"image_id": world.image("A", 1).id, "x": 0.4, "y": 0.6, "is_change_request": True,
              "body": "Please use white roses on the aisle instead of red ones"},
        headers=ayu["headers"],
        params={"lang": "en"},
    )
    assert response.status_code == 201, response.text
    comment = response.json()
    assert comment["is_change_request"] is True and comment["created_version_number"] == 1
    assert comment["version_number"] == 0
    db.expire_all()
    row = db.get(Comment, comment["id"])
    version = db.get(SceneVersion, row.created_version_id)
    assert version.scene_id == scene.id and version.number == 1 and version.source == "change_request"
    assert version.comment_id == comment["id"] and version.created_by_voter_id == ayu["voter"]["id"]
    assert version.message == "Change request: Please use white roses on the aisle instead of red ones"
    assert version.snapshot["schema"] == 1 and version.snapshot["scene"]["label"] == "A"
    assert _scene(db, scene.id).current_version_number == 1
    # a second one (Indonesian) creates the next version; history is kept
    second = client.post(share_url(link["token"], "/comments"),
                         json={"scene_id": scene.id, "is_change_request": True, "body": "Tambah lampu gantung"},
                         headers=ayu["headers"]).json()
    assert second["created_version_number"] == 2 and second["version_number"] == 1
    db.expire_all()
    versions = db.scalars(select(SceneVersion).where(SceneVersion.scene_id == scene.id)
                          .order_by(SceneVersion.number)).all()
    assert [v.number for v in versions] == [1, 2]
    assert versions[1].message == "Permintaan perubahan: Tambah lampu gantung"
    page = client.get(share_url(link["token"])).json()
    assert page["options"][0]["version_number"] == 2
    # a change request needs an option
    for body in ({"is_change_request": True, "body": "x"},
                 {"is_change_request": True, "photo_id": world.photos[0].id, "body": "x"}):
        bad = client.post(share_url(link["token"], "/comments"), json=body, headers=ayu["headers"])
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "share.change_request_needs_scene"


def test_threads_replies_and_listing(client, db, owner, world, link, ayu, make_member):
    url = share_url(link["token"], "/comments")
    _budi, budi_token = join(client, link["token"], name="Budi", role="couple")
    root = client.post(url, json={"image_id": world.image("A", 0).id, "x": 0.3, "y": 0.3, "body": "Kurang merah"},
                       headers=ayu["headers"]).json()
    reply = client.post(url, json={"parent_id": root["id"], "body": "Setuju"}, headers=voter_headers(budi_token))
    assert reply.status_code == 201, reply.text
    reply = reply.json()
    assert reply["parent_id"] == root["id"] and reply["scene_id"] == root["scene_id"]
    assert reply["image_id"] == root["image_id"] and reply["photo_id"] == root["photo_id"]
    assert reply["x"] is None and reply["is_mine"] is True
    nested = client.post(url, json={"parent_id": reply["id"], "body": "Saya juga"}, headers=ayu["headers"]).json()
    assert nested["parent_id"] == root["id"]  # one level deep
    same_target = client.post(url, json={"parent_id": root["id"], "image_id": world.image("A", 0).id, "body": "ok"},
                              headers=ayu["headers"])
    assert same_target.status_code == 201
    for body in ({"parent_id": root["id"], "body": "x", "x": 0.1, "y": 0.1},
                 {"parent_id": root["id"], "body": "x", "scene_id": world.scene("C").id}):
        bad = client.post(url, json=body, headers=ayu["headers"])
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "share.invalid_reply"
    missing = client.post(url, json={"parent_id": "nope", "body": "x"}, headers=ayu["headers"])
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "share.comment_not_found"
    designer = make_member("designer", full_name="Rina Desainer")
    vendor_reply = client.post(f"{API}/comments/{root['id']}/replies", json={"body": "Siap, kami tambah"},
                               headers=designer.headers)
    assert vendor_reply.status_code == 201, vendor_reply.text
    assert vendor_reply.json()["author"]["type"] == "user" and vendor_reply.json()["parent_id"] == root["id"]
    other = client.post(url, json={"scene_id": world.scene("C").id, "body": "Opsi C cantik"},
                        headers=ayu["headers"]).json()

    listing = client.get(url, headers=voter_headers(budi_token))
    assert listing.status_code == 200
    data = listing.json()
    assert data["total"] == 2 and [t["id"] for t in data["items"]] == [other["id"], root["id"]]  # newest first
    thread = data["items"][1]
    assert [r["body"] for r in thread["replies"]] == ["Setuju", "Saya juga", "ok", "Siap, kami tambah"]
    assert thread["replies"][0]["is_mine"] is True and thread["is_mine"] is False
    assert thread["replies"][3]["author"] == {"type": "user", "name": "Rina Desainer", "role": "vendor"}
    for item in data["items"]:
        for entry in (item, *item["replies"]):
            assert set(entry["author"]) == {"type", "name", "role"}
            assert "voter_id" not in entry and "user_id" not in entry and "event_id" not in entry
    by_scene = client.get(url, params={"scene_id": world.scene("C").id}, headers=ayu["headers"]).json()
    assert [t["id"] for t in by_scene["items"]] == [other["id"]]
    by_image = client.get(url, params={"image_id": world.image("A", 0).id}, headers=ayu["headers"]).json()
    assert [t["id"] for t in by_image["items"]] == [root["id"]]
    by_photo = client.get(url, params={"photo_id": world.photos[0].id}, headers=ayu["headers"]).json()
    assert by_photo["total"] == 1
    paged = client.get(url, params={"limit": 1, "offset": 1}, headers=ayu["headers"]).json()
    assert paged["total"] == 2 and [t["id"] for t in paged["items"]] == [root["id"]]
    no_voter = client.get(url)
    assert no_voter.status_code == 401 and no_voter.json()["error"]["code"] == "share.voter_required"
    # an option hidden again takes its comments with it
    scene_c = _scene(db, world.scene("C").id)
    scene_c.status = "draft"
    db.commit()
    assert client.get(url, headers=ayu["headers"]).json()["total"] == 1
    hidden_parent = client.post(url, json={"parent_id": other["id"], "body": "x"}, headers=ayu["headers"])
    assert hidden_parent.status_code == 404


# =============================================================================================
# vendor moderation & inbox
# =============================================================================================
def test_vendor_comment_listing_filters_and_roles(client, db, owner, world, link, ayu, make_member, other_org):
    url = share_url(link["token"], "/comments")
    first = client.post(url, json={"scene_id": world.scene("A").id, "body": "Satu"}, headers=ayu["headers"]).json()
    cr = client.post(url, json={"scene_id": world.scene("C").id, "body": "Dua", "is_change_request": True},
                     headers=ayu["headers"]).json()
    vendor_url = f"{API}/events/{world.event.id}/comments"
    listing = client.get(vendor_url, headers=owner.headers).json()
    assert listing["total"] == 2
    item = next(i for i in listing["items"] if i["id"] == first["id"])
    assert item["author"]["voter_id"] == ayu["voter"]["id"] and item["author"]["share_link_id"] == link["id"]
    assert item["author"]["share_link_label"] == "Keluarga" and item["scene_label"] == "A"
    assert item["event_id"] == world.event.id
    crs = client.get(vendor_url, params={"change_requests_only": True}, headers=owner.headers).json()
    assert [i["id"] for i in crs["items"]] == [cr["id"]] and crs["items"][0]["created_version_id"]
    by_scene = client.get(vendor_url, params={"scene_id": world.scene("A").id}, headers=owner.headers).json()
    assert [i["id"] for i in by_scene["items"]] == [first["id"]]
    client.patch(f"{API}/comments/{first['id']}", json={"status": "resolved"}, headers=owner.headers)
    resolved = client.get(vendor_url, params={"status": "resolved"}, headers=owner.headers).json()
    assert [i["id"] for i in resolved["items"]] == [first["id"]]
    assert client.get(vendor_url, params={"status": "bogus"}, headers=owner.headers).status_code == 422
    crew = make_member("crew")
    assert client.get(vendor_url, headers=crew.headers).status_code == 200  # event.read
    foreign = client.get(vendor_url, headers=other_org.headers)
    assert foreign.status_code == 404 and foreign.json()["error"]["code"] == "event.not_found"
    for path, body in ((f"/comments/{first['id']}/replies", {"body": "x"}), (f"/comments/{first['id']}/convert", None)):
        response = client.post(f"{API}{path}", json=body, headers=other_org.headers)
        assert response.status_code == 404 and response.json()["error"]["code"] == "share.comment_not_found"
    patch = client.patch(f"{API}/comments/{first['id']}", json={"status": "open"}, headers=other_org.headers)
    assert patch.status_code == 404


def test_resolve_reopen_and_roles(client, db, owner, world, link, ayu, make_member):
    root = client.post(share_url(link["token"], "/comments"), json={"scene_id": world.scene("A").id, "body": "Hmm"},
                       headers=ayu["headers"]).json()
    url = f"{API}/comments/{root['id']}"
    resolved = client.patch(url, json={"status": "resolved"}, headers=owner.headers)
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved" and resolved.json()["resolved_by_user_id"] == owner.user_id
    for body in ({"status": "converted"}, {"status": "done"}, {}):
        assert client.patch(url, json=body, headers=owner.headers).status_code == 422
    crew = make_member("crew")
    assert client.patch(url, json={"status": "open"}, headers=crew.headers).status_code == 403
    assert client.post(f"{url}/replies", json={"body": "x"}, headers=crew.headers).status_code == 403
    assert client.post(f"{url}/convert", headers=crew.headers).status_code == 403
    sales = make_member("sales")
    reopened = client.patch(url, json={"status": "open"}, headers=sales.headers).json()
    assert reopened["status"] == "open" and reopened["resolved_by_user_id"] is None
    client.patch(url, json={"status": "resolved"}, headers=owner.headers)
    # new client activity re-opens the thread
    client.post(share_url(link["token"], "/comments"), json={"parent_id": root["id"], "body": "Satu lagi"},
                headers=ayu["headers"])
    db.expire_all()
    assert db.get(Comment, root["id"]).status == "open"
    # a team reply does not
    client.patch(url, json={"status": "resolved"}, headers=owner.headers)
    client.post(f"{url}/replies", json={"body": "Sudah kami ubah"}, headers=owner.headers)
    db.expire_all()
    assert db.get(Comment, root["id"]).status == "resolved"
    empty = client.post(f"{url}/replies", json={"body": "  "}, headers=owner.headers)
    assert empty.status_code == 422


def test_convert_comment_to_change_request(client, db, owner, world, link, ayu):
    scene = world.scene("A")
    comment = client.post(share_url(link["token"], "/comments"),
                          json={"image_id": world.image("A", 0).id, "x": 0.5, "y": 0.5, "body": "Kursinya emas saja"},
                          headers=ayu["headers"]).json()
    converted = client.post(f"{API}/comments/{comment['id']}/convert", headers=owner.headers, params={"lang": "en"})
    assert converted.status_code == 200, converted.text
    body = converted.json()
    assert body["comment"]["is_change_request"] is True and body["comment"]["status"] == "converted"
    assert body["comment"]["created_version_number"] == 1
    version = body["version"]
    assert version["number"] == 1 and version["source"] == "change_request" and version["comment_id"] == comment["id"]
    assert version["message"] == "Change request: Kursinya emas saja" and version["scene_id"] == scene.id
    db.expire_all()
    row = db.get(SceneVersion, version["id"])
    assert row.created_by_user_id == owner.user_id and row.created_by_voter_id == ayu["voter"]["id"]
    again = client.post(f"{API}/comments/{comment['id']}/convert", headers=owner.headers)
    assert again.status_code == 409 and again.json()["error"]["code"] == "share.already_change_request"
    assert _scene(db, scene.id).current_version_number == 1
    # the client sees the version number on the comment
    listing = client.get(share_url(link["token"], "/comments"), headers=ayu["headers"]).json()
    assert listing["items"][0]["created_version_number"] == 1 and listing["items"][0]["status"] == "converted"
    general = client.post(share_url(link["token"], "/comments"), json={"body": "Umum"}, headers=ayu["headers"]).json()
    no_scene = client.post(f"{API}/comments/{general['id']}/convert", headers=owner.headers)
    assert no_scene.status_code == 422 and no_scene.json()["error"]["code"] == "share.change_request_needs_scene"
    on_c = client.post(share_url(link["token"], "/comments"), json={"scene_id": world.scene("C").id, "body": "C"},
                       headers=ayu["headers"]).json()
    _scene(db, world.scene("C").id).deleted_at = utcnow()
    db.commit()
    deleted = client.post(f"{API}/comments/{on_c['id']}/convert", headers=owner.headers)
    assert deleted.status_code == 404 and deleted.json()["error"]["code"] == "scene.not_found"


def test_inbox(client, db, owner, world, link, ayu, make_member, other_org):
    second_world = build_world(db, owner.org_id, venue=world.venue, name="Second event")
    second_link = create_link(client, owner, second_world.event.id)
    _v, second_token = join(client, second_link["token"], name="Dewi")
    url = share_url(link["token"], "/comments")
    old = client.post(url, json={"scene_id": world.scene("A").id, "body": "Lama"}, headers=ayu["headers"]).json()
    cr = client.post(share_url(second_link["token"], "/comments"),
                     json={"scene_id": second_world.scene("A").id, "body": "Ganti warna", "is_change_request": True},
                     headers=voter_headers(second_token)).json()
    done = client.post(url, json={"body": "Sudah beres"}, headers=ayu["headers"]).json()
    client.patch(f"{API}/comments/{done['id']}", json={"status": "resolved"}, headers=owner.headers)
    foreign_world = build_world(db, other_org.org_id, name="Foreign")
    foreign_link = create_link(client, other_org, foreign_world.event.id)
    _f, foreign_token = join(client, foreign_link["token"])
    client.post(share_url(foreign_link["token"], "/comments"), json={"body": "Not yours"},
                headers=voter_headers(foreign_token))

    inbox = client.get(f"{API}/inbox", headers=owner.headers)
    assert inbox.status_code == 200, inbox.text
    data = inbox.json()
    assert [i["comment"]["id"] for i in data["items"]] == [cr["id"], old["id"]] and data["total"] == 2
    first = data["items"][0]
    assert first["event"]["name"] == "Second event" and first["scene"]["label"] == "A"
    assert first["comment"]["is_change_request"] is True and first["reply_count"] == 0
    # new activity on the old thread moves it to the top
    client.post(url, json={"parent_id": old["id"], "body": "Bagaimana?"}, headers=ayu["headers"])
    data = client.get(f"{API}/inbox", headers=owner.headers).json()
    assert [i["comment"]["id"] for i in data["items"]] == [old["id"], cr["id"]]
    assert data["items"][0]["reply_count"] == 1
    crs = client.get(f"{API}/inbox", params={"change_requests_only": True}, headers=owner.headers).json()
    assert [i["comment"]["id"] for i in crs["items"]] == [cr["id"]]
    by_event = client.get(f"{API}/inbox", params={"event_id": world.event.id}, headers=owner.headers).json()
    assert [i["comment"]["id"] for i in by_event["items"]] == [old["id"]]
    paged = client.get(f"{API}/inbox", params={"limit": 1}, headers=owner.headers).json()
    assert paged["total"] == 2 and len(paged["items"]) == 1
    designer = make_member("designer")
    assert client.get(f"{API}/inbox", headers=designer.headers).status_code == 200
    assert client.get(f"{API}/inbox", headers=make_member("crew").headers).status_code == 403
    theirs = client.get(f"{API}/inbox", headers=other_org.headers).json()
    assert theirs["total"] == 1 and theirs["items"][0]["comment"]["body"] == "Not yours"


# =============================================================================================
# favorites
# =============================================================================================
def test_favorites_board(client, db, owner, world, link, ayu):
    url = share_url(link["token"], "/favorites")
    a0, a1, c0 = world.image("A", 0), world.image("A", 1), world.image("C", 0)
    created = client.post(url, json={"image_id": a1.id, "note": "  Suka  "}, headers=ayu["headers"])
    assert created.status_code == 201, created.text
    fav = created.json()
    assert fav["image_id"] == a1.id and fav["scene_id"] == world.scene("A").id
    assert fav["photo_id"] == world.photos[1].id and fav["note"] == "Suka" and fav["favorite_count"] == 1
    assert fav["image"]["is_ai_preview"] is True and fav["image"]["url"].startswith("/files/")
    again = client.post(url, json={"image_id": a1.id, "note": "Suka sekali"}, headers=ayu["headers"])
    assert again.status_code == 200 and again.json()["note"] == "Suka sekali" and again.json()["id"] == fav["id"]
    keep_note = client.post(url, json={"image_id": a1.id}, headers=ayu["headers"])
    assert keep_note.status_code == 200 and keep_note.json()["note"] == "Suka sekali"
    blank_note = client.post(url, json={"image_id": a1.id, "note": "   "}, headers=ayu["headers"])
    assert blank_note.status_code == 200 and blank_note.json()["note"] is None
    client.post(url, json={"image_id": a1.id, "note": "Suka sekali"}, headers=ayu["headers"])
    null_note = client.post(url, json={"image_id": c0.id, "note": None}, headers=ayu["headers"])
    assert null_note.status_code == 201 and null_note.json()["note"] is None
    client.post(url, json={"image_id": a0.id}, headers=ayu["headers"])
    _b, budi = join(client, link["token"], name="Budi")
    client.post(url, json={"image_id": a0.id}, headers=voter_headers(budi))

    board = client.get(url, headers=ayu["headers"])
    assert board.status_code == 200
    data = board.json()
    assert data["total"] == 3
    assert [(g["label"], [a["photo_id"] for a in g["areas"]]) for g in data["groups"]] == [
        ("A", [world.photos[0].id, world.photos[1].id]), ("C", [world.photos[0].id])]
    first_area = data["groups"][0]["areas"][0]
    assert first_area["shot_type"] == "pelaminan" and first_area["favorites"][0]["favorite_count"] == 2
    assert data["groups"][1]["areas"][0]["favorites"][0]["image"]["mode"] == "inspiration"
    me = client.get(share_url(link["token"], "/me"), headers=ayu["headers"]).json()
    assert set(me["favorite_image_ids"]) == {a0.id, a1.id, c0.id}
    page = client.get(share_url(link["token"]), headers=ayu["headers"]).json()
    assert page["my_favorite_image_ids"] == me["favorite_image_ids"]
    budi_board = client.get(url, headers=voter_headers(budi)).json()
    assert budi_board["total"] == 1

    for image in (world.hidden_images[0], world.image("B", 0)):
        hidden = client.post(url, json={"image_id": image.id}, headers=ayu["headers"])
        assert hidden.status_code == 404 and hidden.json()["error"]["code"] == "share.image_not_found"
    assert client.post(url, json={"image_id": a0.id, "note": "x" * 501}, headers=ayu["headers"]).status_code == 422
    assert client.post(url, json={"image_id": a0.id}).status_code == 401

    removed = client.delete(share_url(link["token"], f"/favorites/{a1.id}"), headers=ayu["headers"])
    assert removed.status_code == 200 and removed.json() == {"ok": True}
    assert client.delete(share_url(link["token"], f"/favorites/{a1.id}"), headers=ayu["headers"]).status_code == 200
    assert client.get(url, headers=ayu["headers"]).json()["total"] == 2
    # an option hidden again drops out of the board (the favorite itself is kept)
    _scene(db, world.scene("C").id).status = "internal_review"
    db.commit()
    data = client.get(url, headers=ayu["headers"]).json()
    assert data["total"] == 1 and [g["label"] for g in data["groups"]] == ["A"]


# =============================================================================================
# proposal
# =============================================================================================
def _quote(db, world, number: str, *, shared: bool, proposal: dict) -> Quote:
    bom = BillOfMaterials(event_id=world.event.id, org_id=world.org_id, scene_id=world.scene("A").id)
    db.add(bom)
    db.flush()
    quote = Quote(event_id=world.event.id, org_id=world.org_id, bom_id=bom.id, number=number, status="sent",
                  subtotal=40_000_000, tax_amount=4_400_000, total=44_400_000, valid_until=date(2027, 1, 31),
                  share_with_client=shared, proposal=proposal)
    db.add(quote)
    db.commit()
    return quote


def test_proposal_gating(client, db, owner, world, link):
    url = share_url(link["token"], "/proposal")
    none = client.get(url, params={"lang": "en"})
    assert none.status_code == 404 and none.json()["error"]["code"] == "share.no_proposal"
    assert none.json()["error"]["message"] == "No proposal has been shared yet."
    pdf_key = f"orgs/{world.org_id}/quotes/q1/proposal.pdf"
    hidden = _quote(db, world, "Q-2026-0001", shared=False, proposal={"status": "ready", "pdf_key": pdf_key})
    assert client.get(url).status_code == 404
    queued = _quote(db, world, "Q-2026-0002", shared=True, proposal={"status": "queued", "pdf_key": pdf_key})
    assert client.get(url).status_code == 404  # a regeneration is pending: hidden until ready again
    no_pdf = _quote(db, world, "Q-2026-0004", shared=True, proposal={"status": "ready"})
    assert client.get(url).status_code == 404 and no_pdf.id
    assert client.get(share_url(link["token"])).json()["proposal_available"] is False
    ready = _quote(db, world, "Q-2026-0003", shared=True,
                   proposal={"status": "ready", "pdf_key": pdf_key, "generated_at": "2026-10-04T08:00:00Z",
                             "text": {"intro": "secret draft"}})
    response = client.get(url)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["quote_number"] == "Q-2026-0003" and body["total"] == 44_400_000 and body["currency"] == "IDR"
    assert body["valid_until"] == "2027-01-31" and body["generated_at"].startswith("2026-10-04T08:00:00")
    assert body["pdf_url"].startswith("/files/orgs/") and "sig=" in body["pdf_url"]
    assert "secret draft" not in response.text and "bom" not in response.text
    assert client.get(share_url(link["token"])).json()["proposal_available"] is True
    # another event's quote is never used
    other = build_world(db, owner.org_id, venue=world.venue, name="Other")
    other_link = create_link(client, owner, other.event.id)
    assert client.get(share_url(other_link["token"], "/proposal")).status_code == 404
    # the link may hide the proposal
    no_view = create_link(client, owner, world.event.id, permissions={"view_proposal": False})
    denied = client.get(share_url(no_view["token"], "/proposal"))
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "share.permission_denied"
    assert client.get(share_url(no_view["token"])).json()["proposal_available"] is False
    assert hidden.id and queued.id and ready.id


# =============================================================================================
# concurrency: unique-constraint conflicts inside the upsert savepoints
# =============================================================================================
class _StaleFirstRead:
    """Session proxy whose first ``scalar()`` misses a row inserted concurrently (simulates a race)."""

    def __init__(self, session):
        self._session = session
        self._first = True

    def scalar(self, *args, **kwargs):
        if self._first:
            self._first = False
            return None
        return self._session.scalar(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._session, name)


def test_concurrent_vote_and_favorite_upserts_fall_back_to_update(client, db, world, link, ayu):
    from app.core.deps import resolve_share_context
    from app.db.models import Favorite
    from app.schemas.share import FavoriteCreate, VoteIn
    from app.services.share.favorites import add_favorite
    from app.services.share.votes import put_vote

    a = world.scene("A").id
    client.put(share_url(link["token"], "/votes"), json={"scene_id": a, "rating": 2}, headers=ayu["headers"])
    client.post(share_url(link["token"], "/favorites"), json={"image_id": world.image("A", 0).id, "note": "old"},
                headers=ayu["headers"])
    share = resolve_share_context(db, link["token"], voter_token=ayu["token"], rate_limit=False)
    result = put_vote(_StaleFirstRead(db), share, share.voter, VoteIn(scene_id=a, preferred=True))
    assert result.vote.preferred is True and result.vote.rating == 2
    db.expire_all()
    assert len(db.scalars(select(Vote).where(Vote.voter_id == ayu["voter"]["id"])).all()) == 1
    share = resolve_share_context(db, link["token"], voter_token=ayu["token"], rate_limit=False)
    favorite, created = add_favorite(_StaleFirstRead(db), share, share.voter,
                                     FavoriteCreate(image_id=world.image("A", 0).id, note="new"))
    assert created is False and favorite.note == "new"
    db.expire_all()
    assert len(db.scalars(select(Favorite).where(Favorite.voter_id == ayu["voter"]["id"])).all()) == 1


# =============================================================================================
# UU PDP: client erasure helper
# =============================================================================================
def test_anonymize_event_voters_for_client_erasure(client, db, owner, world, link, ayu):
    from app.db.models import ShareLink, Voter
    from app.services.share.voters import ANONYMIZED_VOTER_NAME, anonymize_event_voters

    other = build_world(db, owner.org_id, venue=world.venue, name="Untouched")
    other_link = create_link(client, owner, other.event.id)
    _o, other_token = join(client, other_link["token"], name="Keep me")
    client.put(share_url(link["token"], "/votes"), json={"scene_id": world.scene("A").id, "preferred": True},
               headers=ayu["headers"])
    assert anonymize_event_voters(db, [world.event.id], revoke_links=False) == 1
    db.commit()
    db.expire_all()
    voter = db.get(Voter, ayu["voter"]["id"])
    assert voter.name == ANONYMIZED_VOTER_NAME and voter.last_seen_at is None
    page = client.get(share_url(link["token"]), headers=ayu["headers"]).json()
    assert page["voter"] is None and page["voter_token_invalid"] is True  # the old token is dead
    summary = client.get(share_url(link["token"], "/votes/summary")).json()
    assert summary["scenes"][0]["voters"][0]["name"] == ANONYMIZED_VOTER_NAME  # the vote itself is kept
    assert anonymize_event_voters(db, [world.event.id]) == 1
    db.commit()
    db.expire_all()
    assert db.get(ShareLink, link["id"]).revoked_at is not None
    assert client.get(share_url(link["token"])).status_code == 404
    # other events are untouched
    assert client.get(share_url(other_link["token"]), headers=voter_headers(other_token)).json()["voter"]["name"] \
        == "Keep me"
    assert anonymize_event_voters(db, []) == 0
