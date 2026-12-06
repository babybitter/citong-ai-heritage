import hashlib
import hmac
import json
import os
import re
import shutil
import tempfile
from datetime import UTC
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import text

from citong.modules.assets.commands import canonical
from citong.modules.authorization.models import CommandLookup, ResourceFacts, ResourceRef
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import lock_domain, row
from citong.modules.jobs import repository as job_repo
from citong.modules.jobs.models import (
    JobExecutionResult,
    JobFencingError,
    JobKindSpec,
    RetryPolicy,
    TerminalJobError,
)
from citong.modules.video import repository as repo
from citong.modules.video.extractor import (
    extract_frames_at_interval,
    probe_video,
    resolve_tool_binary,
)
from citong.modules.video.models import (
    ALLOWED_VIDEO_MEDIA_TYPES,
    CancelExtractCommand,
    RegisterVideoCommand,
    SelectFramesCommand,
    StartExtractCommand,
    VideoFault,
    VideoLimits,
)

KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{8,128}")


def _digest_key(rate_key: bytes, key: str) -> str:
    return hmac.digest(
        rate_key, b"citong-video-idempotency-v1\0" + key.encode("ascii"), "sha256"
    ).hex()


class VideoCollectionAdapter:
    def __init__(self, service):
        self.service = service

    def resolve(self, conn, identity: UUID, *, lock: bool) -> ResourceFacts | None:
        ns = self.service.ns
        found = conn.execute(
            text(f"SELECT id FROM {ns}.projects WHERE id=:id"), {"id": identity}
        ).scalar_one_or_none()
        if found is None:
            return None
        return ResourceFacts(
            ResourceRef("video_collection", identity),
            identity,
            1,
            frozenset({"task.read", "capture.execute", "observation.submit"}),
            "metadata",
            professional_required=False,
        )

    def list_ids(self, conn, project_id: UUID) -> list[UUID]:
        return [project_id]


class VideoAssetAdapter:
    def __init__(self, service):
        self.service = service

    def resolve(self, conn, identity: UUID, *, lock: bool) -> ResourceFacts | None:
        ns = repo.ensure_video_schema(conn, self.service.schema)
        item = row(
            conn,
            f"SELECT * FROM {ns}.video_assets WHERE id=:id" + (" FOR UPDATE" if lock else ""),
            {"id": identity},
        )
        if item is None:
            return None
        return ResourceFacts(
            ResourceRef("video_asset", identity),
            item["project_id"],
            item["version"],
            frozenset({"task.read", "capture.execute", "observation.submit"}),
            "metadata",
            professional_required=False,
        )

    def list_ids(self, conn, project_id: UUID) -> list[UUID]:
        ns = repo.ensure_video_schema(conn, self.service.schema)
        return (
            conn.execute(
                text(f"SELECT id FROM {ns}.video_assets WHERE project_id=:p ORDER BY id"),
                {"p": project_id},
            )
            .scalars()
            .all()
        )


class _VideoCreateWrite:
    def __init__(self, *, key_digest: str, fingerprint: str):
        self.key_digest = key_digest
        self.fingerprint = fingerprint


class _VideoActionWrite:
    def __init__(self, *, action: str, key_digest: str, fingerprint: str):
        self.action = action
        self.key_digest = key_digest
        self.fingerprint = fingerprint


class _VideoCreatePolicy:
    action = "capture.execute"

    def __init__(self, service):
        self.service = service

    def lock_scope_and_lookup(self, conn, scope, req: _VideoCreateWrite) -> CommandLookup:
        lock_domain(conn, scope.project_id)
        ns = repo.ensure_video_schema(conn, self.service.schema)
        prior = repo.find_video_by_key(conn, ns, scope.project_id, scope.account_id, req.key_digest)
        if prior is None:
            return CommandLookup(scope, (scope.target,), None, "new")
        state = (
            "in_progress"
            if prior["status"] in {"registered", "staged", "extracting"}
            else ("succeeded" if prior["status"] == "extracted" else "rejected")
        )
        return CommandLookup(scope, (scope.target,), prior["id"], state)

    def check_result_visibility(self, conn, lookup: CommandLookup, decisions) -> None:
        ns = repo.ensure_video_schema(conn, self.service.schema)
        prior = repo.find_video(conn, ns, lookup.scope.project_id, lookup.operation_id)
        if (
            prior is None
            or prior["project_id"] != lookup.scope.project_id
            or prior["created_by_account_id"] != lookup.scope.account_id
            or prior["created_by_actor_id"] != lookup.scope.actor_subject_id
        ):
            raise AuthError("RESOURCE_UNAVAILABLE", 404)


class _VideoCommandPolicy:
    action = "capture.execute"

    def __init__(self, service, op_kind: str):
        self.service = service
        self.op_kind = op_kind

    def lock_scope_and_lookup(self, conn, scope, req: _VideoActionWrite) -> CommandLookup:
        lock_domain(conn, scope.project_id)
        ns = repo.ensure_video_schema(conn, self.service.schema)
        found = row(
            conn,
            f"SELECT k.id,v.status FROM {ns}.video_command_keys k "
            f"JOIN {ns}.video_assets v ON v.id=k.video_id "
            "WHERE k.project_id=:p AND k.account_id=:a AND k.actor_id=:actor "
            "AND k.video_id=:v AND k.action=:act AND k.key_digest=:kd",
            {
                "p": scope.project_id,
                "a": scope.account_id,
                "actor": scope.actor_subject_id,
                "v": scope.target.id,
                "act": self.op_kind,
                "kd": req.key_digest,
            },
        )
        if found is None:
            return CommandLookup(scope, (scope.target,), None, "new")
        state = (
            "in_progress"
            if found["status"] in {"registered", "staged", "extracting"}
            else ("succeeded" if found["status"] == "extracted" else "rejected")
        )
        return CommandLookup(scope, (scope.target,), found["id"], state)

    def check_result_visibility(self, conn, lookup: CommandLookup, decisions) -> None:
        ns = repo.ensure_video_schema(conn, self.service.schema)
        found = row(
            conn,
            f"SELECT * FROM {ns}.video_command_keys WHERE id=:id",
            {"id": lookup.operation_id},
        )
        if (
            found is None
            or found["project_id"] != lookup.scope.project_id
            or found["account_id"] != lookup.scope.account_id
            or found["actor_id"] != lookup.scope.actor_subject_id
        ):
            raise AuthError("RESOURCE_UNAVAILABLE", 404)


