import base64
import hmac
from dataclasses import asdict
from uuid import UUID, uuid4, uuid5

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from citong.infrastructure.database import TEST_SCHEMA
from citong.modules.assets.commands import AssetOperation, CreateAsset, ImportAssets, canonical
from citong.modules.assets.contexts import AssetCollectionAdapter, check_confirmation
from citong.modules.assets.operations import AssetCommandPolicy
from citong.modules.assets.repository import get_asset_revision
from citong.modules.assets.writes import apply_revision, current
from citong.modules.audit.models import AuthorizationReferences, BusinessEvent, ChangeSummary
from citong.modules.audit.repository import append_business_event
from citong.modules.authorization.models import ResourceRef
from citong.modules.authorization.policy import get_rule, role_allowed
from citong.modules.identity.authentication import AuthError

ROW_ERRORS = {
    "ASSET_CODE_CONFLICT": ["code"],
    "ASSET_PARENT_INVALID": ["parent_id"],
    "ASSET_ANCESTOR_INACTIVE": ["parent_id"],
    "RESOURCE_VERSION_CONFLICT": ["parent_version"],
    "RESOURCE_UNAVAILABLE": ["parent_id", "place_id"],
    "REQUEST_VALIDATION_FAILED": ["request"],
    "ASSET_ACTIVATION_UNAVAILABLE": ["status"],
    "ASSET_CONFIRMATION_INVALID": ["status"],
}
PUBLIC_FIELDS = frozenset(CreateAsset.model_fields)


def public(asset):
    result = asdict(asset)
    for key, value in result.items():
        if isinstance(value, UUID):
            result[key] = str(value)
    for key in ("version", "parent_version", "changed_by_authorization_version"):
        if result[key] is not None:
            result[key] = str(result[key])
    result["changed_at"] = asset.changed_at.isoformat()
    return result


