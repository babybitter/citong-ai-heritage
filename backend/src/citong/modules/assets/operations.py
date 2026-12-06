import hashlib
import hmac
import json
from uuid import uuid4

from sqlalchemy import text

from citong.modules.assets.commands import AssetOperation, CreateAsset, ImportAssets, canonical
from citong.modules.authorization.models import CommandLookup, ResourceRef
from citong.modules.identity.authentication import AuthError
from citong.modules.identity.repository import _schema


class AssetCommandPolicy:
    action = "asset.maintain"

    def __init__(self, authentication):
        self.ns = _schema(authentication.settings.auth_schema)
        self.key = hmac.digest(authentication.rate_key, b"citong-asset-command-key-v1", "sha256")
        self.commitment = hmac.digest(self.key, b"citong-asset-key-material-v1", "sha256").hex()

    def digest(self, scope, request):
        value = canonical(
            {
                "project": str(scope.project_id),
                "actor": str(scope.actor_subject_id),
                "account": str(scope.account_id),
                "action": scope.action,
            }
        )
        return hmac.digest(
            self.key,
            b"citong-asset-intent-v1\0" + value + b"\0" + request.key.encode("ascii"),
            "sha256",
        ).hex()

    def lock_scope_and_lookup(self, connection, scope, request):
        if not isinstance(request, AssetOperation) or scope.target != ResourceRef(
            "asset_collection", scope.project_id
        ):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        lock = int.from_bytes(
            hashlib.sha256(b"citong-asset-project-v1" + scope.project_id.bytes).digest()[:8],
            "big",
            signed=True,
        )
        connection.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": lock})
        row = (
            connection.execute(
                text(
                    f"SELECT id,state FROM {self.ns}.asset_operations WHERE project_id=:project AND actor_subject_id=:actor AND account_id=:account AND key_digest=:digest FOR UPDATE"
                ),
                {
                    "project": scope.project_id,
                    "actor": scope.actor_subject_id,
                    "account": scope.account_id,
                    "digest": self.digest(scope, request),
                },
            )
            .mappings()
            .one_or_none()
        )
        return CommandLookup(
            scope, (scope.target,), row["id"] if row else None, row["state"] if row else "new"
        )

    def check_result_visibility(self, connection, lookup, decisions):
        self.operation(connection, lookup)

    def operation(self, connection, lookup):
        scope = lookup.scope
        row = (
            connection.execute(
                text(
                    f"SELECT * FROM {self.ns}.asset_operations WHERE id=:id AND project_id=:project AND actor_subject_id=:actor AND account_id=:account FOR UPDATE"
                ),
                {
                    "id": lookup.operation_id,
                    "project": scope.project_id,
                    "actor": scope.actor_subject_id,
                    "account": scope.account_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AuthError("RESOURCE_UNAVAILABLE", 404)
        return row

    def ready(self, connection):
        connection.execute(
            text(
                f"INSERT INTO {self.ns}.asset_command_key_identity(id,material_commitment) VALUES(true,:value) ON CONFLICT(id) DO NOTHING"
            ),
            {"value": self.commitment},
        )
        value = connection.execute(
            text(
                f"SELECT material_commitment FROM {self.ns}.asset_command_key_identity WHERE id=true FOR SHARE"
            )
        ).scalar_one()
        if not hmac.compare_digest(value, self.commitment):
            raise AuthError("ASSET_COMMAND_CONFIGURATION_UNAVAILABLE", 503)

    def begin(self, connection, authorized, request):
        scope = authorized.lookup.scope
        operation = uuid4()
        kind = (
            "create"
            if isinstance(request.command, CreateAsset)
            else "import"
            if isinstance(request.command, ImportAssets)
            else "revise"
        )
        connection.execute(
            text(
                f"INSERT INTO {self.ns}.asset_operations(id,project_id,account_id,actor_subject_id,command_kind,target_asset_id,key_digest,request_fingerprint) VALUES(:id,:project,:account,:actor,:kind,:target,:digest,:fingerprint)"
            ),
            {
                "id": operation,
                "project": scope.project_id,
                "account": scope.account_id,
                "actor": scope.actor_subject_id,
                "kind": kind,
                "target": request.target_id,
                "digest": self.digest(scope, request),
                "fingerprint": request.fingerprint,
            },
        )
        return operation

    def finish(self, connection, operation, response, event_id):
        connection.execute(
            text(
                f"UPDATE {self.ns}.asset_operations SET state='succeeded',result=CAST(:result AS jsonb),committed_event_id=:event WHERE id=:id AND state='in_progress'"
            ),
            {
                "id": operation,
                "event": event_id,
                "result": json.dumps(response, ensure_ascii=False),
            },
        )
