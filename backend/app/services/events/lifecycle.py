"""Event and option (scene) status transitions (DV-FR-50/91/92).

Event pipeline (``events.invalid_transition`` 409 for anything else)::

    lead → concept → proposal_sent → approved → booked → completed
    any active status (lead … booked) → cancelled | lost
    cancelled | lost → lead            (reopen)

Option pipeline (``events.invalid_scene_transition`` 409 for anything else)::

    draft ↔ internal_review
    draft | internal_review → client_visible        (scene.approve; auto version "Shared with client")
    client_visible → client_selected → approved      (scene.approve; auto version "Approved")
    client_visible → approved                        (approval without a client selection on the share page)
    client_visible → draft | internal_review         (hide from the client again)
    client_selected → client_visible                 (selection withdrawn)
    approved → client_visible                        (scene.approve; approval withdrawn)
    any → archived (scene.write);  archived → draft

Approving an option sets ``event.approved_scene_id``, moves a previously approved option of the event back to
``client_visible`` and moves the event to ``approved`` when it is earlier in the pipeline (lead, concept,
proposal_sent). Leaving ``approved`` clears ``event.approved_scene_id``.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import OrgContext
from app.core.enums import EventStatus, SceneStatus, VersionSource, enum_label
from app.core.errors import Conflict
from app.core.i18n import t
from app.db.models.event import Event, Scene, SceneVersion
from app.services.versioning import create_version

EVENT_PIPELINE: tuple[str, ...] = (
    EventStatus.lead,
    EventStatus.concept,
    EventStatus.proposal_sent,
    EventStatus.approved,
    EventStatus.booked,
    EventStatus.completed,
)
ACTIVE_EVENT_STATUSES: frozenset[str] = frozenset(EVENT_PIPELINE[:-1])
CLOSED_EVENT_STATUSES: frozenset[str] = frozenset({EventStatus.cancelled, EventStatus.lost})
#: Events in these statuses cannot be deleted.
UNDELETABLE_EVENT_STATUSES: frozenset[str] = frozenset({EventStatus.booked, EventStatus.completed})
#: Event statuses that approving an option moves to ``approved``.
PRE_APPROVAL_EVENT_STATUSES: frozenset[str] = frozenset(
    {EventStatus.lead, EventStatus.concept, EventStatus.proposal_sent}
)

SCENE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    SceneStatus.draft: (SceneStatus.internal_review, SceneStatus.client_visible, SceneStatus.archived),
    SceneStatus.internal_review: (SceneStatus.draft, SceneStatus.client_visible, SceneStatus.archived),
    SceneStatus.client_visible: (
        SceneStatus.client_selected,
        SceneStatus.approved,
        SceneStatus.internal_review,
        SceneStatus.draft,
        SceneStatus.archived,
    ),
    SceneStatus.client_selected: (SceneStatus.approved, SceneStatus.client_visible, SceneStatus.archived),
    SceneStatus.approved: (SceneStatus.client_visible, SceneStatus.archived),
    SceneStatus.archived: (SceneStatus.draft,),
}


# ---------------------------------------------------------------------------------------------
# events
# ---------------------------------------------------------------------------------------------
def event_next_statuses(status: str) -> list[str]:
    """Statuses an event in *status* may move to."""
    allowed: list[str] = []
    if status in EVENT_PIPELINE and status != EventStatus.completed:
        allowed.append(str(EVENT_PIPELINE[EVENT_PIPELINE.index(status) + 1]))
    if status in ACTIVE_EVENT_STATUSES:
        allowed += [str(EventStatus.cancelled), str(EventStatus.lost)]
    if status in CLOSED_EVENT_STATUSES:
        allowed.append(str(EventStatus.lead))
    return allowed


def check_event_transition(current: str, target: str, locale: str | None) -> bool:
    """``True`` when *target* differs from *current* and is allowed; ``False`` for no change; 409 otherwise."""
    if current == target:
        return False
    allowed = event_next_statuses(current)
    if target not in allowed:
        raise Conflict(
            "events.invalid_transition",
            params={
                "from_status": enum_label("EventStatus", current, locale or "id"),
                "to_status": enum_label("EventStatus", target, locale or "id"),
            },
            details={"from": current, "to": target, "allowed": allowed},
        )
    return True


# ---------------------------------------------------------------------------------------------
# scenes
# ---------------------------------------------------------------------------------------------
def scene_next_statuses(status: str) -> list[str]:
    """Statuses an option in *status* may move to."""
    return [str(s) for s in SCENE_TRANSITIONS.get(status, ())]


def scene_transition_permission(current: str, target: str) -> str:
    """Permission needed to move an option from *current* to *target*.

    Sharing with the client (draft/internal_review → client_visible), approving and withdrawing an approval need
    ``scene.approve``; every other change (incl. archiving) needs ``scene.write``.
    """
    if target == SceneStatus.archived:
        return "scene.write"
    if target == SceneStatus.approved:
        return "scene.approve"
    if target == SceneStatus.client_visible and current in (
        SceneStatus.draft,
        SceneStatus.internal_review,
        SceneStatus.approved,
    ):
        return "scene.approve"
    return "scene.write"


def _approved_others(db: Session, scene: Scene) -> list[Scene]:
    return list(
        db.scalars(
            select(Scene).where(
                Scene.event_id == scene.event_id,
                Scene.id != scene.id,
                Scene.status == SceneStatus.approved.value,
                Scene.deleted_at.is_(None),
            )
        ).all()
    )


def change_scene_status(
    db: Session, ctx: OrgContext, scene: Scene, target: str, *, locale: str | None = None
) -> dict[str, Any]:
    """Move *scene* to *target* with every side effect (versions, approval). The caller commits.

    Returns ``{"changed": bool, "version": SceneVersion | None, "demoted_scene_ids": [...], "event": Event}``.
    Raises 409 ``events.invalid_scene_transition`` / 403 ``auth.forbidden``.
    """
    locale = locale or ctx.locale
    current = str(scene.status)
    target = str(target)
    event = db.get(Event, scene.event_id)
    result: dict[str, Any] = {"changed": False, "version": None, "demoted_scene_ids": [], "event": event}
    if current == target:
        return result
    if target not in SCENE_TRANSITIONS.get(current, ()):
        raise Conflict(
            "events.invalid_scene_transition",
            params={
                "from_status": enum_label("SceneStatus", current, locale),
                "to_status": enum_label("SceneStatus", target, locale),
            },
            details={"from": current, "to": target, "allowed": scene_next_statuses(current)},
        )
    ctx.require(scene_transition_permission(current, target))

    scene.status = target
    version: SceneVersion | None = None
    if target == SceneStatus.approved:
        demoted = _approved_others(db, scene)
        for other in demoted:
            other.status = SceneStatus.client_visible.value
        result["demoted_scene_ids"] = [s.id for s in demoted]
        if event is not None:
            event.approved_scene_id = scene.id
            if event.status in PRE_APPROVAL_EVENT_STATUSES:
                event.status = EventStatus.approved.value
        db.flush()
        version = create_version(
            db, scene, message=t("events.version_approved", locale), source=VersionSource.auto, user_id=ctx.user.id
        )
    else:
        if current == SceneStatus.approved and event is not None and event.approved_scene_id == scene.id:
            event.approved_scene_id = None
        db.flush()
        if target == SceneStatus.client_visible and current in (SceneStatus.draft, SceneStatus.internal_review):
            version = create_version(
                db, scene, message=t("events.version_shared", locale), source=VersionSource.auto, user_id=ctx.user.id
            )
    result["changed"] = True
    result["version"] = version
    return result


__all__ = [
    "ACTIVE_EVENT_STATUSES",
    "CLOSED_EVENT_STATUSES",
    "EVENT_PIPELINE",
    "PRE_APPROVAL_EVENT_STATUSES",
    "SCENE_TRANSITIONS",
    "UNDELETABLE_EVENT_STATUSES",
    "change_scene_status",
    "check_event_transition",
    "event_next_statuses",
    "scene_next_statuses",
    "scene_transition_permission",
]