class AssetService:
    def __init__(self, authorization, *, activation_reader=None, fixture_source=False):
        self.authorization = authorization
        self.auth = authorization.auth
        self.ns = authorization.ns
        self.schema = self.auth.settings.auth_schema
        if fixture_source and (
            self.auth.settings.app_env != "test" or not TEST_SCHEMA.fullmatch(self.schema)
        ):
            raise ValueError("asset_fixture_requires_owned_test_schema")
        self.new_source_kind = "design_fixture" if fixture_source else "user_provided"
        self.activation_reader = activation_reader
        self.policy = AssetCommandPolicy(self.auth)
        authorization.adapters["asset_collection"] = AssetCollectionAdapter(self.schema)
        authorization.command_policies["asset-v1"] = self.policy

    def _cursor(self, after, context):
        body = canonical({"after": str(after), **context})
        sig = hmac.digest(self.auth.rate_key, b"citong-asset-page-v1\0" + body, "sha256")
        return base64.urlsafe_b64encode(str(after).encode() + b"." + sig).decode()

    def _after(self, cursor, context, *, history=False):
        if cursor is None:
            return 0 if history else UUID(int=0)
        try:
            raw = base64.b64decode(cursor, altchars=b"-_", validate=True)
            value = raw[:-33].decode()
            after = int(value) if history else UUID(value)
            if (
                raw[-33:-32] != b"."
                or (history and (str(after) != value or after < 1))
                or not hmac.compare_digest(cursor, self._cursor(after, context))
            ):
                raise ValueError
            return after
        except (ValueError, TypeError, UnicodeError):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422) from None

    def page(
        self,
        token,
        project,
        *,
        limit=50,
        cursor=None,
        kind=None,
        status=None,
        parent_id=None,
        asset_id=None,
        request_id=None,
    ):
        if (
            type(limit) is not int
            or not 1 <= limit <= 100
            or kind not in {None, "site", "building", "component", "point"}
            or status not in {None, "draft", "active", "inactive", "archived"}
        ):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        ref = ResourceRef("asset_collection", project)
        with self.authorization.resources(
            token, project, "asset.read", (ref,), request_id=request_id
        ) as (connection, decisions):
            decision = decisions[0]
            context = {
                "project": str(project),
                "account": str(decision.principal.account_id),
                "kind": kind,
                "status": status,
                "parent": str(parent_id) if parent_id else None,
                "asset": str(asset_id) if asset_id else None,
            }
            after = self._after(cursor, context, history=asset_id is not None)
            values = {"project": project, "after": after, "limit": limit + 1}
            if asset_id:
                current(connection, self, project, asset_id)
                values["asset"] = asset_id
                rows = connection.execute(
                    text(
                        f"SELECT asset_id,version FROM {self.ns}.heritage_asset_versions WHERE project_id=:project AND asset_id=:asset AND version>:after ORDER BY version LIMIT :limit"
                    ),
                    values,
                ).all()
            else:
                if parent_id:
                    current(connection, self, project, parent_id)
                clauses = ["project_id=:project", "id>:after"]
                for name, value in (("kind", kind), ("status", status), ("parent_id", parent_id)):
                    if value is not None:
                        clauses.append(name + "=:" + name)
                        values[name] = value
                rows = connection.execute(
                    text(
                        f"SELECT id,current_version FROM {self.ns}.current_heritage_assets WHERE {' AND '.join(clauses)} ORDER BY id LIMIT :limit"
                    ),
                    values,
                ).all()
            items = [
                public(
                    get_asset_revision(
                        connection,
                        schema=self.schema,
                        project_id=project,
                        asset_id=row[0],
                        version=row[1],
                    )
                )
                for row in rows[:limit]
            ]
            result = {
                "items": items,
                "next_cursor": self._cursor(rows[limit - 1][1 if asset_id else 0], context)
                if len(rows) > limit
                else None,
                "evaluated_at": connection.execute(text("SELECT clock_timestamp()"))
                .scalar_one()
                .isoformat(),
                "can_maintain": role_allowed(get_rule("asset.maintain"), decision.project),
            }
        return result

    def detail(self, token, project, asset, *, version=None, request_id=None):
        ref = ResourceRef("asset_collection", project)
        with self.authorization.resources(
            token, project, "asset.read", (ref,), request_id=request_id
        ) as (connection, _):
            item = (
                current(connection, self, project, asset)
                if version is None
                else get_asset_revision(
                    connection,
                    schema=self.schema,
                    project_id=project,
                    asset_id=asset,
                    version=version,
                )
            )
            if item is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            result = public(item)
        return result

    def _event(
        self,
        connection,
        decision,
        request,
        scope,
        operation,
        request_id,
        *,
        kind,
        object_id,
        before=None,
        after=None,
        causation=None,
        imported=False,
    ):
        event = BusinessEvent(
            event_type="idempotency.replayed" if causation else kind,
            request_id=request_id,
            correlation_id=request_id,
            project_id=decision.project.id,
            actor_subject_id=decision.principal.actor_subject_id,
            actor_account_id=decision.principal.account_id,
            actor_kind="person",
            action="asset.maintain",
            object_kind="asset_import" if imported else "asset",
            object_id=object_id,
            before_version=str(before.version) if before else None,
            after_version=str(after.version) if after else "1",
            expected_version=str(before.version) if before else None,
            operation_id=operation,
            causation_event_id=causation,
            outcome="replayed" if causation else "committed",
            reason_code="REPLAYED" if causation else "ALLOWED",
            change_summary=ChangeSummary(
                changed_fields=()
                if causation or imported
                else (
                    "state",
                    "version",
                    "name",
                    "parent",
                    "location",
                    "recapture_requirements",
                    "source_kind",
                ),
                from_state=before.status if before else None,
                to_state=after.status if after else "succeeded",
            ),
            authorization_context_refs=AuthorizationReferences(
                membership_id=decision.project.membership_id,
                authorization_version=str(decision.project.authorization_version),
                policy_version="T005-v1",
                input_record_ids=decision.input_record_ids,
            ),
            idempotency_key_digest=self.policy.digest(scope, request),
            idempotency_key_id="auth-rate-derived-v1",
            request_fingerprint=request.fingerprint,
            fingerprint_version="T045-v1",
        )
        return append_business_event(connection, event, schema=self.schema)

    def execute(self, token, project, command, key, *, asset_id=None, request_id=None):
        request = AssetOperation.build(command, key, asset_id)
        request_id = request_id or uuid4()
        target = ResourceRef("asset_collection", project)
        with self.authorization.command(
            token, project, "asset-v1", target, request, request_id=request_id
        ) as (connection, authorized):
            decision = authorized.decisions[0]
            self.policy.ready(connection)
            authorized.recheck()
            if authorized.lookup.state != "new":
                row = self.policy.operation(connection, authorized.lookup)
                if row["request_fingerprint"] != request.fingerprint:
                    raise AuthError("ASSET_IDEMPOTENCY_CONFLICT", 409)
                if row["state"] != "succeeded":
                    raise AuthError("ASSET_COMMAND_CONFIGURATION_UNAVAILABLE", 503)
                result = row["result"]
                is_import = row["command_kind"] == "import"
                old = (
                    None
                    if is_import
                    else get_asset_revision(
                        connection,
                        schema=self.schema,
                        project_id=project,
                        asset_id=UUID(result["result"]["asset_id"]),
                        version=int(result["result"]["version"]),
                    )
                )
                if not is_import and old is None:
                    raise AuthError("RESOURCE_UNAVAILABLE", 404)
                self._event(
                    connection,
                    decision,
                    request,
                    authorized.lookup.scope,
                    row["id"],
                    request_id,
                    kind="idempotency.replayed",
                    object_id=row["id"] if is_import else old.asset_id,
                    after=old,
                    causation=row["committed_event_id"],
                    imported=is_import,
                )
                authorized.recheck()
                return result
            if asset_id:
                current(connection, self, project, asset_id, lock=True)
            operation = self.policy.begin(connection, authorized, request)
            confirmations = []
            if isinstance(command, ImportAssets):
                rows = []
                for row in command.rows:
                    try:
                        with connection.begin_nested():
                            try:
                                parsed = CreateAsset.model_validate(row.data)
                            except ValidationError as error:
                                fields = sorted(
                                    {
                                        str(e["loc"][0])
                                        if e["loc"] and e["loc"][0] in PUBLIC_FIELDS
                                        else "request"
                                        for e in error.errors()
                                    }
                                )
                                rows.append(
                                    {
                                        "row_number": row.row_number,
                                        "result": None,
                                        "error": {
                                            "code": "REQUEST_VALIDATION_FAILED",
                                            "fields": fields,
                                        },
                                    }
                                )
                                continue
                            before, after, confirmation = apply_revision(
                                connection, self, decision, parsed
                            )
                            child = uuid5(operation, str(row.row_number))
                            self._event(
                                connection,
                                decision,
                                request,
                                authorized.lookup.scope,
                                child,
                                request_id,
                                kind="asset.created",
                                object_id=after.asset_id,
                                after=after,
                            )
                            rows.append(
                                {
                                    "row_number": row.row_number,
                                    "result": public(after),
                                    "error": None,
                                }
                            )
                            if confirmation:
                                confirmations.append(confirmation)
                    except AuthError as error:
                        if error.code not in ROW_ERRORS:
                            raise
                        rows.append(
                            {
                                "row_number": row.row_number,
                                "result": None,
                                "error": {"code": error.code, "fields": ROW_ERRORS[error.code]},
                            }
                        )
                    except IntegrityError as error:
                        if (
                            getattr(error.orig, "sqlstate", None) != "23505"
                            or getattr(getattr(error.orig, "diag", None), "constraint_name", None)
                            != "heritage_assets_project_id_code_key"
                        ):
                            raise
                        rows.append(
                            {
                                "row_number": row.row_number,
                                "result": None,
                                "error": {"code": "ASSET_CODE_CONFLICT", "fields": ["code"]},
                            }
                        )
                response = {
                    "operation_id": str(operation),
                    "state": "succeeded",
                    "rows": rows,
                    "succeeded_count": sum(r["error"] is None for r in rows),
                    "failed_count": sum(r["error"] is not None for r in rows),
                }
                event = self._event(
                    connection,
                    decision,
                    request,
                    authorized.lookup.scope,
                    operation,
                    request_id,
                    kind="asset.imported",
                    object_id=operation,
                    imported=True,
                )
            else:
                before, after, confirmation = apply_revision(
                    connection, self, decision, command, asset_id
                )
                if confirmation:
                    confirmations.append(confirmation)
                response = {
                    "operation_id": str(operation),
                    "state": "succeeded",
                    "result": public(after),
                }
                event = self._event(
                    connection,
                    decision,
                    request,
                    authorized.lookup.scope,
                    operation,
                    request_id,
                    kind="asset.created" if before is None else "asset.revised",
                    object_id=after.asset_id,
                    before=before,
                    after=after,
                )
            self.policy.finish(connection, operation, response, event.event_id)
            refreshed = []
            for proposal, original in confirmations:
                checked = check_confirmation(
                    self.activation_reader,
                    connection,
                    proposal,
                    connection.execute(text("SELECT clock_timestamp()")).scalar_one(),
                )
                if checked != original:
                    raise AuthError("ASSET_CONFIRMATION_INVALID", 409)
                refreshed.append(checked)
            final = authorized.recheck()[0].evaluated_at
            if any(not c.valid_from <= final < c.valid_until for c in refreshed):
                raise AuthError("ASSET_CONFIRMATION_INVALID", 409)
            return response
