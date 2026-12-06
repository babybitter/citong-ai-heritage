import os
import signal
import socket
import time
from datetime import UTC, datetime

from sqlalchemy import text

from citong.infrastructure.database import database_engine
from citong.infrastructure.health import dependency_health
from citong.modules.authorization.service import Authorization
from citong.modules.identity.authentication import Authentication
from citong.modules.jobs.queue import RedisJobQueue
from citong.modules.jobs.service import JobService
from citong.modules.sop.runtime import SopRuntimeService
from citong.modules.sop.service import SopService
from citong.modules.video.service import VideoService
from citong.modules.vision.service import VisionService
from citong.settings import Settings


def default_worker_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}"


def check_worker_readiness(settings: Settings) -> dict:
    deps = dependency_health(settings)
    db_ready = deps["database"]["status"] == "ready"
    queue_ready = deps["queue"]["status"] == "ready"
    schema_ready = False
    if db_ready and settings.database_url:
        engine = database_engine(settings)
        try:
            with engine.connect() as conn:
                reg = conn.execute(
                    text("SELECT to_regclass(:t)"),
                    {"t": f'"{settings.auth_schema}".background_jobs'},
                ).scalar_one()
                schema_ready = reg is not None
        except Exception:
            schema_ready = False
        finally:
            engine.dispose()
    ready = db_ready and queue_ready and schema_ready
    return {
        "entry": "citong.worker",
        "job_processing_ready": ready,
        "schema": settings.auth_schema,
        "database": deps["database"],
        "queue": deps["queue"],
        "worker_schema": "ready" if schema_ready else "missing",
    }


class WorkerRunner:
    def __init__(
        self,
        settings: Settings,
        *,
        job_service: JobService | None = None,
        worker_id: str | None = None,
        service_token: str | None = None,
        extra_services_factory=None,
    ):
        self.settings = settings
        self.worker_id = worker_id or default_worker_id()
        self.service_token = service_token
        self._owns_auth = job_service is None
        if job_service is None:
            self.auth = Authentication(settings)
            self.authorization = Authorization(self.auth)
            self.queue = RedisJobQueue(
                settings.redis_url.get_secret_value() if settings.redis_url else "",
                settings.auth_schema,
            )
            self.jobs = JobService(self.authorization, queue=self.queue)
            self.sop_templates = SopService(self.authorization)
            self.sop_runtime = SopRuntimeService(
                self.authorization, sop_service=self.sop_templates, job_service=self.jobs
            )
            self.videos = VideoService(self.authorization, job_service=self.jobs)
            self.vision = VisionService(self.authorization, self.jobs)
            if extra_services_factory is not None:
                extra_services_factory(self.authorization, self.jobs)
        else:
            self.jobs = job_service
            self.authorization = job_service.authorization
            self.auth = job_service.auth
            self.queue = job_service._require_queue()

    def close(self) -> None:
        if self._owns_auth:
            self.auth.engine.dispose()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def reconcile(self, *, limit: int = 50) -> dict:
        reclaimed = self.jobs.reclaim_expired(limit=limit)
        flushed = self.jobs.flush_outbox(limit=max(limit, 100), strict=False)
        promoted = self.queue.promote_due(limit=max(limit, 100))
        return {"reclaimed": reclaimed, "flushed": flushed, "promoted": promoted}

    def run_once(self, *, wait_seconds: float = 0.0) -> dict:
        reconcile_summary = self.reconcile()
        envelope = self.queue.pop(timeout_seconds=wait_seconds)
        if envelope is None:
            return {"processed": False, "outcome": "empty", "reconcile": reconcile_summary}
        result = self.jobs.handle_dispatch_envelope(
            envelope, worker_id=self.worker_id, service_token=self.service_token
        )
        return {**result, "reconcile": reconcile_summary}

    def drain(self, *, max_jobs: int = 100) -> list[dict]:
        outcomes = []
        for _ in range(max_jobs):
            item = self.run_once(wait_seconds=0.0)
            if not item.get("processed") and item.get("outcome") == "empty":
                break
            outcomes.append(item)
        return outcomes

    def run_loop(
        self,
        *,
        poll_seconds: float = 1.0,
        max_jobs: int | None = None,
        max_idle_polls: int | None = None,
    ) -> dict:
        stop = {"flag": False}

        def _stop(*_args):
            stop["flag"] = True

        prev_int = signal.getsignal(signal.SIGINT)
        prev_term = signal.getsignal(signal.SIGTERM) if hasattr(signal, "SIGTERM") else None
        try:
            signal.signal(signal.SIGINT, _stop)
            if hasattr(signal, "SIGTERM"):
                signal.signal(signal.SIGTERM, _stop)
        except ValueError:
            pass
        processed = 0
        idle_polls = 0
        outcomes = []
        try:
            while not stop["flag"]:
                res = self.run_once(wait_seconds=poll_seconds)
                if res.get("outcome") == "empty":
                    idle_polls += 1
                    if max_idle_polls is not None and idle_polls >= max_idle_polls:
                        break
                    time.sleep(min(poll_seconds, 0.25))
                    continue
                idle_polls = 0
                outcomes.append(res)
                if res.get("processed"):
                    processed += 1
                    if max_jobs is not None and processed >= max_jobs:
                        break
        finally:
            try:
                signal.signal(signal.SIGINT, prev_int)
                if prev_term is not None and hasattr(signal, "SIGTERM"):
                    signal.signal(signal.SIGTERM, prev_term)
            except ValueError:
                pass
        return {
            "worker_id": self.worker_id,
            "processed": processed,
            "outcomes": outcomes,
            "stopped_at": datetime.now(UTC).isoformat(),
        }
