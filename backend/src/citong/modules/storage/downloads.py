from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field

from sqlalchemy import text

from citong.modules.authorization.models import ResourceAdapter, ResourceRef
from citong.modules.authorization.policy import deny
from citong.modules.evidence.repository import _ns
from citong.modules.storage.core import (
    CHUNK_BYTES,
    ContentExpectation,
    ObjectLocator,
    ObjectStore,
    StorageFault,
)
from citong.modules.storage.grant_tokens import (
    KEY_ID,
    GrantContext,
    GrantRecord,
    issue_grant,
    verify_grant,
)
from citong.modules.storage.reconciliation import record_integrity_fault


def single_range(header, size):
    if header is None:
        return 0, size - 1, False
    if (
        not isinstance(header, str)
        or len(header) > 100
        or not header.startswith("bytes=")
        or "," in header
    ):
        raise StorageFault("DOWNLOAD_RANGE_INVALID")
    left, separator, right = header[6:].partition("-")
    if (
        not separator
        or (not left and not right)
        or any(part and (not part.isascii() or not part.isdecimal()) for part in (left, right))
    ):
        raise StorageFault("DOWNLOAD_RANGE_INVALID")
    if not left:
        length = int(right)
        if length <= 0:
            raise StorageFault("DOWNLOAD_RANGE_INVALID")
        return max(0, size - length), size - 1, True
    start = int(left)
    end = min(int(right), size - 1) if right else size - 1
    if start >= size or start > end:
        raise StorageFault("DOWNLOAD_RANGE_INVALID")
    return start, end, True


@dataclass(frozen=True)
class DownloadResources:
    capture_authority: ResourceAdapter
    object_store: ObjectStore
    keys: Mapping[str, bytes] = field(repr=False)
    active_key_id: str

    def create(self, authorization):
        keys = dict(self.keys)
        if (
            self.active_key_id not in keys
            or any(
                not isinstance(k, str)
                or not KEY_ID.fullmatch(k)
                or not isinstance(v, bytes)
                or len(v) != 32
                for k, v in keys.items()
            )
            or not all(
                callable(getattr(self.capture_authority, name, None))
                for name in ("resolve", "list_ids")
            )
            or not callable(getattr(self.object_store, "read_verified", None))
        ):
            raise StorageFault("DOWNLOAD_CONTEXT_UNAVAILABLE")
        authorization.adapters["evidence_capture"] = self.capture_authority
        return DownloadService(
            authorization,
            schema=authorization.auth.settings.auth_schema,
            object_store=self.object_store,
            keys=keys,
            active_key_id=self.active_key_id,
        )


