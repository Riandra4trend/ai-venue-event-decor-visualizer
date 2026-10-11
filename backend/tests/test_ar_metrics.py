"""PRD pilot goal metrics ``GET /metrics/pilot`` (seeded data → exact numbers; empty data → nulls)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from conftest import API, orm_event, orm_photo, orm_scene, orm_venue

from app.core.ids import new_token
from app.core.security import hash_token
from app.db.models import (
    BillOfMaterials,
    ChecklistItem,
    Comment,
    GeneratedImage,
    Generation,
    PreviewRating,
    Quote,
    SceneVersion,
    SetupGuide,
    ShareLink,
    User,
    Vote,
    Voter,
)
from app.services.ar import metrics as M

T0 = datetime(2026, 9, 10, 3, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------------------------
# factories
# ---------------------------------------------------------------------------------------------
def generation(db: Any, org_id: str, photo: Any, *, mode: str = "catalog", status: str = "succeeded",
               timing: dict[str, Any] | None = None, created_at: datetime = T0) -> Generation:
    row = Generation(org_id=org_id, photo_id=photo.id, mode=mode, status=status, timing=timing or {},
                     created_at=created_at)
    db.add(row)
    db.flush()
    return row


def image(db: Any, org_id: str, gen: Generation, *, kind: str = "preview", deleted: bool = False,
          created_at: datetime = T0) -> GeneratedImage:
    row = GeneratedImage(org_id=org_id, photo_id=gen.photo_id, generation_id=gen.id, kind=kind,
                         image_key=f"orgs/{org_id}/previews/{uuid.uuid4().hex}/image.jpg",
                         deleted_at=T0 if deleted else None, created_at=created_at)
    db.add(row)
    db.flush()
    return row


def rating(db: Any, img: GeneratedImage, user_id: str, *, venue_fidelity: bool | None = None,
           buildable: bool | None = None, created_at: datetime = T0) -> PreviewRating:
    row = PreviewRating(image_id=img.id, user_id=user_id, venue_fidelity=venue_fidelity, buildable=buildable,
                        created_at=created_at)
    db.add(row)
    db.flush()
    return row


def extra_user(db: Any) -> User:
    user = User(email=f"rater-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", full_name="Rater")
    db.add(user)
    db.flush()
    return user


def event_with_scene(db: Any, org_id: str, venue: Any, *, status: str, created_at: datetime = T0,
                     deleted: bool = False) -> tuple[Any, Any]:
    event = orm_event(db, org_id, venue, status=status, created_at=created_at, deleted_at=T0 if deleted else None)
    scene = orm_scene(db, event)
    return event, scene


def versions(db: Any, scene: Any, *sources: str) -> None:
    for number, source in enumerate(sources, start=1):
        db.add(SceneVersion(scene_id=scene.id, number=number, snapshot={}, source=source))
    db.flush()


def quote(db: Any, event: Any, scene: Any, *, status: str, proposal_after: timedelta | None = None) -> Quote:
    bom = BillOfMaterials(event_id=event.id, org_id=event.org_id, scene_id=scene.id)
    db.add(bom)
    db.flush()
    proposal: dict[str, Any] = {"status": "none"}
    if proposal_after is not None:
        generated = event.created_at + proposal_after
        proposal = {"status": "ready", "generated_at": generated.isoformat().replace("+00:00", "Z")}
    row = Quote(event_id=event.id, org_id=event.org_id, bom_id=bom.id, number=f"Q-2026-{uuid.uuid4().hex[:6]}",
                status=status, proposal=proposal)
    db.add(row)
    db.flush()
    return row


# ---------------------------------------------------------------------------------------------
# seeded data → exact numbers
# ---------------------------------------------------------------------------------------------
@pytest.fixture
def seeded(db: Any, owner: Any, other_org: Any) -> dict[str, Any]:
    org = owner.org_id
    venue = orm_venue(db, org)
    photo = orm_photo(db, venue, org)
    rater = extra_user(db)

    # B5's pipeline format: queue wait + run time is what the decorator waits for (1.5 s + 8.5 s)
    g1 = generation(db, org, photo, timing={"queued_ms": 1500.0, "run_ms": 8500.0, "per_variation_ms": [8000.0],
                                            "prepare_ms": 200.0, "edit_ms": 7000.0, "quality_ms": 600.0,
                                            "store_ms": 200.0, "working_size": [1024, 768]})
    g2 = generation(db, org, photo, mode="inspiration", timing={"total_s": 15})
    g3 = generation(db, org, photo, timing={"queued_at": "2026-09-10T03:00:00Z", "finished_at": "2026-09-10T03:00:20Z"})
    g4 = generation(db, org, photo, timing={"elapsed_ms": 30000})
    generation(db, org, photo, status="failed", timing={"total_ms": 1000})
    recolor = generation(db, org, photo, mode="recolor",
                         timing={"queued_ms": 0.0, "run_ms": 500.0, "per_variation_ms": [500.0]})
    generation(db, org, photo, timing={})
    generation(db, org, photo, timing={"total_ms": "fast", "queued_at": "garbage"})

    c1, c2, c3 = image(db, org, g1), image(db, org, g3), image(db, org, g4)
    i1 = image(db, org, g2)
    gone = image(db, org, g1, deleted=True)
    image(db, org, recolor, kind="recolor")
    rating(db, c1, owner.user_id, venue_fidelity=True, buildable=True)
    rating(db, c2, owner.user_id, venue_fidelity=True, buildable=False)
    rating(db, c3, owner.user_id, venue_fidelity=False, buildable=True)
    rating(db, i1, owner.user_id, venue_fidelity=True, buildable=True)  # inspiration: not "buildable"-rated
    rating(db, gone, owner.user_id, venue_fidelity=False, buildable=False)  # deleted image
    rating(db, c1, rater.id)  # no verdicts

    e1, s1a = event_with_scene(db, org, venue, status="booked")
    s1b = orm_scene(db, e1, label="B", name="Option B")
    e2, s2 = event_with_scene(db, org, venue, status="completed")
    e3, s3 = event_with_scene(db, org, venue, status="lead")
    e4, s4 = event_with_scene(db, org, venue, status="booked", deleted=True)
    e5, s5 = event_with_scene(db, org, venue, status="lead")
    versions(db, s1a, "change_request", "change_request", "manual")
    versions(db, s1b, "auto")
    versions(db, s2, "change_request", "auto")
    versions(db, s3, *(["change_request"] * 5))
    versions(db, s4, *(["change_request"] * 7))

    quote(db, e1, s1a, status="accepted", proposal_after=timedelta(hours=1))
    quote(db, e1, s1a, status="draft", proposal_after=timedelta(hours=3))
    quote(db, e2, s2, status="sent", proposal_after=timedelta(hours=4))
    quote(db, e3, s3, status="sent")
    quote(db, e4, s4, status="accepted", proposal_after=timedelta(minutes=5))
    quote(db, e5, s5, status="draft")

    guide = SetupGuide(event_id=e1.id, scene_id=s1a.id)
    db.add(guide)
    db.flush()
    for planned, actual in ((10, 10), (10, 11), (10, 12), (0, 0), (5, None)):
        db.add(ChecklistItem(guide_id=guide.id, title="item", quantity_planned=planned, quantity_actual=actual,
                             checked_at=T0 if actual is not None else None))
    deleted_guide = SetupGuide(event_id=e4.id, scene_id=s4.id)
    db.add(deleted_guide)
    db.flush()
    db.add(ChecklistItem(guide_id=deleted_guide.id, title="x", quantity_planned=1, quantity_actual=50))

    link1 = ShareLink(event_id=e1.id, org_id=org, token=new_token(32), access_count=7)
    link2 = ShareLink(event_id=e2.id, org_id=org, token=new_token(32), access_count=5)
    link4 = ShareLink(event_id=e4.id, org_id=org, token=new_token(32), access_count=100)
    db.add_all([link1, link2, link4])
    db.flush()
    voter = Voter(share_link_id=link1.id, event_id=e1.id, name="Ibu", token_hash=hash_token(new_token(16)))
    db.add(voter)
    db.flush()
    db.add_all([Vote(event_id=e1.id, voter_id=voter.id, scene_id=s1a.id, preferred=True),
                Vote(event_id=e1.id, voter_id=voter.id, scene_id=s1b.id)])
    db.add_all([Comment(event_id=e.id, body="hi", author_type="voter") for e in (e1, e1, e2, e4)])

    # another organization's data never counts
    other_venue = orm_venue(db, other_org.org_id)
    other_photo = orm_photo(db, other_venue, other_org.org_id)
    other_gen = generation(db, other_org.org_id, other_photo, timing={"total_ms": 1000})
    rating(db, image(db, other_org.org_id, other_gen), other_org.user_id, venue_fidelity=False, buildable=False)
    other_event, other_scene = event_with_scene(db, other_org.org_id, other_venue, status="booked")
    versions(db, other_scene, "change_request")
    quote(db, other_event, other_scene, status="rejected", proposal_after=timedelta(hours=10))
    db.commit()
    return {"e1": e1}


def test_seeded_metrics_are_exact(client: Any, owner: Any, make_member: Any, seeded: dict[str, Any]) -> None:
    sales = make_member("sales")
    response = client.get(f"{API}/metrics/pilot", headers=sales.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["period"] == {"from": None, "to": None, "previous_from": None, "previous_to": None}
    assert body["preview_speed"] == {
        "p50_s": 17.5, "p90_s": 27.0, "count": 4, "met": False,
        "target": {"label": "≤20 s", "comparison": "<=", "value": 20.0, "unit": "s"}}
    assert body["venue_fidelity"] == {
        "rate_pct": 75.0, "positive": 3, "rated": 4, "met": False,
        "target": {"label": "≥90%", "comparison": ">=", "value": 90.0, "unit": "%"}}
    assert body["buildable"] == {
        "rate_pct": 66.7, "positive": 2, "rated": 3, "met": False,
        "target": {"label": "≥80%", "comparison": ">=", "value": 80.0, "unit": "%"}}
    assert body["revisions"] == {
        "booked_events": 2, "change_request_rounds": 3, "total_versions": 6, "rounds_per_booked_event": 1.5,
        "versions_per_booked_event": 3.0, "previous_rounds_per_booked_event": None, "change_pct": None, "met": None,
        "target": {"label": "−40%", "comparison": "change<=", "value": -40.0, "unit": "%"}}
    assert body["time_to_first_proposal"] == {
        "median_hours": 2.5, "count": 2, "met": False,
        "target": {"label": "≤2 h", "comparison": "<=", "value": 2.0, "unit": "h"}}
    assert body["conversion"] == {
        "events_with_sent_quote": 3, "converted": 2, "rate_pct": 66.7, "previous_rate_pct": None, "change_pct": None,
        "met": None, "target": {"label": "+20%", "comparison": "change>=", "value": 20.0, "unit": "%"}}
    assert body["bom_accuracy"] == {
        "lines": 4, "within_tolerance": 3, "rate_pct": 75.0, "mean_abs_deviation_pct": 7.5, "tolerance_pct": 10.0,
        "met": True, "target": {"label": "±10%", "comparison": "within", "value": 10.0, "unit": "%"}}
    assert body["counts"] == {"events": 4, "previews": 4, "share_views": 12, "votes": 2, "comments": 3}
    assert client.get(f"{API}/metrics/pilot", headers=owner.headers).json()["counts"] == body["counts"]


def test_empty_data_gives_nulls(client: Any, owner: Any) -> None:
    response = client.get(f"{API}/metrics/pilot", headers=owner.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["preview_speed"]["p50_s"] is None and body["preview_speed"]["p90_s"] is None
    assert body["preview_speed"]["count"] == 0 and body["preview_speed"]["met"] is None
    for key in ("venue_fidelity", "buildable"):
        assert body[key]["rate_pct"] is None and body[key]["rated"] == 0 and body[key]["met"] is None
    assert body["revisions"]["rounds_per_booked_event"] is None and body["revisions"]["booked_events"] == 0
    assert body["time_to_first_proposal"]["median_hours"] is None
    assert body["conversion"]["rate_pct"] is None and body["conversion"]["met"] is None
    assert body["bom_accuracy"]["rate_pct"] is None and body["bom_accuracy"]["mean_abs_deviation_pct"] is None
    assert body["counts"] == {"events": 0, "previews": 0, "share_views": 0, "votes": 0, "comments": 0}
    bounded = client.get(f"{API}/metrics/pilot", params={"from": "2026-01-01", "to": "2026-01-31"},
                         headers=owner.headers).json()
    assert bounded["revisions"]["change_pct"] is None and bounded["conversion"]["previous_rate_pct"] is None


def test_period_filter_and_previous_period(client: Any, owner: Any, db: Any) -> None:
    """Asia/Jakarta days; relative targets compare with the previous period of equal length."""
    org = owner.org_id
    venue = orm_venue(db, org)
    photo = orm_photo(db, venue, org)
    sept = datetime(2026, 9, 10, 3, 0, tzinfo=UTC)
    aug = datetime(2026, 8, 15, 3, 0, tzinfo=UTC)
    october = datetime(2026, 10, 20, 3, 0, tzinfo=UTC)
    first_local_minute = datetime(2026, 8, 31, 17, 30, tzinfo=UTC)  # 1 Sept 00:30 in Jakarta → current period
    last_aug_local = datetime(2026, 8, 31, 16, 30, tzinfo=UTC)  # 31 Aug 23:30 in Jakarta → previous period

    generation(db, org, photo, timing={"total_s": 12}, created_at=sept)
    generation(db, org, photo, timing={"total_s": 50}, created_at=october)

    def booked(created: datetime, change_requests: int, status: str = "booked") -> tuple[Any, Any]:
        event, scene = event_with_scene(db, org, venue, status=status, created_at=created)
        versions(db, scene, *(["change_request"] * change_requests))
        return event, scene

    ec1, sc1 = booked(sept, 1)
    ec2, sc2 = booked(first_local_minute, 2, status="completed")
    ep1, sp1 = booked(aug, 4)
    ep2, sp2 = booked(last_aug_local, 2, status="completed")
    booked(october, 10)
    ec3, sc3 = event_with_scene(db, org, venue, status="lead", created_at=sept)
    ep3, sp3 = event_with_scene(db, org, venue, status="lead", created_at=aug)
    ep4, sp4 = event_with_scene(db, org, venue, status="lost", created_at=aug)
    quote(db, ec1, sc1, status="accepted", proposal_after=timedelta(hours=1))
    quote(db, ec2, sc2, status="sent")
    quote(db, ec3, sc3, status="sent")
    quote(db, ep1, sp1, status="accepted")
    quote(db, ep2, sp2, status="sent")
    quote(db, ep3, sp3, status="sent")
    quote(db, ep4, sp4, status="expired")
    db.commit()

    response = client.get(f"{API}/metrics/pilot", params={"from": "2026-09-01", "to": "2026-09-30"},
                          headers=owner.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["period"] == {"from": "2026-09-01", "to": "2026-09-30", "previous_from": "2026-08-02",
                              "previous_to": "2026-08-31"}
    assert body["preview_speed"]["p50_s"] == 12.0 and body["preview_speed"]["count"] == 1
    assert body["preview_speed"]["met"] is True
    revisions = body["revisions"]
    assert revisions["booked_events"] == 2 and revisions["rounds_per_booked_event"] == 1.5
    assert revisions["previous_rounds_per_booked_event"] == 3.0
    assert revisions["change_pct"] == -50.0 and revisions["met"] is True
    conversion = body["conversion"]
    assert conversion["events_with_sent_quote"] == 3 and conversion["converted"] == 2
    assert conversion["rate_pct"] == 66.7 and conversion["previous_rate_pct"] == 50.0
    assert conversion["change_pct"] == 33.4 and conversion["met"] is True
    assert body["time_to_first_proposal"]["median_hours"] == 1.0 and body["time_to_first_proposal"]["met"] is True
    assert body["counts"]["events"] == 3

    only_from = client.get(f"{API}/metrics/pilot", params={"from": "2026-10-01"}, headers=owner.headers).json()
    assert only_from["revisions"]["booked_events"] == 1 and only_from["revisions"]["change_pct"] is None
    assert only_from["period"]["previous_from"] is None


def test_permissions_and_validation(client: Any, owner: Any, make_member: Any) -> None:
    url = f"{API}/metrics/pilot"
    for role, expected in (("designer", 403), ("crew", 403), ("sales", 200)):
        assert client.get(url, headers=make_member(role).headers).status_code == expected, role
    assert client.get(url).status_code == 401
    response = client.get(url, params={"from": "2026-09-30", "to": "2026-09-01"}, headers=owner.headers)
    assert response.status_code == 422 and response.json()["error"]["code"] == "ar.metrics_invalid_period"
    response = client.get(url, params={"from": "yesterday"}, headers=owner.headers)
    assert response.status_code == 422 and response.json()["error"]["code"] == "validation_error"


# ---------------------------------------------------------------------------------------------
# unit tests
# ---------------------------------------------------------------------------------------------
def test_percentile_and_helpers() -> None:
    assert M.percentile([], 0.5) is None
    assert M.percentile([7], 0.9) == 7
    assert M.percentile([10, 15, 20, 30], 0.5) == 17.5
    assert M.percentile([30, 10, 20, 15], 0.9) == pytest.approx(27.0)
    assert M.percentile([1, 2, 3, 4, 5], 1.0) == 5 and M.percentile([1, 2, 3], 0.0) == 1
    assert M.generation_seconds({"total_ms": 2500}) == 2.5
    assert M.generation_seconds({"queued_ms": 1200.0, "run_ms": 8800.0, "per_variation_ms": [8000.0]}) == 10.0
    assert M.generation_seconds({"run_ms": 5000}) == 5.0 and M.generation_seconds({"queued_ms": 900}) is None
    assert M.generation_seconds({"duration_s": 3}) == 3
    assert M.generation_seconds({"started_at": "2026-01-01T00:00:00Z", "finished_at": "2026-01-01T00:00:09Z"}) == 9
    assert M.generation_seconds({"started_at": "2026-01-01T00:00:09Z", "finished_at": "2026-01-01T00:00:00Z"}) is None
    assert M.generation_seconds({"total_ms": -5}) is None and M.generation_seconds(None) is None
    assert M.bom_deviation_pct(10, 11) == pytest.approx(10.0) and M.bom_deviation_pct(0, 0) == 0
    assert M.bom_deviation_pct(0, 2) == 100.0
    assert M.previous_period(date(2026, 9, 1), date(2026, 9, 30)) == (date(2026, 8, 2), date(2026, 8, 31))
    assert M.previous_period(None, date(2026, 9, 30)) is None
    period = M.make_period(date(2026, 9, 1), date(2026, 9, 1), "Asia/Jakarta")
    assert period.start == datetime(2026, 8, 31, 17, 0, tzinfo=UTC)
    assert period.end == datetime(2026, 9, 1, 17, 0, tzinfo=UTC)
    assert period.contains(datetime(2026, 9, 1, 0, 0)) and not period.contains(datetime(2026, 9, 1, 17, 0, tzinfo=UTC))
