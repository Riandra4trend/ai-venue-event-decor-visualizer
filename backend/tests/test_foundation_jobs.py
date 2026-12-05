"""Job queue, registry, worker and the jobs API."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from datetime import timedelta

import pytest
from conftest import API
from sqlalchemy import select, update

from app.core.config import reset_settings
from app.core.timeutil import utcnow
from app.db.models import Job
from app.db.session import session_scope
from app.jobs import JobContext, JobFailure, RetryableJobError, enqueue
from app.jobs.queue import (
    backoff_seconds,
    claim_next,
    complete,
    execute_job,
    heartbeat,
    recover_stale,
    release,
)
from app.jobs.registry import get_handler, register_handler, unregister_handler
from app.jobs.worker import Worker


@pytest.fixture
def handlers() -> Iterator[Callable[[str, Callable[[JobContext], object]], str]]:
    """Register throw-away handlers under unique job types; removed after the test."""
    registered: list[str] = []

    def add(name: str, fn: Callable[[JobContext], object]) -> str:
        job_type = f"test.{name}.{len(registered)}.{time.monotonic_ns()}"[:64]
        register_handler(job_type, fn)
        registered.append(job_type)
        return job_type

    yield add
    for job_type in registered:
        unregister_handler(job_type)


@pytest.fixture
def lazy_jobs(monkeypatch) -> None:
    """Disable eager execution (jobs stay queued for a worker)."""
    monkeypatch.setenv("JOBS_EAGER", "false")
    reset_settings()


def _fresh(db, job: Job) -> Job:
    db.expire_all()
    return db.get(Job, job.id)


# ---------------------------------------------------------------------------------------------
# eager execution
# ---------------------------------------------------------------------------------------------
def test_eager_success_stores_result_and_progress(db, handlers):
    seen: dict[str, object] = {}

    def handle(ctx: JobContext) -> dict:
        seen.update(type=ctx.type, payload=ctx.payload, attempt=ctx.attempt, org=ctx.org_id)
        ctx.progress(0.5, "half way")
        with ctx.session() as session:
            row = session.get(Job, ctx.job_id)
            seen["status_inside"] = row.status
            seen["message_inside"] = row.progress_message
        assert not ctx.is_cancelled()
        return {"answer": 42}

    job_type = handlers("ok", handle)
    job = enqueue(db, job_type, {"photo_id": "p1"}, org_id="org-1", created_by="user-1", entity=("photo", "p1"))
    assert job.status == "succeeded"
    assert job.result == {"answer": 42}
    assert job.progress == 1.0 and job.attempts == 1 and job.error is None
    assert job.entity_type == "photo" and job.entity_id == "p1" and job.created_by == "user-1"
    assert job.started_at is not None and job.finished_at is not None and job.locked_by is None
    assert seen == {
        "type": job_type,
        "payload": {"photo_id": "p1"},
        "attempt": 1,
        "org": "org-1",
        "status_inside": "running",
        "message_inside": "half way",
    }


def test_eager_retry_then_success(db, handlers):
    calls: list[int] = []

    def flaky(ctx: JobContext) -> dict:
        calls.append(ctx.attempt)
        if ctx.attempt < 2:
            raise RetryableJobError("gpu busy")
        return {"ok": True}

    job = enqueue(db, handlers("flaky", flaky), {}, org_id=None)
    assert job.status == "succeeded"
    assert calls == [1, 2] and job.attempts == 2 and job.error is None


def test_eager_retries_exhausted(db, handlers):
    job = enqueue(db, handlers("busy", lambda ctx: (_ for _ in ()).throw(RetryableJobError("busy"))), {}, org_id=None,
                  max_attempts=3)
    assert job.status == "failed"
    assert job.attempts == 3
    assert job.error["code"] == "job.retry" and job.error["message"] == "busy"


def test_permanent_failure(db, handlers):
    def boom(ctx: JobContext) -> dict:
        raise JobFailure("preview.no_zones", "No editable zones", details={"photo_id": "p"})

    job = enqueue(db, handlers("perm", boom), {}, org_id=None)
    assert job.status == "failed" and job.attempts == 1
    assert job.error == {"code": "preview.no_zones", "message": "No editable zones", "details": {"photo_id": "p"},
                         "attempt": 1}


def test_unexpected_exception_is_retried_and_never_leaks_details(db, handlers):
    def crash(ctx: JobContext) -> dict:
        raise RuntimeError("secret path C:/internal/db.sqlite")

    job = enqueue(db, handlers("crash", crash), {}, org_id=None, max_attempts=2)
    assert job.status == "failed" and job.attempts == 2
    assert job.error["code"] == "job.failed"
    assert "secret" not in str(job.error)
    assert job.error["details"] is None and "RuntimeError" not in str(job.error)


def test_server_errors_store_only_public_details(db, handlers):
    from app.core.errors import NotFound, ProviderUnavailable

    def gpu_down(ctx: JobContext) -> dict:
        internal = {"path": "/v1/edit", "reason": "GPU_SERVER_URL is not set", "error": {"detail": "provider body"}}
        raise ProviderUnavailable("ai.gpu_unavailable", details=internal)

    job = enqueue(db, handlers("gpu_down", gpu_down), {}, org_id=None, max_attempts=1)
    assert job.status == "failed" and job.error["code"] == "ai.gpu_unavailable"
    assert job.error["details"] is None
    assert "GPU_SERVER_URL" not in str(job.error) and "provider body" not in str(job.error)

    def missing(ctx: JobContext) -> dict:
        raise NotFound("photo.not_found", details={"photo_id": "p1"})

    job = enqueue(db, handlers("missing", missing), {}, org_id=None)
    assert job.status == "failed" and job.error["details"] == {"photo_id": "p1"}


def test_unknown_type_fails_with_no_handler(db):
    job = enqueue(db, "no.such.type", {"x": 1}, org_id="o")
    assert job.status == "failed"
    assert job.error["code"] == "job.no_handler"
    assert job.attempts == 1


def test_non_dict_result_and_payload_sanitising(db, handlers):
    from datetime import datetime

    job = enqueue(db, handlers("list", lambda ctx: [1, 2, 3]), {"when": datetime(2026, 1, 2), "tags": {"b", "a"}},
                  org_id=None)
    assert job.result == {"value": [1, 2, 3]}
    assert job.payload == {"when": "2026-01-02T00:00:00", "tags": ["a", "b"]}


def test_enqueue_commits_caller_changes_atomically(db, handlers):
    from app.db.models import Organization

    org = Organization(name="Atomic", slug="atomic-org")
    db.add(org)
    enqueue(db, handlers("noop", lambda ctx: None), {}, org_id=None)
    with session_scope() as other:
        assert other.scalar(select(Organization).where(Organization.slug == "atomic-org")) is not None


def test_enqueue_validates_type(db):
    with pytest.raises(ValueError):
        enqueue(db, "", {}, org_id=None)
    with pytest.raises(ValueError):
        enqueue(db, "x" * 65, {}, org_id=None)


def test_backoff_formula():
    assert [backoff_seconds(a) for a in range(0, 8)] == [5, 10, 20, 40, 80, 160, 300, 300]
    assert backoff_seconds(50) == 300 and backoff_seconds(-1) == 5


def test_duplicate_handler_registration_is_rejected():
    def first(ctx):
        return None

    def second(ctx):
        return None

    register_handler("test.duplicate", first)
    try:
        register_handler("test.duplicate", first)  # same function: no-op
        with pytest.raises(ValueError):
            register_handler("test.duplicate", second)
        assert get_handler("test.duplicate") is first
    finally:
        unregister_handler("test.duplicate")


# ---------------------------------------------------------------------------------------------
# queued (non-eager) behaviour
# ---------------------------------------------------------------------------------------------
def test_dedupe_returns_active_job(db, handlers, lazy_jobs):
    job_type = handlers("dedupe", lambda ctx: {"done": True})
    first = enqueue(db, job_type, {"n": 1}, org_id="o", dedupe_key="photo.analyze:p1")
    second = enqueue(db, job_type, {"n": 2}, org_id="o", dedupe_key="photo.analyze:p1")
    assert first.id == second.id and first.status == "queued"
    other = enqueue(db, job_type, {}, org_id="o", dedupe_key="photo.analyze:p2")
    assert other.id != first.id
    # once the job finished, the key can be used again
    Worker(concurrency=1).run_until_idle()
    third = enqueue(db, job_type, {}, org_id="o", dedupe_key="photo.analyze:p1")
    assert third.id != first.id and third.status == "queued"


def test_dedupe_unique_index_blocks_racing_inserts(db, lazy_jobs):
    from sqlalchemy.exc import IntegrityError

    db.add(Job(type="x", status="queued", payload={}, max_attempts=1, dedupe_key="k1"))
    db.commit()
    db.add(Job(type="x", status="queued", payload={}, max_attempts=1, dedupe_key="k1"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    # finished jobs do not count
    db.execute(update(Job).where(Job.dedupe_key == "k1").values(status="succeeded"))
    db.add(Job(type="x", status="queued", payload={}, max_attempts=1, dedupe_key="k1"))
    db.commit()


def test_priority_and_run_after_ordering(db, handlers, lazy_jobs):
    job_type = handlers("order", lambda ctx: None)
    late = enqueue(db, job_type, {"n": "late"}, org_id=None, priority=100)
    urgent = enqueue(db, job_type, {"n": "urgent"}, org_id=None, priority=10)
    future = enqueue(db, job_type, {"n": "future"}, org_id=None, priority=1, run_after=utcnow() + timedelta(hours=1))
    assert claim_next("w") == urgent.id
    assert claim_next("w") == late.id
    assert claim_next("w") is None  # future job is not ready yet
    assert _fresh(db, future).status == "queued"


def test_cancel_queued_job(db, handlers, lazy_jobs):
    from app.jobs import cancel_job

    job = enqueue(db, handlers("cancel", lambda ctx: {"ran": True}), {}, org_id="o")
    assert cancel_job(db, job) is True
    assert job.status == "cancelled" and job.finished_at is not None
    assert cancel_job(db, job) is True  # idempotent
    assert Worker(concurrency=1).run_until_idle() == 0


def test_running_job_observes_cancellation(db, handlers, lazy_jobs):
    started = threading.Event()
    stop_seen = threading.Event()

    def long_running(ctx: JobContext) -> dict:
        started.set()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if ctx.is_cancelled():
                stop_seen.set()
                return {"cancelled": True}
            time.sleep(0.05)
        return {"cancelled": False}

    job = enqueue(db, handlers("long", long_running), {}, org_id="o")
    worker = Worker(concurrency=1, poll_interval=0.05)
    worker.start()
    try:
        assert started.wait(5)
        from app.jobs import cancel_job

        assert cancel_job(db, _fresh(db, job))
        assert stop_seen.wait(5)
    finally:
        worker.stop(timeout=5)
    final = _fresh(db, job)
    assert final.status == "cancelled" and final.result is None  # completion does not overwrite


def test_complete_and_fail_require_ownership(db, handlers, lazy_jobs):
    job = enqueue(db, handlers("own", lambda ctx: None), {}, org_id=None)
    assert claim_next("worker-a") == job.id
    assert complete(job.id, "worker-b", {"x": 1}) is False  # not the owner
    assert _fresh(db, job).status == "running"
    assert complete(job.id, "worker-a", {"x": 1}) is True
    assert _fresh(db, job).status == "succeeded"


def test_stale_jobs_are_requeued_or_failed(db, handlers, lazy_jobs):
    job_type = handlers("stale", lambda ctx: None)
    retryable = enqueue(db, job_type, {}, org_id=None, max_attempts=3)
    exhausted = enqueue(db, job_type, {}, org_id=None, max_attempts=1)
    fresh = enqueue(db, job_type, {}, org_id=None, max_attempts=3)
    for _ in range(3):
        claim_next("crashed-worker")
    old = utcnow() - timedelta(seconds=600)
    db.execute(update(Job).where(Job.id.in_([retryable.id, exhausted.id])).values(heartbeat_at=old, locked_at=old))
    db.commit()
    assert recover_stale(stale_sec=120) == 2
    assert recover_stale(stale_sec=120) == 0  # idempotent
    r, e, f = _fresh(db, retryable), _fresh(db, exhausted), _fresh(db, fresh)
    assert r.status == "queued" and r.locked_by is None and r.error["code"] == "job.stale"
    assert e.status == "failed" and e.error["code"] == "job.stale" and e.finished_at is not None
    assert f.status == "running"
    # heartbeats keep jobs alive
    assert heartbeat("crashed-worker", {f.id}) == 1
    assert heartbeat("someone-else", {f.id}) == 0


def test_release_returns_jobs_without_counting_attempt(db, handlers, lazy_jobs):
    job = enqueue(db, handlers("release", lambda ctx: None), {}, org_id=None)
    claim_next("w1")
    assert _fresh(db, job).attempts == 1
    assert release({job.id}, "w1") == 1
    again = _fresh(db, job)
    assert again.status == "queued" and again.attempts == 0 and again.locked_by is None


def test_concurrent_claims_never_double_claim(db, lazy_jobs):
    for i in range(40):
        db.add(Job(type="test.concurrent", status="queued", payload={"i": i}, max_attempts=1))
    db.commit()
    claimed: list[str] = []
    lock = threading.Lock()
    barrier = threading.Barrier(8)
    errors: list[BaseException] = []

    def grab(n: int) -> None:
        try:
            barrier.wait()
            while True:
                job_id = claim_next(f"worker-{n}")
                if job_id is None:
                    return
                with lock:
                    claimed.append(job_id)
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=grab, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert not errors
    assert len(claimed) == 40 and len(set(claimed)) == 40
    db.expire_all()
    rows = db.scalars(select(Job).where(Job.type == "test.concurrent")).all()
    assert all(r.status == "running" and r.attempts == 1 for r in rows)


def test_worker_threads_process_jobs_end_to_end(db, handlers, lazy_jobs):
    processed: list[int] = []
    lock = threading.Lock()

    def work(ctx: JobContext) -> dict:
        time.sleep(0.01)
        with lock:
            processed.append(ctx.payload["n"])
        return {"n": ctx.payload["n"] * 2}

    job_type = handlers("e2e", work)
    worker = Worker(concurrency=3, poll_interval=0.05, heartbeat_interval=0.05, recover_interval=0.2)
    worker.start()
    try:
        jobs = [enqueue(db, job_type, {"n": n}, org_id="o") for n in range(12)]
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            db.expire_all()
            statuses = {db.get(Job, j.id).status for j in jobs}
            if statuses == {"succeeded"}:
                break
            time.sleep(0.05)
    finally:
        assert worker.stop(timeout=10)
    assert sorted(processed) == list(range(12))
    db.expire_all()
    assert [db.get(Job, j.id).result for j in jobs] == [{"n": n * 2} for n in range(12)]
    assert worker.processed == 12 and not worker.running_jobs


def test_worker_stop_releases_unfinished_job(db, handlers, lazy_jobs):
    started = threading.Event()
    release_handler = threading.Event()

    def slow(ctx: JobContext) -> dict:
        started.set()
        release_handler.wait(5)
        return {"late": True}

    job = enqueue(db, handlers("slow", slow), {}, org_id=None)
    worker = Worker(concurrency=1, poll_interval=0.05)
    worker.start()
    assert started.wait(5)
    clean = worker.stop(timeout=0.2)
    assert clean is False
    released = _fresh(db, job)
    assert released.status == "queued" and released.attempts == 0
    release_handler.set()
    time.sleep(0.2)
    assert _fresh(db, job).status == "queued"  # the late completion was discarded


def test_execute_job_ignores_jobs_not_owned(db, handlers, lazy_jobs):
    job = enqueue(db, handlers("noown", lambda ctx: {"x": 1}), {}, org_id=None)
    assert execute_job(job.id, "nobody") == "queued"
    assert execute_job("0" * 32, "nobody") is None


# ---------------------------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------------------------
def test_job_api_get_and_cancel(client, db, owner, other_org, make_member, handlers, lazy_jobs):
    job = enqueue(db, handlers("api", lambda ctx: None), {}, org_id=owner.org_id, created_by=owner.user_id,
                  entity=("venue", "v1"))
    response = client.get(f"{API}/jobs/{job.id}", headers=owner.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"id", "type", "status", "progress", "progress_message", "result", "error", "attempts",
                         "created_at", "started_at", "finished_at", "entity_type", "entity_id"}
    assert body["status"] == "queued" and body["entity_type"] == "venue"

    assert client.get(f"{API}/jobs/{job.id}", headers=other_org.headers).status_code == 404
    assert client.post(f"{API}/jobs/{job.id}/cancel", headers=other_org.headers).status_code == 404
    assert client.get(f"{API}/jobs/{'0' * 32}", headers=owner.headers).json()["error"]["code"] == "job.not_found"

    crew = make_member("crew")
    assert client.get(f"{API}/jobs/{job.id}", headers=crew.headers).status_code == 200
    denied = client.post(f"{API}/jobs/{job.id}/cancel", headers=crew.headers)
    assert denied.status_code == 403

    cancelled = client.post(f"{API}/jobs/{job.id}/cancel", headers=owner.headers)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    again = client.post(f"{API}/jobs/{job.id}/cancel", headers=owner.headers)
    assert again.status_code == 200 and again.json()["status"] == "cancelled"


def test_job_api_cannot_cancel_finished_and_localizes_errors(client, db, owner, handlers):
    done = enqueue(db, handlers("fin", lambda ctx: {"ok": 1}), {}, org_id=owner.org_id, created_by=owner.user_id)
    conflict = client.post(f"{API}/jobs/{done.id}/cancel", headers=owner.headers)
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "job.not_cancellable"

    failed = enqueue(db, "missing.handler", {}, org_id=owner.org_id, created_by=owner.user_id)
    en = client.get(f"{API}/jobs/{failed.id}", headers={**owner.headers, "Accept-Language": "en"}).json()
    idn = client.get(f"{API}/jobs/{failed.id}", headers={**owner.headers, "Accept-Language": "id-ID"}).json()
    assert en["error"]["code"] == idn["error"]["code"] == "job.no_handler"
    assert en["error"]["message"] == "No processor is available for this task."
    assert idn["error"]["message"] == "Tidak ada pemroses untuk tugas ini."


def test_system_jobs_are_not_visible(client, db, owner, handlers, lazy_jobs):
    job = enqueue(db, handlers("system", lambda ctx: None), {}, org_id=None)
    assert client.get(f"{API}/jobs/{job.id}", headers=owner.headers).status_code == 404