class VideoService:
    def __init__(
        self,
        authorization,
        *,
        job_service=None,
        enabled: bool | None = None,
        limits: VideoLimits | None = None,
        spool_root: Path | None = None,
        ffmpeg_bin: str | None = None,
        ffprobe_bin: str | None = None,
        extraction_hook=None,
    ):
        self.auth_svc = authorization
        self.auth = authorization.auth
        self.settings = self.auth.settings
        self.ns = authorization.ns
        self.schema = self.settings.auth_schema
        self.jobs = job_service
        self.enabled = (
            bool(enabled)
            if enabled is not None
            else bool(getattr(self.settings, "video_extension_enabled", True))
        )
        self.limits = limits or VideoLimits(
            max_bytes=int(getattr(self.settings, "video_max_bytes", 50 * 1024 * 1024)),
            max_duration_seconds=float(getattr(self.settings, "video_max_duration_seconds", 120.0)),
            max_frames=int(getattr(self.settings, "video_max_frames", 60)),
        )
        configured_root = spool_root or Path(tempfile.gettempdir()) / "citong-video-store"
        configured_root.mkdir(parents=True, exist_ok=True)
        self.spool_root = configured_root
        self.ffmpeg_bin = ffmpeg_bin or getattr(self.settings, "video_ffmpeg_bin", None)
        self.ffprobe_bin = ffprobe_bin or getattr(self.settings, "video_ffprobe_bin", None)
        self.extraction_hook = extraction_hook

        authorization.adapters["video_collection"] = VideoCollectionAdapter(self)
        authorization.adapters["video_asset"] = VideoAssetAdapter(self)
        authorization.command_policies["video-register"] = _VideoCreatePolicy(self)
        for op in ("extract", "select", "cancel"):
            authorization.command_policies[f"video-{op}"] = _VideoCommandPolicy(self, op)
        if self.jobs is not None:
            self.jobs.register_kind(
                JobKindSpec(
                    kind="video.frame_extract",
                    required_action="capture.execute",
                    handler=self._handle_extract_job,
                    default_retry=RetryPolicy(
                        max_attempts=2,
                        initial_backoff_ms=50,
                        backoff_multiplier=1.0,
                        lease_seconds=60,
                    ),
                    allowed_target_kinds=frozenset({"video_asset"}),
                    on_terminal_failure=self._on_extract_terminal_failure,
                )
            )

    def _require_enabled(self) -> None:
        if not self.enabled:
            raise AuthError("VIDEO_EXTENSION_DISABLED", 503)

    def _require_jobs(self):
        if self.jobs is None or self.jobs.queue is None:
            raise AuthError("VIDEO_EXTENSION_UNAVAILABLE", 503)
        return self.jobs

    def _parse_key(self, key: str) -> str:
        if not isinstance(key, str) or not KEY_PATTERN.fullmatch(key):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        return key

    def _staged_video_path(self, project_id: UUID, video_id: UUID, ext: str) -> Path:
        base = self.spool_root / self.schema / project_id.hex
        base.mkdir(parents=True, exist_ok=True)
        safe_ext = ".mov" if ext.lower() == ".mov" else ".mp4"
        return base / f"{video_id.hex}{safe_ext}"

    def _frame_dir(self, project_id: UUID, video_id: UUID, generation: int) -> Path:
        return self.spool_root / self.schema / project_id.hex / f"{video_id.hex}-gen-{generation}"

    def _record_command_key(
        self,
        conn,
        ns: str,
        *,
        project_id: UUID,
        video_id: UUID,
        decision,
        action: str,
        key_digest: str,
        fingerprint: str,
        response_payload: dict,
    ) -> None:
        conn.execute(
            text(
                f"INSERT INTO {ns}.video_command_keys ("
                "id, project_id, video_id, account_id, actor_id, action, key_digest, fingerprint, response_payload"
                ") VALUES ("
                ":id, :p, :v, :acc, :actor, :act, :kd, :fp, CAST(:resp AS jsonb)"
                ")"
            ),
            {
                "id": uuid4(),
                "p": project_id,
                "v": video_id,
                "acc": decision.principal.account_id,
                "actor": decision.principal.actor_subject_id,
                "act": action,
                "kd": key_digest,
                "fp": fingerprint,
                "resp": json.dumps(response_payload, ensure_ascii=False),
            },
        )

    def _replay_if_present(
        self, conn, ns: str, authorized, fingerprint: str, project_id: UUID, video_id: UUID
    ) -> dict | None:
        if authorized.lookup.operation_id is None:
            return None
        cmd = row(
            conn,
            f"SELECT * FROM {ns}.video_command_keys WHERE id=:id",
            {"id": authorized.lookup.operation_id},
        )
        if cmd["fingerprint"] != fingerprint:
            raise AuthError("VIDEO_IDEMPOTENCY_CONFLICT", 409)
        authorized.recheck()
        return dict(cmd["response_payload"])

    def _public_video(self, conn, ns: str, v: dict) -> dict:
        frames = repo.list_frames(conn, ns, v["project_id"], v["id"])
        selections = repo.list_selections(conn, ns, v["project_id"], video_id=v["id"])
        return {
            "id": str(v["id"]),
            "project_id": str(v["project_id"]),
            "point_id": str(v["point_id"]),
            "point_version": str(v["point_version"]),
            "execution_id": str(v["execution_id"]) if v["execution_id"] else None,
            "filename": v["filename"],
            "media_type": v["media_type"],
            "byte_length": v["byte_length"],
            "sha256": v["sha256"],
            "source_kind": v["source_kind"],
            "source_reference": v["source_reference"],
            "duration_seconds": v["duration_seconds"],
            "width": v["width"],
            "height": v["height"],
            "codec_name": v["codec_name"],
            "is_vfr": v["is_vfr"],
            "status": v["status"],
            "version": str(v["version"]),
            "extraction_generation": v["extraction_generation"],
            "active_job_id": str(v["active_job_id"]) if v["active_job_id"] else None,
            "last_error_code": v["last_error_code"],
            "series_id": f"video:{v['id']}",
            "sample_group_key": f"{v['point_id']}:video:{v['id']}",
            "candidate_count": sum(1 for f in frames if f["status"] == "candidate"),
            "selected_count": len(selections),
            "created_at": v["created_at"].astimezone(UTC).isoformat(),
            "updated_at": v["updated_at"].astimezone(UTC).isoformat(),
        }

    def _public_frame(self, f: dict) -> dict:
        return {
            "id": str(f["id"]),
            "video_id": str(f["video_id"]),
            "extraction_generation": f["extraction_generation"],
            "job_id": str(f["job_id"]),
            "frame_index": f["frame_index"],
            "timestamp_ms": f["timestamp_ms"],
            "pts_seconds": f["pts_seconds"],
            "media_type": f["media_type"],
            "width": f["width"],
            "height": f["height"],
            "byte_length": f["byte_length"],
            "frame_sha256": f["frame_sha256"],
            "extraction_params": dict(f["extraction_params"]),
            "series_id": f["series_id"],
            "sample_group_key": f["sample_group_key"],
            "status": f["status"],
            "created_at": f["created_at"].astimezone(UTC).isoformat(),
        }

    def register_video(
        self,
        token: str | None,
        project_id: UUID,
        command: RegisterVideoCommand,
        *,
        key: str,
        request_id: UUID,
    ) -> dict:
        self._require_enabled()
        self._parse_key(key)
        if command.media_type not in ALLOWED_VIDEO_MEDIA_TYPES:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        if command.byte_length > self.limits.max_bytes:
            raise AuthError("VIDEO_SIZE_EXCEEDED", 413)
        key_digest = _digest_key(self.auth.rate_key, f"register:{project_id}:{key}")
        input_obj = command.model_dump(mode="json")
        input_digest = hashlib.sha256(canonical(input_obj)).hexdigest()
        req = _VideoCreateWrite(key_digest=key_digest, fingerprint=input_digest)
        with self.auth_svc.command(
            token,
            project_id,
            "video-register",
            ResourceRef("video_collection", project_id),
            req,
            request_id=request_id,
        ) as (conn, authorized):
            decision = authorized.decisions[0]
            if decision.principal.subject_kind != "person":
                raise AuthError("AUTH_FORBIDDEN", 403)
            ns = repo.ensure_video_schema(conn, self.schema)
            if authorized.lookup.operation_id is not None:
                prior = repo.find_video(conn, ns, project_id, authorized.lookup.operation_id)
                if prior["input_digest"] != input_digest:
                    raise AuthError("VIDEO_IDEMPOTENCY_CONFLICT", 409)
                authorized.recheck()
                return self._public_video(conn, ns, dict(prior))
            point = row(
                conn,
                f"SELECT asset_id FROM {ns}.heritage_asset_versions "
                "WHERE project_id=:p AND asset_id=:aid AND version=:v",
                {
                    "p": project_id,
                    "aid": command.point_id,
                    "v": int(command.point_version),
                },
            )
            if point is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            if command.execution_id is not None:
                exe = row(
                    conn,
                    f"SELECT id FROM {ns}.inspection_executions WHERE project_id=:p AND id=:e",
                    {"p": project_id, "e": command.execution_id},
                )
                if exe is None:
                    raise AuthError("RESOURCE_UNAVAILABLE", 404)
            vid = uuid4()
            conn.execute(
                text(
                    f"INSERT INTO {ns}.video_assets ("
                    "id, project_id, point_id, point_version, execution_id, "
                    "filename, media_type, byte_length, sha256, source_kind, source_reference, "
                    "status, version, created_by_account_id, created_by_actor_id, key_digest, input_digest"
                    ") VALUES ("
                    ":id, :p, :pt, :ptv, :ex, :fn, :mt, :blen, :sha, :sk, :sref, "
                    "'registered', 1, :acc, :actor, :kd, :idig"
                    ")"
                ),
                {
                    "id": vid,
                    "p": project_id,
                    "pt": command.point_id,
                    "ptv": int(command.point_version),
                    "ex": command.execution_id,
                    "fn": command.filename,
                    "mt": command.media_type,
                    "blen": command.byte_length,
                    "sha": command.sha256,
                    "sk": command.source_kind,
                    "sref": command.source_reference,
                    "acc": decision.principal.account_id,
                    "actor": decision.principal.actor_subject_id,
                    "kd": key_digest,
                    "idig": input_digest,
                },
            )
            created = dict(repo.find_video(conn, ns, project_id, vid))
            return self._public_video(conn, ns, created)

    def stage_video_bytes(
        self,
        token: str | None,
        project_id: UUID,
        video_id: UUID,
        raw_bytes: bytes,
        *,
        expected_version: int,
        request_id: UUID,
    ) -> dict:
        self._require_enabled()
        ffprobe_bin = resolve_tool_binary(self.ffprobe_bin, "ffprobe")
        if len(raw_bytes) > self.limits.max_bytes:
            raise AuthError("VIDEO_SIZE_EXCEEDED", 413)
        digest = hashlib.sha256(raw_bytes).hexdigest()
        ref = ResourceRef("video_asset", video_id)
        with self.auth_svc.resources(
            token,
            project_id,
            "capture.execute",
            (ref,),
            expected_versions={ref: expected_version},
            request_id=request_id,
        ) as (conn, _):
            ns = repo.ensure_video_schema(conn, self.schema)
            v = repo.find_video(conn, ns, project_id, video_id)
            if v is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            if v["version"] != expected_version:
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            if v["status"] not in {"registered", "failed", "cancelled"}:
                raise AuthError("VIDEO_STATE_CONFLICT", 409)
            if len(raw_bytes) != v["byte_length"] or digest != v["sha256"]:
                raise AuthError("VIDEO_DIGEST_MISMATCH", 422)
            ext = Path(v["filename"]).suffix.lower()

        staged_tmp: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix="citong-vprobe-", suffix=ext, dir=self.spool_root, delete=False
            ) as tmp:
                staged_tmp = Path(tmp.name)
                tmp.write(raw_bytes)
            probe = probe_video(ffprobe_bin, staged_tmp, self.limits)
            dest = self._staged_video_path(project_id, video_id, ext)
            os.replace(staged_tmp, dest)
            staged_tmp = None
        except VideoFault as exc:
            raise AuthError(exc.code, exc.status) from None
        finally:
            if staged_tmp is not None:
                staged_tmp.unlink(missing_ok=True)

        with self.auth_svc.resources(
            token,
            project_id,
            "capture.execute",
            (ref,),
            expected_versions={ref: expected_version},
            request_id=request_id,
        ) as (conn, _):
            lock_domain(conn, project_id)
            ns = repo.ensure_video_schema(conn, self.schema)
            v = repo.find_video(conn, ns, project_id, video_id, lock=True)
            if v is None:
                dest.unlink(missing_ok=True)
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            if v["version"] != expected_version:
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            conn.execute(
                text(
                    f"UPDATE {ns}.video_assets SET "
                    "status='staged', version=version+1, duration_seconds=:dur, "
                    "width=:w, height=:h, codec_name=:codec, r_frame_rate=:rfps, "
                    "avg_frame_rate=:afps, is_vfr=:vfr, updated_at=clock_timestamp() "
                    "WHERE id=:id"
                ),
                {
                    "dur": probe.duration_seconds,
                    "w": probe.width,
                    "h": probe.height,
                    "codec": probe.codec_name,
                    "rfps": probe.r_frame_rate,
                    "afps": probe.avg_frame_rate,
                    "vfr": probe.is_vfr,
                    "id": video_id,
                },
            )
            return self._public_video(
                conn, ns, dict(repo.find_video(conn, ns, project_id, video_id))
            )

    def start_extract(
        self,
        token: str | None,
        project_id: UUID,
        video_id: UUID,
        command: StartExtractCommand,
        *,
        key: str,
        request_id: UUID,
    ) -> dict:
        self._require_enabled()
        self._parse_key(key)
        jobs_svc = self._require_jobs()
        if command.max_frames > self.limits.max_frames:
            raise AuthError("VIDEO_FRAME_BUDGET_EXCEEDED", 422)
        if command.interval_seconds < self.limits.min_interval_seconds:
            raise AuthError("VIDEO_INTERVAL_INVALID", 422)
        key_digest = _digest_key(self.auth.rate_key, f"extract:{video_id}:{key}")
        fingerprint = hashlib.sha256(
            canonical(
                {"op": "extract", "video_id": str(video_id), "cmd": command.model_dump(mode="json")}
            )
        ).hexdigest()
        req = _VideoActionWrite(action="extract", key_digest=key_digest, fingerprint=fingerprint)
        should_flush = False
        result = None
        with self.auth_svc.command(
            token,
            project_id,
            "video-extract",
            ResourceRef("video_asset", video_id),
            req,
            request_id=request_id,
        ) as (conn, authorized):
            decision = authorized.decisions[0]
            if decision.principal.subject_kind != "person":
                raise AuthError("AUTH_FORBIDDEN", 403)
            ns = repo.ensure_video_schema(conn, self.schema)
            replayed = self._replay_if_present(
                conn, ns, authorized, fingerprint, project_id, video_id
            )
            if replayed is not None:
                return replayed
            v = repo.find_video(conn, ns, project_id, video_id, lock=True)
            if v is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            if v["version"] != int(command.expected_version):
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            if v["status"] not in {"staged", "extracted", "cancelled", "failed"}:
                raise AuthError("VIDEO_STATE_CONFLICT", 409)
            staged = self._staged_video_path(project_id, video_id, Path(v["filename"]).suffix)
            if not staged.is_file():
                raise AuthError("VIDEO_SOURCE_MISSING", 409)
            new_gen = v["extraction_generation"] + 1
            new_ver = v["version"] + 1
            extract_params = {
                "interval_seconds": float(command.interval_seconds),
                "max_frames": int(command.max_frames),
                "series_id": f"video:{video_id}",
                "sample_group_key": f"{v['point_id']}:video:{video_id}",
            }
            spec = jobs_svc.kinds["video.frame_extract"]
            frozen_input = {
                "job_kind": "video.frame_extract",
                "target_kind": "video_asset",
                "target_id": str(video_id),
                "payload": {
                    "video_id": str(video_id),
                    "point_id": str(v["point_id"]),
                    "filename": v["filename"],
                    "extraction_generation": new_gen,
                    "interval_seconds": float(command.interval_seconds),
                    "max_frames": int(command.max_frames),
                },
                "retry_policy": spec.default_retry.model_dump(mode="json"),
                "reason": command.reason,
            }
            job_row = job_repo.create_job_with_outbox(
                conn,
                jobs_svc.ns,
                project_id=project_id,
                operation_id=uuid4(),
                job_kind="video.frame_extract",
                required_action="capture.execute",
                target_kind="video_asset",
                target_id=video_id,
                authority_refs=[{"kind": "video_asset", "id": str(video_id)}],
                expected_versions={f"video_asset:{video_id}": new_ver},
                initiator_account_id=decision.principal.account_id,
                initiator_actor_id=decision.principal.actor_subject_id,
                initiator_membership_id=decision.project.membership_id,
                authorization_version=decision.project.authorization_version,
                authorization_input_ids=list(decision.input_record_ids),
                idempotency_scope_digest=hashlib.sha256(
                    canonical({"p": str(project_id), "v": str(video_id), "gen": new_gen})
                ).hexdigest(),
                idempotency_key_id="k1",
                idempotency_key_digest=_digest_key(
                    self.auth.rate_key, f"video-extract-job:{video_id}:{new_gen}"
                ),
                input_snapshot=frozen_input,
                input_digest=hashlib.sha256(canonical(frozen_input)).hexdigest(),
                retry_policy=spec.default_retry,
                request_id=request_id,
                correlation_id=request_id,
                queue_name=jobs_svc.queue.ready_key,
                reason=command.reason,
            )
            conn.execute(
                text(
                    f"UPDATE {ns}.video_assets SET "
                    "status='extracting', version=:ver, extraction_generation=:gen, "
                    "active_job_id=:jid, extraction_params=CAST(:ep AS jsonb), "
                    "last_error_code=NULL, updated_at=clock_timestamp() WHERE id=:id"
                ),
                {
                    "ver": new_ver,
                    "gen": new_gen,
                    "jid": job_row["id"],
                    "ep": json.dumps(extract_params, ensure_ascii=False),
                    "id": video_id,
                },
            )
            result = self._public_video(
                conn, ns, dict(repo.find_video(conn, ns, project_id, video_id))
            )
            self._record_command_key(
                conn,
                ns,
                project_id=project_id,
                video_id=video_id,
                decision=decision,
                action="extract",
                key_digest=key_digest,
                fingerprint=fingerprint,
                response_payload=result,
            )
            should_flush = True
        if should_flush:
            jobs_svc.flush_outbox(strict=False)
        return result

    def _handle_extract_job(self, claimed) -> JobExecutionResult:
        if not self.enabled:
            raise TerminalJobError("VIDEO_EXTENSION_DISABLED")
        ffmpeg_bin = resolve_tool_binary(self.ffmpeg_bin, "ffmpeg")
        ffprobe_bin = resolve_tool_binary(self.ffprobe_bin, "ffprobe")
        payload = dict(claimed.input_snapshot["payload"])
        video_id = UUID(str(payload["video_id"]))
        point_id = UUID(str(payload["point_id"]))
        gen = int(payload["extraction_generation"])
        staged = self._staged_video_path(
            claimed.project_id, video_id, Path(payload["filename"]).suffix
        )
        if not staged.is_file():
            raise TerminalJobError("VIDEO_SOURCE_MISSING")
        temp_work = Path(tempfile.mkdtemp(prefix="citong-vwork-", dir=self.spool_root))
        try:
            probe, frames = extract_frames_at_interval(
                ffmpeg_bin,
                ffprobe_bin,
                staged,
                work_dir=temp_work,
                interval_seconds=float(payload["interval_seconds"]),
                max_frames=int(payload["max_frames"]),
                limits=self.limits,
            )
            if self.extraction_hook is not None:
                self.extraction_hook(video_id, claimed)
            with self.auth.transaction() as check_conn:
                check_ns = repo.ensure_video_schema(check_conn, self.schema)
                v_now = repo.find_video(check_conn, check_ns, claimed.project_id, video_id)
                still_active = (
                    v_now is not None
                    and v_now["status"] == "extracting"
                    and v_now["extraction_generation"] == gen
                    and v_now["active_job_id"] == claimed.job_id
                )
            stored_frames = []
            if still_active:
                dest_dir = self._frame_dir(claimed.project_id, video_id, gen)
                dest_dir.mkdir(parents=True, exist_ok=True)
                for f in frames:
                    dest_file = dest_dir / f"frame-{f.frame_index:05d}.png"
                    shutil.copyfile(f.temp_path, dest_file)
                    stored_frames.append(
                        {
                            "frame_index": f.frame_index,
                            "timestamp_ms": f.timestamp_ms,
                            "pts_seconds": f.pts_seconds,
                            "media_type": f.media_type,
                            "width": f.width,
                            "height": f.height,
                            "byte_length": f.byte_length,
                            "frame_sha256": f.sha256,
                            "object_key": f"video-frames/{claimed.project_id.hex}/{video_id.hex}/gen-{gen}/frame-{f.frame_index:05d}.png",
                            "extraction_params": {
                                "interval_seconds": float(payload["interval_seconds"]),
                                "max_frames": int(payload["max_frames"]),
                                "codec": probe.codec_name,
                                "is_vfr": probe.is_vfr,
                                "duration_seconds": round(probe.duration_seconds, 6),
                            },
                            "series_id": f"video:{video_id}",
                            "sample_group_key": f"{point_id}:video:{video_id}",
                        }
                    )
        except VideoFault as exc:
            raise TerminalJobError(exc.code) from None
        finally:
            shutil.rmtree(temp_work, ignore_errors=True)

        return JobExecutionResult(
            result_payload={
                "video_id": str(video_id),
                "extraction_generation": gen,
                "frame_count": len(stored_frames),
                "series_id": f"video:{video_id}",
            },
            result_key=f"video-extract:{video_id}:{gen}",
            result_summary={"frame_count": len(stored_frames), "generation": gen},
            on_commit=lambda conn, job: self._commit_extracted_frames(
                conn, job=job, video_id=video_id, expected_gen=gen, stored_frames=stored_frames
            ),
        )

    def _commit_extracted_frames(
        self, conn, *, job: dict, video_id: UUID, expected_gen: int, stored_frames: list[dict]
    ) -> None:
        ns = repo.ensure_video_schema(conn, self.schema)
        v = repo.find_video_by_id(conn, ns, video_id, lock=True)
        if (
            v is None
            or v["status"] != "extracting"
            or v["extraction_generation"] != expected_gen
            or v["active_job_id"] != job["id"]
        ):
            shutil.rmtree(
                self._frame_dir(job["project_id"], video_id, expected_gen), ignore_errors=True
            )
            raise JobFencingError("VIDEO_STATE_CONFLICT")
        for f in stored_frames:
            repo.insert_frame_candidate(
                conn,
                ns,
                project_id=v["project_id"],
                video_id=video_id,
                extraction_generation=expected_gen,
                job_id=job["id"],
                **f,
            )
        conn.execute(
            text(
                f"UPDATE {ns}.video_assets SET "
                "status='extracted', version=version+1, active_job_id=NULL, updated_at=clock_timestamp() "
                "WHERE id=:id"
            ),
            {"id": video_id},
        )

    def _on_extract_terminal_failure(self, conn, job: dict, error_code: str) -> None:
        ns = repo.ensure_video_schema(conn, self.schema)
        video_id = UUID(str(job["target_id"]))
        v = repo.find_video_by_id(conn, ns, video_id, lock=True)
        if v is None or v["status"] != "extracting" or v["active_job_id"] != job["id"]:
            return
        shutil.rmtree(
            self._frame_dir(v["project_id"], video_id, v["extraction_generation"]),
            ignore_errors=True,
        )
        conn.execute(
            text(
                f"UPDATE {ns}.video_assets SET "
                "status='failed', version=version+1, active_job_id=NULL, "
                "last_error_code=:code, updated_at=clock_timestamp() WHERE id=:id"
            ),
            {"code": error_code, "id": video_id},
        )

    def cancel_extract(
        self,
        token: str | None,
        project_id: UUID,
        video_id: UUID,
        command: CancelExtractCommand,
        *,
        key: str,
        request_id: UUID,
    ) -> dict:
        self._require_enabled()
        self._parse_key(key)
        jobs_svc = self._require_jobs()
        key_digest = _digest_key(self.auth.rate_key, f"cancel:{video_id}:{key}")
        fingerprint = hashlib.sha256(
            canonical(
                {"op": "cancel", "video_id": str(video_id), "cmd": command.model_dump(mode="json")}
            )
        ).hexdigest()
        req = _VideoActionWrite(action="cancel", key_digest=key_digest, fingerprint=fingerprint)
        with self.auth_svc.command(
            token,
            project_id,
            "video-cancel",
            ResourceRef("video_asset", video_id),
            req,
            request_id=request_id,
        ) as (conn, authorized):
            decision = authorized.decisions[0]
            if decision.principal.subject_kind != "person":
                raise AuthError("AUTH_FORBIDDEN", 403)
            ns = repo.ensure_video_schema(conn, self.schema)
            replayed = self._replay_if_present(
                conn, ns, authorized, fingerprint, project_id, video_id
            )
            if replayed is not None:
                return replayed
            peek = repo.find_video(conn, ns, project_id, video_id, lock=False)
            if peek is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            if peek["status"] != "extracting" or not peek["active_job_id"]:
                if peek["version"] != int(command.expected_version):
                    raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
                raise AuthError("VIDEO_STATE_CONFLICT", 409)
            cur_job = job_repo.find_job_by_id(conn, jobs_svc.ns, peek["active_job_id"], lock=True)
            v = repo.find_video(conn, ns, project_id, video_id, lock=True)
            if v["version"] != int(command.expected_version):
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            if v["status"] != "extracting":
                raise AuthError("VIDEO_STATE_CONFLICT", 409)
            if cur_job and cur_job["status"] in {"queued", "running"}:
                now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
                new_ver = cur_job["version"] + 1
                new_fence = cur_job["fencing_token"] + 1
                new_cgen = cur_job["cancel_generation"] + 1
                if cur_job["last_attempt_id"] is not None:
                    conn.execute(
                        text(
                            f"UPDATE {jobs_svc.ns}.background_job_attempts SET "
                            "status='stale_rejected', error_code='JOB_CANCELLED', finished_at=:now "
                            "WHERE id=:aid AND status='running'"
                        ),
                        {"now": now, "aid": cur_job["last_attempt_id"]},
                    )
                conn.execute(
                    text(
                        f"UPDATE {jobs_svc.ns}.background_jobs SET "
                        "status='cancelled', version=:ver, fencing_token=:fence, cancel_generation=:cgen, "
                        "lease_id=NULL, lease_until=NULL, claimed_by_worker=NULL, "
                        "cancelled_at=:now, cancelled_by_account_id=:acc, cancel_reason=:reason, updated_at=:now "
                        "WHERE id=:id"
                    ),
                    {
                        "ver": new_ver,
                        "fence": new_fence,
                        "cgen": new_cgen,
                        "now": now,
                        "acc": decision.principal.account_id,
                        "reason": command.reason,
                        "id": cur_job["id"],
                    },
                )
                job_repo.append_job_event(
                    conn,
                    jobs_svc.ns,
                    project_id=project_id,
                    job_id=cur_job["id"],
                    event_type="cancelled",
                    job_status="cancelled",
                    job_version=new_ver,
                    fencing_token=new_fence,
                    attempt_no=cur_job["attempt_count"],
                    run_id=cur_job["last_run_id"],
                    attempt_id=cur_job["last_attempt_id"],
                    request_id=request_id,
                    correlation_id=cur_job["correlation_id"],
                    operation_id=cur_job["operation_id"],
                    actor_account_id=decision.principal.account_id,
                    reason_code="JOB_CANCELLED",
                    detail={"cancel_generation": new_cgen, "reason": command.reason},
                )
            shutil.rmtree(
                self._frame_dir(project_id, video_id, v["extraction_generation"]),
                ignore_errors=True,
            )
            conn.execute(
                text(
                    f"UPDATE {ns}.video_assets SET "
                    "status='cancelled', version=version+1, active_job_id=NULL, updated_at=clock_timestamp() "
                    "WHERE id=:id"
                ),
                {"id": video_id},
            )
            result = self._public_video(
                conn, ns, dict(repo.find_video(conn, ns, project_id, video_id))
            )
            self._record_command_key(
                conn,
                ns,
                project_id=project_id,
                video_id=video_id,
                decision=decision,
                action="cancel",
                key_digest=key_digest,
                fingerprint=fingerprint,
                response_payload=result,
            )
            return result

    def listing(
        self,
        token: str | None,
        project_id: UUID,
        *,
        limit: int = 50,
        point_id: UUID | None = None,
        request_id: UUID | None = None,
    ) -> dict:
        self._require_enabled()
        with self.auth_svc.resources(
            token,
            project_id,
            "task.read",
            (ResourceRef("video_collection", project_id),),
            request_id=request_id,
        ) as (conn, decisions):
            ns = repo.ensure_video_schema(conn, self.schema)
            rows = repo.list_videos(conn, ns, project_id, limit=limit, point_id=point_id)
            return {
                "items": [self._public_video(conn, ns, dict(r)) for r in rows[:limit]],
                "evaluated_at": decisions[0].evaluated_at.astimezone(UTC).isoformat(),
            }

    def detail(
        self, token: str | None, project_id: UUID, video_id: UUID, *, request_id: UUID | None = None
    ) -> dict:
        self._require_enabled()
        with self.auth_svc.resources(
            token,
            project_id,
            "task.read",
            (ResourceRef("video_asset", video_id),),
            request_id=request_id,
        ) as (conn, _):
            ns = repo.ensure_video_schema(conn, self.schema)
            v = repo.find_video(conn, ns, project_id, video_id)
            if v is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            return self._public_video(conn, ns, dict(v))

    def list_frames(
        self,
        token: str | None,
        project_id: UUID,
        video_id: UUID,
        *,
        status: str | None = None,
        request_id: UUID | None = None,
    ) -> dict:
        self._require_enabled()
        if status is not None and status not in {"candidate", "selected", "discarded"}:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        with self.auth_svc.resources(
            token,
            project_id,
            "task.read",
            (ResourceRef("video_asset", video_id),),
            request_id=request_id,
        ) as (conn, decisions):
            ns = repo.ensure_video_schema(conn, self.schema)
            v = repo.find_video(conn, ns, project_id, video_id)
            if v is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            frames = repo.list_frames(conn, ns, project_id, video_id, status=status)
            return {
                "video_id": str(video_id),
                "items": [self._public_frame(dict(f)) for f in frames],
                "evaluated_at": decisions[0].evaluated_at.astimezone(UTC).isoformat(),
            }

    def select_frames(
        self,
        token: str | None,
        project_id: UUID,
        video_id: UUID,
        command: SelectFramesCommand,
        *,
        key: str,
        request_id: UUID,
    ) -> dict:
        self._require_enabled()
        self._parse_key(key)
        key_digest = _digest_key(self.auth.rate_key, f"select:{video_id}:{key}")
        fingerprint = hashlib.sha256(
            canonical(
                {"op": "select", "video_id": str(video_id), "cmd": command.model_dump(mode="json")}
            )
        ).hexdigest()
        req = _VideoActionWrite(action="select", key_digest=key_digest, fingerprint=fingerprint)
        with self.auth_svc.command(
            token,
            project_id,
            "video-select",
            ResourceRef("video_asset", video_id),
            req,
            request_id=request_id,
        ) as (conn, authorized):
            decision = authorized.decisions[0]
            if decision.principal.subject_kind != "person":
                raise AuthError("AUTH_FORBIDDEN", 403)
            ns = repo.ensure_video_schema(conn, self.schema)
            replayed = self._replay_if_present(
                conn, ns, authorized, fingerprint, project_id, video_id
            )
            if replayed is not None:
                return replayed
            v = repo.find_video(conn, ns, project_id, video_id, lock=True)
            if v is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            if v["version"] != int(command.expected_version):
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            if v["point_id"] != command.point_id:
                raise AuthError("VIDEO_POINT_MISMATCH", 409)
            if command.execution_id is not None:
                exe = row(
                    conn,
                    f"SELECT id FROM {ns}.inspection_executions WHERE project_id=:p AND id=:e",
                    {"p": project_id, "e": command.execution_id},
                )
                if exe is None:
                    raise AuthError("RESOURCE_UNAVAILABLE", 404)
            if command.observation_id is not None:
                obs = row(
                    conn,
                    f"SELECT o.id FROM {ns}.observations o "
                    f"JOIN {ns}.observation_versions ov "
                    "ON ov.project_id=o.project_id AND ov.observation_id=o.id "
                    "WHERE o.project_id=:p AND o.id=:oid AND ov.asset_id=:aid LIMIT 1",
                    {"p": project_id, "oid": command.observation_id, "aid": command.point_id},
                )
                if obs is None:
                    raise AuthError("RESOURCE_UNAVAILABLE", 404)
            frames = (
                conn.execute(
                    text(
                        f"SELECT * FROM {ns}.video_frame_candidates "
                        "WHERE project_id=:p AND video_id=:v AND id=ANY(:ids) FOR UPDATE"
                    ),
                    {"p": project_id, "v": video_id, "ids": list(command.frame_ids)},
                )
                .mappings()
                .all()
            )
            if len(frames) != len(command.frame_ids):
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            for f in frames:
                if f["status"] != "candidate":
                    raise AuthError("VIDEO_FRAME_ALREADY_SELECTED", 409)
            sel_ids = []
            for f in frames:
                sid = uuid4()
                sel_ids.append(str(sid))
                conn.execute(
                    text(f"UPDATE {ns}.video_frame_candidates SET status='selected' WHERE id=:fid"),
                    {"fid": f["id"]},
                )
                conn.execute(
                    text(
                        f"INSERT INTO {ns}.video_frame_selections ("
                        "id, project_id, video_id, frame_id, point_id, execution_id, observation_id, "
                        "series_id, sample_group_key, frame_sha256, timestamp_ms, extraction_params, "
                        "selected_by_account_id, selected_by_actor_id, reason"
                        ") VALUES ("
                        ":id, :p, :v, :fid, :pt, :ex, :obs, :ser, :grp, :sha, :tms, CAST(:ep AS jsonb), "
                        ":acc, :actor, :reason"
                        ")"
                    ),
                    {
                        "id": sid,
                        "p": project_id,
                        "v": video_id,
                        "fid": f["id"],
                        "pt": command.point_id,
                        "ex": command.execution_id,
                        "obs": command.observation_id,
                        "ser": f["series_id"],
                        "grp": f["sample_group_key"],
                        "sha": f["frame_sha256"],
                        "tms": f["timestamp_ms"],
                        "ep": json.dumps(dict(f["extraction_params"]), ensure_ascii=False),
                        "acc": decision.principal.account_id,
                        "actor": decision.principal.actor_subject_id,
                        "reason": command.reason,
                    },
                )
            conn.execute(
                text(
                    f"UPDATE {ns}.video_assets SET version=version+1, updated_at=clock_timestamp() WHERE id=:id"
                ),
                {"id": video_id},
            )
            all_sels = repo.list_selections(conn, ns, project_id, point_id=command.point_id)
            resp = {
                "video": self._public_video(
                    conn, ns, dict(repo.find_video(conn, ns, project_id, video_id))
                ),
                "selected_frame_ids": [str(f) for f in command.frame_ids],
                "selection_ids": sel_ids,
                "selected_frame_count": len(all_sels),
                "independent_sample_group_count": len({s["sample_group_key"] for s in all_sels}),
                "sample_group_keys": sorted({s["sample_group_key"] for s in all_sels}),
            }
            self._record_command_key(
                conn,
                ns,
                project_id=project_id,
                video_id=video_id,
                decision=decision,
                action="select",
                key_digest=key_digest,
                fingerprint=fingerprint,
                response_payload=resp,
            )
            return resp

    def sample_summary(
        self,
        token: str | None,
        project_id: UUID,
        *,
        point_id: UUID | None = None,
        request_id: UUID | None = None,
    ) -> dict:
        self._require_enabled()
        with self.auth_svc.resources(
            token,
            project_id,
            "task.read",
            (ResourceRef("video_collection", project_id),),
            request_id=request_id,
        ) as (conn, decisions):
            ns = repo.ensure_video_schema(conn, self.schema)
            clauses = ["project_id=:p"]
            params: dict = {"p": project_id}
            if point_id is not None:
                clauses.append(
                    "video_id IN (SELECT id FROM "
                    + ns
                    + ".video_assets WHERE project_id=:p AND point_id=:pt)"
                )
                params["pt"] = point_id
            cand_count = conn.execute(
                text(
                    f"SELECT count(*) FROM {ns}.video_frame_candidates "
                    f"WHERE status='candidate' AND {' AND '.join(clauses)}"
                ),
                params,
            ).scalar_one()
            sels = repo.list_selections(conn, ns, project_id, point_id=point_id)
            return {
                "project_id": str(project_id),
                "point_id": str(point_id) if point_id else None,
                "candidate_frame_count": int(cand_count),
                "selected_frame_count": len(sels),
                "independent_sample_group_count": len({s["sample_group_key"] for s in sels}),
                "series_ids": sorted({s["series_id"] for s in sels}),
                "sample_group_keys": sorted({s["sample_group_key"] for s in sels}),
                "evaluated_at": decisions[0].evaluated_at.astimezone(UTC).isoformat(),
            }
