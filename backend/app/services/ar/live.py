"""Multi-device live sync of AR / 3D scenes over WebSocket (ARCHITECTURE §5.9, DV-FR-106).

Endpoint: ``WS /api/v1/ws/scenes/{scene_id}``.

Authentication (query parameters, browsers cannot set WebSocket headers):

* vendor users: ``?access_token=<JWT>&org_id=<org>`` (``Authorization: Bearer`` is accepted too); the member
  needs ``event.read``; ops need ``ar.edit``;
* clients: ``?share_token=<link token>[&voter_token=…][&share_session=…]``; the link needs ``view_ar`` and the
  scene must be visible through it (client-facing status, within ``scene_ids``). Share viewers are
  read-only; without a voter token they join as a guest;
* ``?lang=id|en`` selects the language of error messages (default: user / link / organization locale).

The connection is accepted first and then closed with an application close code, so browsers see the
code (a rejected handshake would only surface as 1006). Before closing, the server sends
``{"type": "error", "error": {"code", "message", "details", "request_id"}}``.

======  ==========================================================================================
code    meaning
======  ==========================================================================================
4401    unauthenticated (no/invalid token, invalid voter token, PIN session missing)
4403    forbidden (no ``event.read`` / link without ``view_ar`` / not a member of ``org_id``)
4404    not found (unknown, deleted or foreign scene; scene not visible through the link; link expired)
4408    idle timeout (no message for 120 s – send ``{"type": "ping"}`` every ~30 s)
4429    too many connection attempts (share-link rate limit)
1009    message larger than 64 KB
1011    internal error
1013    room full (50 clients per scene) or client too slow to receive
======  ==========================================================================================

Messages (JSON text frames, ≤ 64 KB):

* server → client on connect: ``{"type": "hello", "scene_id", "revision", "you": {"client_id", "name",
  "role", "can_edit", "kind"}, "presence": [...], "items": [AR items], "server_time", "limits"}``;
* client → server: ``{"type": "op", "op_id", "op": "item.add"|"item.update"|"item.remove", "item"?,
  "item_id"?, "patch"?: {position?, rotation?, scale?, variant_id?, locked?}}``,
  ``{"type": "presence", "pose"?: {"position": [x,y,z], "rotation": [x,y,z,w]}, "status"?: "viewing"|"editing"}``,
  ``{"type": "ping"}``;
* server → every client (incl. the sender): ``{"type": "op_applied", "op_id", "by", "by_name", "revision",
  "op", "item"?, "item_id"}`` – the op was persisted (``PlacedItem`` + revision bump, last writer wins);
  to the sender only: ``{"type": "op_rejected", "op_id", "error": {"code", "message", "details"}}``;
  ``{"type": "presence", "clients": [...]}`` (coalesced, at most one broadcast per 200 ms);
  ``{"type": "pong"}``; ``{"type": "error", "error": {...}}`` for malformed messages (connection stays open).

Presence entries: ``{"client_id", "kind": "user"|"voter"|"guest", "name", "role", "can_edit", "status",
"pose", "joined_at"}``; presence updates are throttled to 5 per second per client (excess updates are
dropped). Ops are throttled to 20 per second per client (``ar.too_many_ops``).

When the last editor leaves a room in which ops were applied, the scene is snapshotted as a version with
source ``ar_session``.

Implementation: one in-memory room per scene with an ``asyncio.Lock`` serialising joins and ops; every
client has an outgoing queue drained by its own sender task (per-client ordering, slow clients never
block a broadcast). Database work runs in the thread pool. Rooms live in **one process**: with several API
processes, route a scene's sockets to one process (sticky by scene id) or relay ``op_applied`` and
``presence`` messages through Redis pub/sub.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import uuid
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.websockets import WebSocket

from app.core.deps import authenticate_access_token, build_org_context, resolve_share_context
from app.core.errors import AppError, Forbidden, NotFound, Unauthorized, public_details
from app.core.i18n import match_locale, normalize_locale, parse_accept_language, t
from app.core.logging import get_request_id
from app.core.proxy import resolve_client_ip
from app.core.timeutil import to_iso, utcnow
from app.db.models.event import Scene
from app.db.models.share import ShareLink
from app.db.session import SessionLocal
from app.services.access import get_scene_or_404
from app.services.ar.common import ar_items, share_scene_visible
from app.services.ar.ops import apply_live_op, create_session_version, load_live_scene, prepare_op

log = logging.getLogger(__name__)

CLOSE_NORMAL = 1000
CLOSE_TOO_BIG = 1009
CLOSE_INTERNAL = 1011
CLOSE_TRY_AGAIN = 1013
CLOSE_BAD_REQUEST = 4400
CLOSE_UNAUTHENTICATED = 4401
CLOSE_FORBIDDEN = 4403
CLOSE_NOT_FOUND = 4404
CLOSE_IDLE = 4408
CLOSE_RATE_LIMITED = 4429

PRESENCE_STATUSES = ("viewing", "editing")
POSE_LIMIT = 10_000.0


@dataclass
class LiveConfig:
    """Tunables of the live sync server (tests may change them)."""

    idle_timeout_sec: float = 120.0
    max_message_bytes: int = 64 * 1024
    max_clients_per_scene: int = 50
    presence_max_per_sec: int = 5
    presence_coalesce_sec: float = 0.2
    ops_max_per_sec: int = 20
    send_queue_max: int = 512
    close_flush_timeout_sec: float = 5.0

    def limits(self) -> dict[str, Any]:
        return {
            "max_message_bytes": self.max_message_bytes,
            "idle_timeout_sec": self.idle_timeout_sec,
            "presence_max_per_sec": self.presence_max_per_sec,
            "ops_max_per_sec": self.ops_max_per_sec,
            "max_clients": self.max_clients_per_scene,
        }


CONFIG = LiveConfig()


# ---------------------------------------------------------------------------------------------
# authentication
# ---------------------------------------------------------------------------------------------
@dataclass
class Participant:
    """Who is connected (resolved once at connect time)."""

    kind: str  # user | voter | guest
    name: str
    role: str
    can_edit: bool
    org_id: str
    event_id: str
    scene_id: str
    locale: str
    user_id: str | None = None
    voter_id: str | None = None
    link_id: str | None = None

    @property
    def public(self) -> bool:
        """Share viewers (voters and guests) get the client-facing item list."""
        return self.kind != "user"


def request_locale(query: Mapping[str, str], headers: Mapping[str, str]) -> str | None:
    """``?lang`` > ``Accept-Language`` (``None`` when neither is usable)."""
    return match_locale(query.get("lang")) or parse_accept_language(headers.get("accept-language"))


def _bearer(headers: Mapping[str, str]) -> str | None:
    value = (headers.get("authorization") or "").strip()
    if value.lower().startswith("bearer "):
        return value[7:].strip() or None
    return None


def authenticate_socket(
    scene_id: str,
    query: Mapping[str, str],
    headers: Mapping[str, str],
    ip: str | None = None,
) -> Participant:
    """Resolve the participant of a socket (see module docs); raises ``AppError`` subclasses."""
    explicit_locale = request_locale(query, headers)
    access_token = (query.get("access_token") or "").strip() or _bearer(headers)
    share_token = (query.get("share_token") or "").strip()
    with SessionLocal() as db:
        if access_token:
            return _vendor(db, scene_id, access_token, (query.get("org_id") or "").strip() or None, ip, explicit_locale)
        if share_token:
            return _client(db, scene_id, share_token, query, ip, explicit_locale)
    raise Unauthorized("auth.unauthorized")


def _vendor(db: Session, scene_id: str, token: str, org_id: str | None, ip: str | None,
            explicit_locale: str | None) -> Participant:
    user, session_row = authenticate_access_token(db, token)
    ctx = build_org_context(db, user, org_id, ip=ip, session_id=session_row.id)
    if not ctx.can("event.read"):
        raise Forbidden("auth.forbidden", details={"missing": ["event.read"]})
    scene = get_scene_or_404(db, ctx, scene_id)
    name = (user.full_name or "").strip() or user.email.split("@", 1)[0]
    return Participant(
        kind="user",
        name=name[:120],
        role=str(ctx.role),
        can_edit=ctx.can("ar.edit"),
        org_id=ctx.org.id,
        event_id=scene.event_id,
        scene_id=scene.id,
        locale=explicit_locale or ctx.locale,
        user_id=user.id,
    )


def _client(db: Session, scene_id: str, token: str, query: Mapping[str, str], ip: str | None,
            explicit_locale: str | None) -> Participant:
    voter_token = (query.get("voter_token") or "").strip() or None
    share = resolve_share_context(
        db,
        token,
        voter_token=voter_token,
        share_session=(query.get("share_session") or "").strip() or None,
        ip=ip,
    )
    share.require("view_ar")
    if voter_token and share.voter is None:
        raise Unauthorized("ar.voter_invalid", headers={"WWW-Authenticate": "VoterToken"})
    scene = db.get(Scene, scene_id)
    if not share_scene_visible(share.link, scene):
        raise NotFound("scene.not_found")
    locale = explicit_locale or share.locale
    voter = share.voter
    return Participant(
        kind="voter" if voter is not None else "guest",
        name=(voter.name if voter is not None else t("ar.guest_name", locale))[:120],
        role=voter.role if voter is not None else "guest",
        can_edit=False,
        org_id=share.org.id,
        event_id=share.event.id,
        scene_id=scene_id,
        locale=locale,
        voter_id=voter.id if voter is not None else None,
        link_id=share.link.id,
    )


def load_snapshot(scene_id: str, participant: Participant) -> dict[str, Any]:
    """Revision + AR items for the hello message (re-checks that the scene still exists)."""
    with SessionLocal() as db:
        scene, _event = load_live_scene(db, scene_id, participant.org_id)
        if participant.public:
            link = db.get(ShareLink, participant.link_id) if participant.link_id else None
            if link is None or link.revoked_at is not None or not share_scene_visible(link, scene):
                raise NotFound("scene.not_found")
        return {"revision": int(scene.revision or 0), "items": ar_items(db, scene.id, public=participant.public)}


def close_code_for(error: AppError) -> int:
    """WebSocket close code of an error raised while connecting."""
    status = int(error.status)
    if status == 401:
        return CLOSE_UNAUTHENTICATED
    if status == 403:
        return CLOSE_FORBIDDEN
    if status in (404, 410):
        return CLOSE_NOT_FOUND
    if status == 429:
        return CLOSE_RATE_LIMITED
    if status >= 500:
        return CLOSE_INTERNAL
    return CLOSE_BAD_REQUEST


def error_payload(code: str, locale: str | None, *, params: Mapping[str, Any] | None = None,
                  details: Any = None) -> dict[str, Any]:
    return {"code": code, "message": t(code, locale, **dict(params or {})), "details": jsonable_encoder(details),
            "request_id": get_request_id()}


def _error_of(exc: AppError, locale: str | None) -> dict[str, Any]:
    return {"code": exc.code, "message": exc.message(locale), "details": jsonable_encoder(public_details(exc)),
            "request_id": get_request_id()}


def _dumps(payload: Mapping[str, Any]) -> str:
    return json.dumps(jsonable_encoder(payload), ensure_ascii=False, separators=(",", ":"))


# ---------------------------------------------------------------------------------------------
# clients & rooms
# ---------------------------------------------------------------------------------------------
@dataclass
class _Close:
    code: int
    reason: str


@dataclass
class LiveClient:
    """One connected socket."""

    ws: WebSocket
    participant: Participant
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    status: str = "viewing"
    pose: dict[str, Any] | None = None
    joined_at: str = field(default_factory=lambda: to_iso(utcnow()) or "")
    queue: asyncio.Queue[str | _Close] = field(default_factory=asyncio.Queue)
    sender: asyncio.Task[None] | None = None
    presence_hits: deque[float] = field(default_factory=deque)
    op_hits: deque[float] = field(default_factory=deque)
    closing: bool = False
    alive: bool = True

    def start_sender(self) -> None:
        self.sender = asyncio.get_running_loop().create_task(self._run_sender(), name=f"ar-sender-{self.id}")

    async def _run_sender(self) -> None:
        try:
            while True:
                item = await self.queue.get()
                if isinstance(item, _Close):
                    await self.ws.close(code=item.code, reason=item.reason[:120])
                    return
                await self.ws.send_text(item)
        except asyncio.CancelledError:
            raise
        except Exception:  # the peer went away while we were sending
            log.debug("live client %s: send failed", self.id, exc_info=True)
        finally:
            self.alive = False

    def send(self, payload: Mapping[str, Any]) -> bool:
        """Queue a message (non-blocking). A client that falls too far behind is disconnected."""
        if self.closing or not self.alive:
            return False
        if self.queue.qsize() >= CONFIG.send_queue_max:
            log.warning("live client %s is too slow; disconnecting", self.id)
            self.request_close(CLOSE_TRY_AGAIN, "ar.slow_client")
            return False
        self.queue.put_nowait(_dumps(payload))
        return True

    def request_close(self, code: int, reason: str, error: Mapping[str, Any] | None = None) -> None:
        """Send an optional error message, then close the socket (after already queued messages)."""
        if self.closing:
            return
        if error is not None and self.alive:
            self.queue.put_nowait(_dumps({"type": "error", "error": error}))
        self.queue.put_nowait(_Close(code, reason))
        self.closing = True

    async def wait_flushed(self) -> None:
        if self.sender is None or self.sender.done():
            return
        try:
            await asyncio.wait_for(asyncio.shield(self.sender), timeout=CONFIG.close_flush_timeout_sec)
        except TimeoutError:
            log.debug("live client %s: close not flushed in time", self.id)
        except asyncio.CancelledError:
            raise
        except Exception:  # pragma: no cover - the sender swallows its errors
            pass

    def presence(self) -> dict[str, Any]:
        p = self.participant
        return {
            "client_id": self.id,
            "kind": p.kind,
            "name": p.name,
            "role": p.role,
            "can_edit": p.can_edit,
            "status": self.status,
            "pose": self.pose,
            "joined_at": self.joined_at,
        }


class Room:
    """The live clients of one scene."""

    def __init__(self, scene_id: str, loop: asyncio.AbstractEventLoop) -> None:
        self.scene_id = scene_id
        self.loop = loop
        self.lock = asyncio.Lock()
        self.clients: dict[str, LiveClient] = {}
        self.joining = 0
        self.presence_handle: asyncio.TimerHandle | None = None
        self.last_presence_at = -math.inf
        self.pending_ops = 0
        self.last_editor_id: str | None = None
        self.last_editor_locale: str | None = None

    def presence(self) -> list[dict[str, Any]]:
        return [c.presence() for c in self.clients.values()]

    def broadcast(self, vendor: Mapping[str, Any], public: Mapping[str, Any] | None = None) -> None:
        for client in list(self.clients.values()):
            client.send(public if public is not None and client.participant.public else vendor)

    def schedule_presence(self) -> None:
        """Broadcast presence soon, at most once per ``presence_coalesce_sec``."""
        if self.presence_handle is not None or self.loop.is_closed():
            return
        delay = max(0.0, self.last_presence_at + CONFIG.presence_coalesce_sec - self.loop.time())
        self.presence_handle = self.loop.call_later(delay, self._flush_presence)

    def _flush_presence(self) -> None:
        self.presence_handle = None
        self.last_presence_at = self.loop.time()
        if self.clients:
            self.broadcast({"type": "presence", "clients": self.presence()})

    def has_editor(self) -> bool:
        return any(c.participant.can_edit for c in self.clients.values())

    def cancel_timers(self) -> None:
        if self.presence_handle is not None:
            self.presence_handle.cancel()
            self.presence_handle = None


class RoomRegistry:
    """Rooms by scene id (per process, per event loop)."""

    def __init__(self) -> None:
        self._rooms: dict[str, Room] = {}
        self._tasks: set[asyncio.Task[Any]] = set()

    def get(self, scene_id: str) -> Room:
        loop = asyncio.get_running_loop()
        room = self._rooms.get(scene_id)
        if room is None or room.loop is not loop:
            room = Room(scene_id, loop)
            self._rooms[scene_id] = room
        return room

    def release(self, room: Room) -> None:
        """Forget an empty room (no clients, nobody joining)."""
        if room.clients or room.joining:
            return
        room.cancel_timers()
        if self._rooms.get(room.scene_id) is room:
            del self._rooms[room.scene_id]

    def spawn(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("live sync background task failed", exc_info=task.exception())

    def stats(self) -> dict[str, int]:
        """``{scene_id: connected clients}`` (diagnostics / tests)."""
        return {scene_id: len(room.clients) for scene_id, room in self._rooms.items()}

    def pending_tasks(self) -> int:
        return len(self._tasks)

    def reset(self) -> None:
        for room in self._rooms.values():
            room.cancel_timers()
        self._rooms.clear()


ROOMS = RoomRegistry()


def _allow(hits: deque[float], now: float, per_second: int) -> bool:
    while hits and hits[0] <= now - 1.0:
        hits.popleft()
    if len(hits) >= per_second:
        return False
    hits.append(now)
    return True


def _finite_vector(value: Any, length: int) -> list[float] | None:
    if not isinstance(value, list) or len(value) != length:
        return None
    out: list[float] = []
    for v in value:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        number = float(v)
        if not math.isfinite(number) or abs(number) > POSE_LIMIT:
            return None
        out.append(number)
    return out


def parse_pose(value: Any) -> dict[str, Any] | None:
    """``{"position": [x,y,z], "rotation": [x,y,z,w]?}`` or ``None`` when invalid."""
    if not isinstance(value, dict):
        return None
    position = _finite_vector(value.get("position"), 3)
    if position is None:
        return None
    pose: dict[str, Any] = {"position": position}
    if value.get("rotation") is not None:
        rotation = _finite_vector(value.get("rotation"), 4)
        if rotation is None:
            return None
        pose["rotation"] = rotation
    return pose


# ---------------------------------------------------------------------------------------------
# connection handling
# ---------------------------------------------------------------------------------------------
async def _reject(websocket: WebSocket, error: Mapping[str, Any], code: int) -> None:
    try:
        await websocket.send_text(_dumps({"type": "error", "error": error}))
        await websocket.close(code=code, reason=str(error.get("code", ""))[:120])
    except Exception:  # peer already gone
        log.debug("could not reject live socket", exc_info=True)


async def serve_socket(websocket: WebSocket, scene_id: str) -> None:
    """Run one live sync connection until it closes (see module docs)."""
    await websocket.accept()
    query = dict(websocket.query_params)
    headers = {k.lower(): v for k, v in websocket.headers.items()}
    fallback_locale = request_locale(query, headers) or normalize_locale(None)
    ip = resolve_client_ip(websocket)
    try:
        participant = await run_in_threadpool(authenticate_socket, scene_id, query, headers, ip)
    except AppError as exc:
        await _reject(websocket, _error_of(exc, fallback_locale), close_code_for(exc))
        return
    except Exception:
        log.exception("live sync authentication failed")
        await _reject(websocket, error_payload("internal_error", fallback_locale), CLOSE_INTERNAL)
        return

    room = ROOMS.get(scene_id)
    client = LiveClient(ws=websocket, participant=participant)
    joined = False
    rejection: tuple[dict[str, Any], int] | None = None
    room.joining += 1
    try:
        async with room.lock:
            if len(room.clients) >= CONFIG.max_clients_per_scene:
                rejection = (
                    error_payload("ar.room_full", participant.locale, params={"max": CONFIG.max_clients_per_scene}),
                    CLOSE_TRY_AGAIN,
                )
            else:
                try:
                    snapshot = await run_in_threadpool(load_snapshot, scene_id, participant)
                except AppError as exc:
                    rejection = (_error_of(exc, participant.locale), close_code_for(exc))
                except Exception:
                    log.exception("live sync snapshot of scene %s failed", scene_id)
                    rejection = (error_payload("internal_error", participant.locale), CLOSE_INTERNAL)
            if rejection is not None:
                return
            room.clients[client.id] = client
            joined = True
            client.start_sender()
            client.send(
                {
                    "type": "hello",
                    "scene_id": scene_id,
                    "revision": snapshot["revision"],
                    "you": {
                        "client_id": client.id,
                        "name": participant.name,
                        "role": participant.role,
                        "can_edit": participant.can_edit,
                        "kind": participant.kind,
                    },
                    "presence": room.presence(),
                    "items": snapshot["items"],
                    "server_time": to_iso(utcnow()),
                    "limits": CONFIG.limits(),
                }
            )
    finally:
        room.joining -= 1
        if not joined:
            ROOMS.release(room)
            if rejection is not None:
                await _reject(websocket, rejection[0], rejection[1])
    room.schedule_presence()
    try:
        await _receive_loop(room, client)
    finally:
        _leave(room, client)


async def _receive_loop(room: Room, client: LiveClient) -> None:
    websocket = client.ws
    locale = client.participant.locale
    while not client.closing:
        try:
            message = await asyncio.wait_for(websocket.receive(), timeout=CONFIG.idle_timeout_sec)
        except TimeoutError:
            client.request_close(CLOSE_IDLE, "ar.idle_timeout", error_payload("ar.idle_timeout", locale))
            break
        except Exception:  # transport error
            log.debug("live client %s: receive failed", client.id, exc_info=True)
            client.alive = False
            return
        kind = message.get("type")
        if kind == "websocket.disconnect":
            client.alive = False
            return
        if kind != "websocket.receive":
            continue
        text, data = message.get("text"), message.get("bytes")
        size = len(text.encode("utf-8")) if text is not None else len(data or b"")
        if size > CONFIG.max_message_bytes:
            client.request_close(
                CLOSE_TOO_BIG,
                "ar.message_too_large",
                error_payload("ar.message_too_large", locale, params={"max_kb": CONFIG.max_message_bytes // 1024}),
            )
            break
        if text is None:
            try:
                text = (data or b"").decode("utf-8")
            except UnicodeDecodeError:
                client.send({"type": "error", "error": error_payload("ar.invalid_message", locale)})
                continue
        try:
            payload = json.loads(text)
        except ValueError:
            client.send({"type": "error", "error": error_payload("ar.invalid_json", locale)})
            continue
        if not isinstance(payload, dict):
            client.send({"type": "error", "error": error_payload("ar.invalid_message", locale)})
            continue
        try:
            await _dispatch(room, client, payload)
        except asyncio.CancelledError:
            raise
        except Exception:  # never let one bad message take the connection down
            log.exception("live client %s: message handling failed", client.id)
            client.send({"type": "error", "error": error_payload("internal_error", locale)})
    await client.wait_flushed()


async def _dispatch(room: Room, client: LiveClient, payload: dict[str, Any]) -> None:
    kind = payload.get("type")
    if kind == "ping":
        client.send({"type": "pong", "server_time": to_iso(utcnow())})
    elif kind == "presence":
        _on_presence(room, client, payload)
    elif kind == "op":
        await _on_op(room, client, payload)
    else:
        client.send(
            {
                "type": "error",
                "error": error_payload("ar.invalid_message", client.participant.locale,
                                       details={"type": str(kind)[:32] if kind is not None else None}),
            }
        )


def _on_presence(room: Room, client: LiveClient, payload: dict[str, Any]) -> None:
    locale = client.participant.locale
    status = payload.get("status")
    if status is not None and status not in PRESENCE_STATUSES:
        client.send({"type": "error", "error": error_payload("ar.invalid_presence", locale)})
        return
    pose = None
    if payload.get("pose") is not None:
        pose = parse_pose(payload.get("pose"))
        if pose is None:
            client.send({"type": "error", "error": error_payload("ar.invalid_presence", locale)})
            return
    if not _allow(client.presence_hits, room.loop.time(), CONFIG.presence_max_per_sec):
        return  # throttled: excess presence updates are dropped
    if status is not None:
        client.status = "editing" if status == "editing" and client.participant.can_edit else "viewing"
    if pose is not None:
        client.pose = pose
    room.schedule_presence()


def _reject_op(client: LiveClient, op_id: Any, error: Mapping[str, Any]) -> None:
    client.send({"type": "op_rejected", "op_id": op_id, "error": error})


async def _on_op(room: Room, client: LiveClient, payload: dict[str, Any]) -> None:
    participant = client.participant
    locale = participant.locale
    op_id = payload.get("op_id")
    if not isinstance(op_id, str) or not op_id.strip() or len(op_id) > 64:
        # echo scalar ids back so the client can correlate the rejection
        echo = op_id if isinstance(op_id, (str, int, float)) and not isinstance(op_id, bool) else None
        _reject_op(client, echo,
                   error_payload("ar.invalid_op", locale, params={"reason": "op_id"}, details={"reason": "op_id"}))
        return
    if not participant.can_edit:
        _reject_op(client, op_id, error_payload("ar.read_only", locale))
        return
    if not _allow(client.op_hits, room.loop.time(), CONFIG.ops_max_per_sec):
        _reject_op(client, op_id, error_payload("ar.too_many_ops", locale, params={"max": CONFIG.ops_max_per_sec}))
        return
    try:
        op = prepare_op(payload)
    except AppError as exc:
        _reject_op(client, op_id, _error_of(exc, locale))
        return
    async with room.lock:
        try:
            result = await run_in_threadpool(
                apply_live_op, room.scene_id, op, org_id=participant.org_id, user_id=participant.user_id
            )
        except AppError as exc:
            _reject_op(client, op_id, _error_of(exc, locale))
            return
        except Exception:
            log.exception("live op %s on scene %s failed", op.get("op"), room.scene_id)
            _reject_op(client, op_id, error_payload("ar.op_failed", locale))
            return
        room.pending_ops += 1
        room.last_editor_id = participant.user_id
        room.last_editor_locale = locale
        base = {
            "type": "op_applied",
            "op_id": op_id,
            "by": client.id,
            "by_name": participant.name,
            "revision": result.revision,
            "op": result.op,
            "item_id": result.item_id,
        }
        vendor = {**base, "item": result.item_vendor} if result.item_vendor is not None else dict(base)
        public = {**base, "item": result.item_public} if result.item_public is not None else dict(base)
        room.broadcast(vendor, public)
    _maybe_snapshot(room)


def _maybe_snapshot(room: Room) -> None:
    """Create an ``ar_session`` version once no editor is left in a room that applied ops."""
    if room.pending_ops <= 0 or room.has_editor():
        return
    count, user_id, locale = room.pending_ops, room.last_editor_id, room.last_editor_locale
    room.pending_ops = 0
    ROOMS.spawn(run_in_threadpool(create_session_version, room.scene_id, user_id=user_id, count=count, locale=locale))


def _leave(room: Room, client: LiveClient) -> None:
    """Remove a client (synchronous, so it also runs when the connection task is being cancelled)."""
    client.closing = True
    if client.sender is not None and not client.sender.done():
        client.sender.cancel()
    if room.clients.pop(client.id, None) is not None and room.clients:
        room.schedule_presence()
    _maybe_snapshot(room)
    ROOMS.release(room)


__all__ = [
    "CLOSE_FORBIDDEN",
    "CLOSE_IDLE",
    "CLOSE_INTERNAL",
    "CLOSE_NOT_FOUND",
    "CLOSE_RATE_LIMITED",
    "CLOSE_TOO_BIG",
    "CLOSE_TRY_AGAIN",
    "CLOSE_UNAUTHENTICATED",
    "CONFIG",
    "ROOMS",
    "LiveClient",
    "LiveConfig",
    "Participant",
    "Room",
    "RoomRegistry",
    "authenticate_socket",
    "close_code_for",
    "load_snapshot",
    "parse_pose",
    "serve_socket",
]
