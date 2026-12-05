"""Job worker: N processing threads + heartbeat + periodic stale recovery (ARCHITECTURE §2.8).

* In development the API lifespan starts a :class:`Worker` inside the API process
  (``WORKER_IN_PROCESS=true``).
* Standalone: ``python -m app.jobs.worker [--concurrency N] [--types a,b] [--once]`` – stops gracefully on
  SIGINT/SIGTERM (and SIGBREAK on Windows): running jobs may finish within the grace period, jobs still
  running afterwards are returned to the queue.

Queued jobs live in the database, so they survive restarts; jobs that were running in a crashed process
are re-queued by :func:`app.jobs.queue.recover_stale` once their heartbeat is older than ``JOB_STALE_SEC``.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
import time

from app.core.config import get_settings
from app.core.log_throttle import LogThrottle, log_throttled
from app.jobs.queue import (
    claim_next,
    current_generation,
    default_worker_id,
    execute_job,
    heartbeat,
    notify_workers,
    recover_stale,
    release,
    wait_for_work,
)
from app.jobs.registry import autodiscover

log = logging.getLogger("app.jobs.worker")
#: The loops below retry every few seconds while the database is down: one error line per minute each.
_LOOP_ERRORS = LogThrottle(60.0)


class Worker:
    """Thread-based job worker.

    :param concurrency: processing threads (default ``WORKER_CONCURRENCY``)
    :param poll_interval: seconds between polls when idle (in-process enqueues wake threads at once)
    :param types: restrict to these job types (default: all)
    :param heartbeat_interval: seconds between heartbeats of running jobs (10 s)
    :param recover_interval: seconds between ``recover_stale`` runs (60 s; also once at start)
    """

    def __init__(
        self,
        *,
        concurrency: int | None = None,
        poll_interval: float = 1.0,
        worker_id: str | None = None,
        types: list[str] | None = None,
        heartbeat_interval: float = 10.0,
        recover_interval: float = 60.0,
    ) -> None:
        self.concurrency = max(1, int(concurrency or get_settings().WORKER_CONCURRENCY))
        self.poll_interval = max(0.05, float(poll_interval))
        self.worker_id = worker_id or default_worker_id()
        self.types = list(types) if types else None
        self.heartbeat_interval = max(0.05, float(heartbeat_interval))
        self.recover_interval = max(0.05, float(recover_interval))
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._running: set[str] = set()
        self._running_lock = threading.Lock()
        self._started = False
        self.processed = 0

    # -- lifecycle -----------------------------------------------------------------------------
    @property
    def is_running(self) -> bool:
        return self._started and not self._stop.is_set()

    @property
    def running_jobs(self) -> set[str]:
        with self._running_lock:
            return set(self._running)

    def start(self) -> None:
        """Start processing threads (idempotent)."""
        if self._started:
            return
        self._started = True
        self._stop.clear()
        autodiscover()
        try:
            recovered = recover_stale()
            if recovered:
                log.info("recovered %s stale job(s) at start", recovered)
        except Exception:
            log.exception("stale job recovery failed at start")
        for index in range(self.concurrency):
            thread = threading.Thread(
                target=self._process_loop, name=f"job-worker-{index}", daemon=True
            )
            thread.start()
            self._threads.append(thread)
        for target, name in ((self._heartbeat_loop, "job-heartbeat"), (self._maintenance_loop, "job-maintenance")):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)
        log.info("job worker %s started with %s thread(s)", self.worker_id, self.concurrency)

    def stop(self, timeout: float = 30.0) -> bool:
        """Stop gracefully. Returns ``True`` when every thread finished within *timeout*; jobs still
        running after the grace period are released back to the queue."""
        if not self._started:
            return True
        self._stop.set()
        notify_workers()
        deadline = time.monotonic() + max(0.0, timeout)
        for thread in self._threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        alive = [t for t in self._threads if t.is_alive()]
        leftovers = self.running_jobs
        if leftovers:
            try:
                released = release(leftovers, self.worker_id)
                log.warning("released %s unfinished job(s) on shutdown", released)
            except Exception:
                log.exception("failed to release unfinished jobs")
        self._threads = alive
        self._started = False
        log.info("job worker %s stopped", self.worker_id)
        return not alive

    # -- loops ---------------------------------------------------------------------------------
    def process_one(self) -> bool:
        """Claim and run one ready job in the calling thread. Returns ``False`` when none was ready."""
        job_id = claim_next(self.worker_id, types=self.types)
        if job_id is None:
            return False
        self._run(job_id)
        return True

    def run_until_idle(self, max_jobs: int = 10_000) -> int:
        """Process ready jobs in the calling thread until the queue is empty (tests / ``--once``)."""
        count = 0
        while count < max_jobs and self.process_one():
            count += 1
        return count

    def _run(self, job_id: str) -> None:
        with self._running_lock:
            self._running.add(job_id)
        try:
            execute_job(job_id, self.worker_id)
            self.processed += 1
        finally:
            with self._running_lock:
                self._running.discard(job_id)

    def _process_loop(self) -> None:
        backoff = self.poll_interval
        while not self._stop.is_set():
            generation = current_generation()
            try:
                job_id = claim_next(self.worker_id, types=self.types)
                backoff = self.poll_interval
            except Exception:
                log_throttled(log, _LOOP_ERRORS, "claim", logging.ERROR, "claiming a job failed", exc_info=True)
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 30.0)
                continue
            if job_id is None:
                wait_for_work(generation, self.poll_interval)
                continue
            try:
                self._run(job_id)
            except Exception:  # execute_job handles handler errors; this is a safety net
                log.exception("unexpected error while running job %s", job_id)

    def _heartbeat_loop(self) -> None:
        while not self._stop.wait(self.heartbeat_interval):
            ids = self.running_jobs
            if not ids:
                continue
            try:
                heartbeat(self.worker_id, ids)
            except Exception:
                log_throttled(log, _LOOP_ERRORS, "heartbeat", logging.ERROR, "heartbeat failed", exc_info=True)

    def _maintenance_loop(self) -> None:
        while not self._stop.wait(self.recover_interval):
            try:
                recovered = recover_stale()
                if recovered:
                    log.info("recovered %s stale job(s)", recovered)
            except Exception:
                log_throttled(log, _LOOP_ERRORS, "recover", logging.ERROR, "stale job recovery failed", exc_info=True)


def main(argv: list[str] | None = None) -> int:
    """Entry point of ``python -m app.jobs.worker``."""
    parser = argparse.ArgumentParser(description="Decor Visualizer background job worker")
    parser.add_argument("--concurrency", type=int, default=None, help="processing threads (default WORKER_CONCURRENCY)")
    parser.add_argument("--types", default="", help="comma-separated job types to process (default: all)")
    parser.add_argument("--once", action="store_true", help="process ready jobs and exit")
    parser.add_argument("--grace", type=float, default=30.0, help="shutdown grace period in seconds")
    args = parser.parse_args(argv)

    from app.core.i18n import load_message_modules
    from app.core.logging import SERVICE_WORKER, setup_logging
    from app.core.version import app_version
    from app.db.session import init_db

    settings = get_settings()
    setup_logging(settings.LOG_LEVEL, settings.LOG_FORMAT, service=SERVICE_WORKER, env=settings.ENV)
    log.info("%s %s starting (env %s)", SERVICE_WORKER, app_version(), settings.ENV, extra={"event": "worker.startup"})
    load_message_modules()
    if not settings.is_production:
        init_db()
    types = [t.strip() for t in args.types.split(",") if t.strip()] or None
    worker = Worker(concurrency=args.concurrency, types=types)

    if args.once:
        autodiscover()
        processed = worker.run_until_idle()
        log.info("processed %s job(s)", processed)
        return 0

    stop_event = threading.Event()

    def _handle_signal(signum: int, _frame: object) -> None:
        log.info("received signal %s, shutting down", signum)
        stop_event.set()

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, _handle_signal)
            except (ValueError, OSError):  # pragma: no cover - not in main thread / unsupported
                pass

    worker.start()
    try:
        while not stop_event.wait(1.0):
            pass
    except KeyboardInterrupt:  # pragma: no cover - signal handler normally catches it
        pass
    finally:
        clean = worker.stop(timeout=args.grace)
    return 0 if clean else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