class DownloadService:
    def __init__(
        self,
        authorization,
        *,
        schema,
        object_store,
        keys,
        active_key_id,
        capture_kind="evidence_capture",
    ):
        self.authorization = authorization
        self.auth = authorization.auth
        self.schema = schema
        self.ns = _ns(schema)
        self.store = object_store
        self.keys = dict(keys)
        self.active_key_id = active_key_id
        self.capture_kind = capture_kind
        if capture_kind not in authorization.adapters:
            raise StorageFault("DOWNLOAD_CONTEXT_UNAVAILABLE")

    def _mapping(self, connection, project, capture, file):
        row = (
            connection.execute(
                text(
                    f"WITH RECURSIVE inputs(id) AS (SELECT CAST(:file AS uuid) UNION "
                    f"SELECT i.input_file_id FROM {self.ns}.evidence_file_inputs i JOIN inputs d ON i.output_file_id=d.id WHERE i.project_id=:p) "
                    f"SELECT o.*,f.file_kind,c.original_file_id,c.allowed_uses FROM {self.ns}.storage_objects o "
                    f"JOIN {self.ns}.evidence_files f ON (f.project_id,f.id)=(o.project_id,o.file_id) "
                    f"JOIN {self.ns}.evidence_captures c ON c.project_id=o.project_id AND c.id=:capture "
                    "WHERE o.project_id=:p AND o.file_id=:file AND o.state='registered' "
                    "AND c.original_file_id IN (SELECT id FROM inputs) AND c.allowed_uses @> ARRAY['store','review'] "
                    "AND (c.retain_until IS NULL OR c.retain_until > clock_timestamp()) FOR SHARE OF o"
                ),
                {"p": project, "capture": capture, "file": file},
            )
            .mappings()
            .one_or_none()
        )
        if not row:
            deny("RESOURCE_UNAVAILABLE", 404)
        if row["integrity_fault_code"]:
            raise StorageFault("STORAGE_INTEGRITY_FAILURE")
        return row

    def issue(self, token, project, file, capture, *, request_id, lifetime_seconds=60):
        with self.authorization.resources(
            token,
            project,
            "evidence.download",
            [ResourceRef(self.capture_kind, capture)],
            request_id=request_id,
        ) as (connection, decisions):
            row = self._mapping(connection, project, capture, file)
            decision = decisions[0]
            context = GrantContext(
                project,
                decision.principal.account_id,
                decision.principal.actor_subject_id,
                file,
                capture,
                row["id"],
                row["generation"],
                row["sha256"],
                row["representation"],
            )
            now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
            record, raw = issue_grant(
                context,
                keys=self.keys,
                active_key_id=self.active_key_id,
                now=now,
                lifetime_seconds=lifetime_seconds,
            )
            connection.execute(
                text(
                    f"INSERT INTO {self.ns}.evidence_download_grants(id,project_id,account_id,actor_subject_id,file_id,capture_id,object_id,generation,sha256,representation,key_id,nonce_sha256,issued_at,expires_at) "
                    "VALUES(:id,:p,:account,:actor,:file,:capture,:object,:generation,:sha,:representation,:key,:nonce,:issued,:expires)"
                ),
                {
                    "id": record.id,
                    "p": project,
                    "account": context.account_id,
                    "actor": context.actor_subject_id,
                    "file": file,
                    "capture": capture,
                    "object": context.object_id,
                    "generation": context.generation,
                    "sha": context.sha256,
                    "representation": context.representation,
                    "key": record.key_id,
                    "nonce": record.nonce_sha256,
                    "issued": record.issued_at,
                    "expires": record.expires_at,
                },
            )
            response = {
                "grant_id": str(record.id),
                "token": raw,
                "expires_at": record.expires_at.isoformat(),
                "content_path": f"/api/projects/{project}/download-grants/{record.id}/content",
            }
        return response

    def check(self, token, project, grant_id, raw, *, request_id):
        with self.auth.transaction() as connection:
            identity = self.auth.locked_identity(connection, token)
            preview = connection.execute(
                text(
                    f"SELECT capture_id FROM {self.ns}.evidence_download_grants WHERE project_id=:p AND id=:id AND account_id=:account AND actor_subject_id=:actor"
                ),
                {
                    "p": project,
                    "id": grant_id,
                    "account": identity.account_id,
                    "actor": identity.actor_subject_id,
                },
            ).first()
            if not preview:
                deny("RESOURCE_UNAVAILABLE", 404)
        with self.authorization.resources(
            token,
            project,
            "evidence.download",
            [ResourceRef(self.capture_kind, preview.capture_id)],
            request_id=request_id,
        ) as (connection, decisions):
            grant = (
                connection.execute(
                    text(
                        f"SELECT * FROM {self.ns}.evidence_download_grants WHERE project_id=:p AND id=:id FOR SHARE"
                    ),
                    {"p": project, "id": grant_id},
                )
                .mappings()
                .one_or_none()
            )
            decision = decisions[0]
            if not grant or (grant["account_id"], grant["actor_subject_id"]) != (
                decision.principal.account_id,
                decision.principal.actor_subject_id,
            ):
                deny("RESOURCE_UNAVAILABLE", 404)
            row = self._mapping(connection, project, grant["capture_id"], grant["file_id"])
            context = GrantContext(
                project,
                grant["account_id"],
                grant["actor_subject_id"],
                grant["file_id"],
                grant["capture_id"],
                row["id"],
                row["generation"],
                row["sha256"],
                row["representation"],
            )
            saved = GrantContext(
                project,
                grant["account_id"],
                grant["actor_subject_id"],
                grant["file_id"],
                grant["capture_id"],
                grant["object_id"],
                grant["generation"],
                grant["sha256"],
                grant["representation"],
            )
            record = GrantRecord(
                grant_id,
                saved,
                grant["key_id"],
                grant["nonce_sha256"],
                grant["issued_at"],
                grant["expires_at"],
            )
            verify_grant(
                record,
                raw,
                keys=self.keys,
                now=connection.execute(text("SELECT clock_timestamp()")).scalar_one(),
                current_context=context,
                revoked=grant["revoked_at"] is not None,
            )
        return row

    @contextmanager
    def verified_content(self, token, project, grant_id, raw, *, request_id, range_header=None):
        row = self.check(token, project, grant_id, raw, request_id=request_id)
        expectation = ContentExpectation(row["sha256"], row["byte_length"], row["media_type"])
        locator = ObjectLocator(project, row["id"], row["generation"])
        with self._read_verified(row, locator, expectation) as received:
            self.check(token, project, grant_id, raw, request_id=request_id)
            start, end, partial = single_range(range_header, received.byte_length)
            headers = {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": 'attachment; filename="evidence.bin"',
                "Content-Type": expectation.media_type,
                "Accept-Ranges": "bytes",
                "Content-Length": str(end - start + 1),
            }
            if partial:
                headers["Content-Range"] = f"bytes {start}-{end}/{received.byte_length}"

            def chunks():
                with received.path.open("rb") as stream:
                    stream.seek(start)
                    remaining = end - start + 1
                    while remaining:
                        self.check(token, project, grant_id, raw, request_id=request_id)
                        chunk = stream.read(min(remaining, CHUNK_BYTES))
                        if not chunk:
                            raise StorageFault("STORAGE_OBJECT_MISSING")
                        remaining -= len(chunk)
                        yield chunk

            yield (206 if partial else 200), headers, chunks()

    @contextmanager
    def _read_verified(self, row, locator, expectation):
        try:
            with self.store.read_verified(
                locator, expectation, version_id=row["object_version_id"]
            ) as received:
                yield received
        except StorageFault as error:
            record_integrity_fault(
                self.auth.engine,
                schema=self.schema,
                object_id=row["id"],
                project_id=row["project_id"],
                code=error.code,
            )
            raise
