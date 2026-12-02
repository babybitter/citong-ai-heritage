"""Unified synchronous guard. All authoritative locks live through the caller's SQL operation.

Resource adapters are server registration, not HTTP input. No domain adapter is
registered by default: an unimplemented business module fails closed. Bulk scope
checks finish before any operation. Background jobs use a separately authenticated
service credential and the initiator's CURRENT membership, never a browser token.
"""

import base64
import hmac
import json
from contextlib import contextmanager
from uuid import UUID, uuid4

from sqlalchemy import text

from citong.modules.authorization.models import (
    AuditReadScope,
    AuthorizedCommand,
    AuthorizedResource,
    CommandLookup,
    CommandScope,
    Principal,
    ProjectContext,
    ResourceRef,
)
from citong.modules.authorization.policy import POLICY_VERSION, RULES, deny, get_rule, role_allowed
from citong.modules.identity.authentication import AuthError, digest_token


class Authorization:
    def __init__(self, authentication, *, adapters=None, command_policies=None):
        self.auth = authentication
        self.ns = authentication.ns
        self.adapters = dict(adapters or {})
        self.command_policies = dict(command_policies or {})

    def _principal(self, connection, account_id):
        row = (
            connection.execute(
                text(
                    f"SELECT a.id AS account_id,a.actor_subject_id,s.subject_kind,s.identity_state "
                    f"FROM {self.ns}.accounts a JOIN {self.ns}.actor_subjects s ON s.id=a.actor_subject_id "
                    "WHERE a.id=:id AND a.status='active' AND s.status='active'"
                ),
                {"id": account_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            deny("AUTH_SESSION_INVALID", 401)
        return Principal(**row)

    def _project(self, connection, principal, project_id):
        # Read-only discovery obtains the immutable organization ID; lock in one order.
        organization_id = connection.execute(
            text(f"SELECT organization_id FROM {self.ns}.projects WHERE id=:id"),
            {"id": project_id},
        ).scalar_one_or_none()
        if organization_id is None:
            deny("RESOURCE_UNAVAILABLE", 404)
        organization = connection.execute(
            text(f"SELECT status FROM {self.ns}.organizations WHERE id=:id FOR SHARE"),
            {"id": organization_id},
        ).scalar_one()
        project = (
            connection.execute(
                text(f"SELECT id,name,status FROM {self.ns}.projects WHERE id=:id FOR SHARE"),
                {"id": project_id},
            )
            .mappings()
            .one()
        )
        member = (
            connection.execute(
                text(
                    f"SELECT m.id,m.status,m.authorization_version,v.role_codes,v.explicit_actions,"
                    f"v.policy_version FROM {self.ns}.project_memberships m "
                    f"JOIN {self.ns}.membership_authorization_versions v ON "
                    "(v.project_id,v.membership_id,v.version)=(m.project_id,m.id,m.authorization_version) "
                    "WHERE m.project_id=:project AND m.account_id=:account FOR SHARE OF m"
                ),
                {"project": project_id, "account": principal.account_id},
            )
            .mappings()
            .one_or_none()
        )
        if (
            organization != "active"
            or project["status"] != "active"
            or not member
            or member["status"] != "active"
        ):
            deny("RESOURCE_UNAVAILABLE", 404)
        if member["policy_version"] != "T005-v1":
            deny("AUTHORIZATION_POLICY_UNAVAILABLE", 503)
        return ProjectContext(
            project["id"],
            project["name"],
            member["id"],
            member["authorization_version"],
            frozenset(member["role_codes"]),
            frozenset(member["explicit_actions"]),
            member["policy_version"],
        )

    def _lock_inputs(self, connection, principal, project):
        qualifications = (
            connection.execute(
                text(
                    f"SELECT * FROM {self.ns}.professional_qualifications WHERE actor_subject_id=:actor ORDER BY id FOR SHARE"
                ),
                {"actor": principal.actor_subject_id},
            )
            .mappings()
            .all()
        )
        appointments = (
            connection.execute(
                text(
                    f"SELECT * FROM {self.ns}.project_appointments WHERE project_id=:project AND actor_subject_id=:actor ORDER BY id FOR SHARE"
                ),
                {"project": project.id, "actor": principal.actor_subject_id},
            )
            .mappings()
            .all()
        )
        grants = (
            connection.execute(
                text(
                    f"SELECT * FROM {self.ns}.resource_authorizations WHERE project_id=:project "
                    "AND (membership_id=:member OR kind='data_use') ORDER BY id FOR SHARE"
                ),
                {"project": project.id, "member": project.membership_id},
            )
            .mappings()
            .all()
        )
        return qualifications, appointments, grants

    @staticmethod
    def _valid(record, now):
        return (
            record["verification_status"] == "verified"
            and record["revoked_at"] is None
            and record["valid_from"] <= now < record["valid_until"]
        )

    def _evaluate(self, principal, project, facts, action, inputs, now):
        rule = get_rule(action)
        if facts.project_id != project.id:
            deny("RESOURCE_UNAVAILABLE", 404)
        if facts.classification not in {"metadata", "redacted", "restricted"}:
            deny("AUTHORIZATION_CONTEXT_UNAVAILABLE", 503)
        if action not in facts.allowed_actions:
            deny("AUTH_FORBIDDEN", 403)
        if not role_allowed(rule, project):
            deny()
        if facts.classification == "restricted" and not project.roles.intersection(
            {"PROJECT_MANAGER", "INSPECTOR", "EXPERT"}
        ):
            deny()
        if action == "followup.close.administrative" and facts.professional_required:
            deny()
        if rule.require_evidence and not facts.evidence_ready:
            deny()
        if rule.require_review and (not facts.review_ready or not facts.reviewers):
            deny()
        if rule.exclude:
            excluded = set().union(*(getattr(facts, field) for field in rule.exclude))
            if not facts.authors_complete or not excluded or principal.actor_subject_id in excluded:
                deny()
        qualifications, appointments, grants = inputs
        records = []
        if rule.professional:
            if (
                principal.subject_kind != "person"
                or principal.identity_state != "verified"
                or not facts.professional_scope
            ):
                deny()
            usable = {
                q["id"]: q
                for q in qualifications
                if self._valid(q, now) and facts.professional_scope in q["scope_codes"]
            }
            appointment = next(
                (
                    a
                    for a in appointments
                    if self._valid(a, now)
                    and a["qualification_id"] in usable
                    and facts.professional_scope in a["scope_codes"]
                    and action in a["allowed_actions"]
                ),
                None,
            )
            if appointment is None:
                deny()
            records.extend((appointment["id"], appointment["qualification_id"]))

        def require(kind, purpose=None):
            record = next(
                (
                    g
                    for g in grants
                    if g["kind"] == kind
                    and self._valid(g, now)
                    and action in g["allowed_actions"]
                    and facts.classification in g["data_classes"]
                    and (
                        (g["resource_type"] == facts.ref.kind and g["resource_id"] == facts.ref.id)
                        or (g["resource_type"] == "project" and g["resource_id"] == project.id)
                    )
                    and (purpose is None or purpose in g["allowed_purposes"])
                ),
                None,
            )
            if record is None:
                deny()
            records.append(record["id"])

        if rule.assignment:
            require("assignment")
        if rule.access_scope or facts.classification == "restricted":
            require("access_scope")
        if rule.purpose or facts.classification != "metadata":
            require("data_use", rule.purpose or "review")
        return AuthorizedResource(facts, action, project, principal, now, tuple(records))

    def _adapter(self, kind):
        adapter = self.adapters.get(kind)
        if adapter is None:
            deny("AUTHORIZATION_RESOURCE_UNAVAILABLE", 503)
        return adapter

    def _facts(self, connection, refs, project_id, *, lock):
        result = []
        for ref in sorted(refs, key=lambda item: (item.kind, str(item.id))):
            facts = self._adapter(ref.kind).resolve(connection, ref.id, lock=lock)
            if facts is None or facts.project_id != project_id or facts.ref != ref:
                deny("RESOURCE_UNAVAILABLE", 404)
            result.append(facts)
        return result

    def _event(
        self,
        connection,
        request_id,
        account,
        project,
        action,
        outcome,
        reason,
        *,
        resource=None,
        service=None,
        decisions=(),
    ):
        context = [
            {
                "resource_id": str(d.resource.ref.id),
                "resource_type": d.resource.ref.kind,
                "resource_version": str(d.resource.version),
                "membership_id": str(d.project.membership_id),
                "authorization_version": str(d.project.authorization_version),
                "policy_version": d.project.policy_version,
                "capability_policy_version": POLICY_VERSION,
                "input_record_ids": list(map(str, d.input_record_ids)),
                "evaluated_at": d.evaluated_at.isoformat(),
            }
            for d in decisions
        ]
        connection.execute(
            text(
                f"INSERT INTO {self.ns}.authorization_events (request_id,actor_account_id,service_account_id,project_id,action,outcome,reason_code,resource_id,decision_context) "
                "VALUES (:request,:actor,:service,:project,:action,:outcome,:reason,:resource,CAST(:context AS jsonb))"
            ),
            {
                "request": request_id,
                "actor": account,
                "service": service,
                "project": project,
                "action": action if action in RULES or action == "audit.read" else "unregistered",
                "outcome": outcome,
                "reason": reason,
                "resource": resource,
                "context": json.dumps(context),
            },
        )

    @contextmanager
    def resources(
        self, token, project_id, action, refs, *, expected_versions=None, request_id=None
    ):
        """Yield only after ALL resources are authorized; caller performs SQL in this transaction.

        Do not perform network/model IO inside this scope. Keep the connection private.
        Absence of expected_versions forbids a state-changing adapter action.
        """
        request_id = request_id or uuid4()
        account = None
        try:
            get_rule(action)
            if not refs or len(refs) > 100 or len(set(refs)) != len(refs):
                deny("REQUEST_VALIDATION_FAILED", 422)
            with self.auth.transaction() as connection:
                identity = self.auth.locked_identity(connection, token)
                account = identity.account_id
                principal = self._principal(connection, account)
                previews = self._facts(connection, refs, project_id, lock=False)
                project = self._project(connection, principal, project_id)
                inputs = self._lock_inputs(connection, principal, project)
                facts = self._facts(connection, refs, project_id, lock=True)
                now = self.auth.recheck_locked_identity(connection, identity)
                if [(f.ref, f.version) for f in facts] != [(f.ref, f.version) for f in previews]:
                    deny("RESOURCE_VERSION_CONFLICT", 409)
                if expected_versions is not None and any(
                    expected_versions.get(f.ref) != f.version for f in facts
                ):
                    deny("RESOURCE_VERSION_CONFLICT", 409)
                if expected_versions is None and action not in READ_ACTIONS:
                    deny("RESOURCE_VERSION_REQUIRED", 409)
                decisions = tuple(
                    self._evaluate(principal, project, f, action, inputs, now) for f in facts
                )
                self._event(
                    connection,
                    request_id,
                    account,
                    project_id,
                    action,
                    "allow",
                    "ALLOWED",
                    decisions=decisions,
                )
                yield connection, decisions
                if action in READ_ACTIONS:
                    # Read handlers can acquire precise file/grant locks after
                    # this boundary yields. Recheck after their last wait before
                    # any metadata/bytes are returned or this transaction commits.
                    # Mutating rules keep their original transition semantics.
                    current_inputs = self._lock_inputs(connection, principal, project)
                    current_facts = self._facts(connection, refs, project_id, lock=True)
                    current_time = self.auth.recheck_locked_identity(connection, identity)
                    for current_fact in current_facts:
                        self._evaluate(
                            principal, project, current_fact, action, current_inputs, current_time
                        )
        except AuthError as error:
            # Persist a value-free denial AFTER the failed business transaction rolls back.
            with self.auth.transaction() as connection:
                self._event(connection, request_id, account, None, action, "deny", error.code)
            raise

    @contextmanager
    def audit_read_scope(self, token, project_id, *, request_id=None):
        """T005 M: project governance; E: own stable-person responsibility only.

        This metadata reader is NOT a resource command or an export capability.
        A query must apply own_subject_id BEFORE LIMIT on the SAME connection.
        No scope or actor value supplied by HTTP can widen this result.
        """
        request_id = request_id or uuid4()
        account = None
        try:
            with self.auth.transaction() as connection:
                identity = self.auth.locked_identity(connection, token)
                account = identity.account_id
                principal = self._principal(connection, account)
                project = self._project(connection, principal, project_id)
                _, _, grants = self._lock_inputs(connection, principal, project)
                now = self.auth.recheck_locked_identity(connection, identity)
                if (
                    principal.subject_kind != "person"
                    or "audit.read" not in project.explicit_actions
                    or not project.roles.intersection({"PROJECT_MANAGER", "EXPERT"})
                ):
                    deny()
                grant = next(
                    (
                        g
                        for g in grants
                        if g["kind"] == "access_scope"
                        and self._valid(g, now)
                        and "audit.read" in g["allowed_actions"]
                        and "metadata" in g["data_classes"]
                        and g["resource_type"] == "project"
                        and g["resource_id"] == project.id
                    ),
                    None,
                )
                if grant is None:
                    deny()
                scope = AuditReadScope(
                    project,
                    principal,
                    None if "PROJECT_MANAGER" in project.roles else principal.actor_subject_id,
                    now,
                    (grant["id"],),
                )
                self._event(
                    connection, request_id, account, project.id, "audit.read", "allow", "ALLOWED"
                )
                yield connection, scope
                # A slow audit SELECT may outlive a short grant/session even though
                # its rows cannot be revoked while these locks are held.
                completed_at = self.auth.recheck_locked_identity(connection, identity)
                if not self._valid(grant, completed_at):
                    deny()
        except AuthError as error:
            with self.auth.transaction() as connection:
                self._event(connection, request_id, account, None, "audit.read", "deny", error.code)
            raise

    @contextmanager
    def command(self, token, project_id, policy_id, target, request, *, request_id=None):
        """Current capture-context authorization around a private operation lookup.

        No allowed_actions/state checks are skipped. An upload intent's old CAS
        version belongs to the caller's NEW branch, not the authority resource.
        Completed/withdrawn tasks that no longer allow capture remain denied.
        Policies are server registration only; no policy is enabled by default.
        """
        request_id = request_id or uuid4()
        account, action = None, "unregistered"
        try:
            policy = self.command_policies.get(policy_id)
            # Only the original capture operation is in this first, narrow seam.
            if policy is None or policy.action != "capture.execute":
                deny("AUTHORIZATION_ACTION_UNAVAILABLE", 503)
            action = policy.action
            if (
                not isinstance(target, ResourceRef)
                or not isinstance(target.id, UUID)
                or not isinstance(target.kind, str)
                or not 1 <= len(target.kind) <= 64
            ):
                deny("REQUEST_VALIDATION_FAILED", 422)
            with self.auth.transaction() as connection:
                identity = self.auth.locked_identity(connection, token)
                account = identity.account_id
                principal = self._principal(connection, account)
                project = self._project(connection, principal, project_id)
                inputs = self._lock_inputs(connection, principal, project)
                scope = CommandScope(
                    project.id, account, principal.actor_subject_id, action, target
                )
                lookup = policy.lock_scope_and_lookup(connection, scope, request)
                if (
                    not isinstance(lookup, CommandLookup)
                    or lookup.scope != scope
                    or lookup.state
                    not in {"new", "in_progress", "succeeded", "rejected", "expired"}
                    or (lookup.operation_id is None) != (lookup.state == "new")
                    or (
                        lookup.operation_id is not None
                        and not isinstance(lookup.operation_id, UUID)
                    )
                    or not isinstance(lookup.authority_refs, tuple)
                    or not 1 <= len(lookup.authority_refs) <= 100
                    or not all(isinstance(ref, ResourceRef) for ref in lookup.authority_refs)
                    or len(set(lookup.authority_refs)) != len(lookup.authority_refs)
                ):
                    deny("AUTHORIZATION_CONTEXT_UNAVAILABLE", 503)
                facts = self._facts(connection, lookup.authority_refs, project.id, lock=True)
                now = self.auth.recheck_locked_identity(connection, identity)
                decisions = tuple(
                    self._evaluate(principal, project, fact, action, inputs, now) for fact in facts
                )
                if lookup.state != "new":
                    policy.check_result_visibility(connection, lookup, decisions)
                    # A result reader may itself wait on additional authoritative locks.
                    now = self.auth.recheck_locked_identity(connection, identity)
                    decisions = tuple(
                        self._evaluate(principal, project, fact, action, inputs, now)
                        for fact in facts
                    )
                self._event(
                    connection,
                    request_id,
                    account,
                    project_id,
                    action,
                    "allow",
                    "ALLOWED",
                    decisions=decisions,
                )
                boundary_open = True

                def recheck():
                    # Only callable inside this already locked transaction. A
                    # domain reader may wait for extra intent/asset/privacy locks;
                    # all current task rules and time-bound inputs are rerun AFTER
                    # that final wait, not just the session's timestamp.
                    if not boundary_open or connection.closed or not connection.in_transaction():
                        deny("AUTHORIZATION_CONTEXT_UNAVAILABLE", 503)
                    current_inputs = self._lock_inputs(connection, principal, project)
                    current_facts = self._facts(
                        connection, lookup.authority_refs, project.id, lock=True
                    )
                    current_time = self.auth.recheck_locked_identity(connection, identity)
                    return tuple(
                        self._evaluate(
                            principal, project, fact, action, current_inputs, current_time
                        )
                        for fact in current_facts
                    )

                try:
                    yield connection, AuthorizedCommand(lookup, decisions, recheck)
                finally:
                    boundary_open = False
        except AuthError as error:
            with self.auth.transaction() as connection:
                self._event(connection, request_id, account, None, action, "deny", error.code)
            raise

    @contextmanager
    def job_resources(
        self,
        service_token,
        initiator_account_id,
        project_id,
        action,
        refs,
        *,
        expected_versions,
        request_id=None,
    ):
        """Database-backed service credential + current initiator authority, never impersonation.

        No HTTP worker endpoint exists. Job adapters call this at execution and again
        before publishing results. Human sign-off actions are always rejected.
        """
        request_id = request_id or uuid4()
        service_id = None
        account = None
        try:
            rule = get_rule(action)
            if (
                rule.professional
                or action.endswith(".publish")
                or action.startswith("followup.close")
            ):
                deny("AUTH_FORBIDDEN", 403)
            if not refs or len(refs) > 100 or len(set(refs)) != len(refs):
                deny("REQUEST_VALIDATION_FAILED", 422)
            hashed = digest_token(service_token)
            with self.auth.transaction() as connection:
                credential = (
                    connection.execute(
                        text(
                            f"SELECT account_id FROM {self.ns}.service_credentials WHERE token_digest=:digest"
                        ),
                        {"digest": hashed},
                    )
                    .mappings()
                    .one_or_none()
                )
                if credential is None:
                    deny("AUTH_SERVICE_INVALID", 401)
                service_id = credential["account_id"]
                self.auth.lock_accounts(connection, [initiator_account_id, service_id])
                credential = (
                    connection.execute(
                        text(
                            f"SELECT * FROM {self.ns}.service_credentials WHERE token_digest=:digest FOR SHARE"
                        ),
                        {"digest": hashed},
                    )
                    .mappings()
                    .one()
                )
                principal = self._principal(connection, initiator_account_id)
                service_principal = self._principal(connection, service_id)
                account = principal.account_id
                if (
                    service_principal.subject_kind != "service"
                    or principal.subject_kind != "person"
                ):
                    deny("AUTH_SERVICE_INVALID", 401)
                previews = self._facts(connection, refs, project_id, lock=False)
                project = self._project(connection, principal, project_id)
                service_project = self._project(connection, service_principal, project_id)
                inputs = self._lock_inputs(connection, principal, project)
                service_grants = self._lock_inputs(connection, service_principal, service_project)[
                    2
                ]
                facts = self._facts(connection, refs, project_id, lock=True)
                now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
                if (
                    credential["revoked_at"] is not None
                    or not credential["valid_from"] <= now < credential["valid_until"]
                ):
                    deny("AUTH_SERVICE_INVALID", 401)
                if [(f.ref, f.version) for f in facts] != [
                    (f.ref, f.version) for f in previews
                ] or any(expected_versions.get(f.ref) != f.version for f in facts):
                    deny("RESOURCE_VERSION_CONFLICT", 409)
                decisions = tuple(
                    self._evaluate(principal, project, f, action, inputs, now) for f in facts
                )
                for fact in facts:
                    if not any(
                        g["kind"] == "service_scope"
                        and self._valid(g, now)
                        and action in g["allowed_actions"]
                        and fact.classification in g["data_classes"]
                        and (
                            (
                                g["resource_type"] == fact.ref.kind
                                and g["resource_id"] == fact.ref.id
                            )
                            or (g["resource_type"] == "project" and g["resource_id"] == project_id)
                        )
                        for g in service_grants
                    ):
                        deny()
                self._event(
                    connection,
                    request_id,
                    account,
                    project_id,
                    action,
                    "allow",
                    "ALLOWED",
                    service=service_id,
                    decisions=decisions,
                )
                yield connection, decisions
        except AuthError as error:
            with self.auth.transaction() as connection:
                self._event(
                    connection,
                    request_id,
                    account,
                    None,
                    action,
                    "deny",
                    error.code,
                    service=service_id,
                )
            raise

    def visible_resources(self, token, project_id, action, kind, *, limit=50):
        """Filter before pagination/count; adapters expose IDs, never unfiltered payloads.

        Foundation implementation scans scoped IDs in one short transaction. Future
        indexed SQL pushdown must preserve this exact predicate, not paginate first.
        """
        if action not in READ_ACTIONS or not 1 <= limit <= 100:
            deny("REQUEST_VALIDATION_FAILED", 422)
        with self.auth.transaction() as connection:
            identity = self.auth.locked_identity(connection, token)
            principal = self._principal(connection, identity.account_id)
            project = self._project(connection, principal, project_id)
            inputs = self._lock_inputs(connection, principal, project)
            adapter = self._adapter(kind)
            candidates = []
            for resource_id in sorted(adapter.list_ids(connection, project_id), key=str):
                facts = adapter.resolve(connection, resource_id, lock=True)
                if facts is None or facts.project_id != project_id:
                    continue
                if facts.ref.kind != kind or facts.ref.id != resource_id:
                    deny("AUTHORIZATION_CONTEXT_UNAVAILABLE", 503)
                candidates.append(facts)
            # Later resource locks can outlive an earlier permission. Evaluate the
            # entire locked candidate set at ONE final time, then paginate. Even
            # an empty set must revalidate the session after adapter/list waits.
            now = self.auth.recheck_locked_identity(connection, identity)
            results = []
            for facts in candidates:
                try:
                    decision = self._evaluate(principal, project, facts, action, inputs, now)
                except AuthError as error:
                    if error.status in {403, 404}:
                        continue
                    raise
                results.append(decision)
                if len(results) >= limit:
                    break
            return tuple(results)

    def projects(self, token, *, limit=50, cursor=None):
        with self.auth.transaction() as connection:
            identity = self.auth.locked_identity(connection, token)
            after = self._decode_cursor(cursor, identity.account_id) if cursor else UUID(int=0)
            rows = (
                connection.execute(
                    text(
                        f"SELECT p.id,p.name FROM {self.ns}.project_memberships m "
                        f"JOIN {self.ns}.projects p ON p.id=m.project_id "
                        f"JOIN {self.ns}.organizations o ON o.id=p.organization_id "
                        "WHERE m.account_id=:account AND m.status='active' AND p.status='active' "
                        "AND o.status='active' AND p.id>:after ORDER BY p.id LIMIT :limit"
                    ),
                    {"account": identity.account_id, "after": after, "limit": limit + 1},
                )
                .mappings()
                .all()
            )
            now = self.auth.recheck_locked_identity(connection, identity)
            return {
                "items": [{"id": str(row["id"]), "name": row["name"]} for row in rows[:limit]],
                "next_cursor": self._encode_cursor(rows[limit - 1]["id"], identity.account_id)
                if len(rows) > limit
                else None,
                "evaluated_at": now.isoformat(),
            }

    def capabilities(self, token, project_id):
        with self.auth.transaction() as connection:
            identity = self.auth.locked_identity(connection, token)
            principal = self._principal(connection, identity.account_id)
            project = self._project(connection, principal, project_id)
            now = self.auth.recheck_locked_identity(connection, identity)
            roles = project.roles
            keys = []
            if roles & {"PROJECT_MANAGER", "INSPECTOR", "EXPERT", "VIEWER"}:
                keys.extend(("home", "assets", "inspections", "issues", "followups", "reports"))
            if "EXPERT" in roles:
                keys.append("reviews")
            if roles & {"PROJECT_MANAGER", "EXPERT"}:
                keys.extend(("sop", "models"))
            elif "sop.draft" in project.explicit_actions and roles & {
                "INSPECTOR",
                "KNOWLEDGE_MANAGER",
            }:
                keys.append("sop")
            if "KNOWLEDGE_MANAGER" in roles or roles & {"PROJECT_MANAGER", "EXPERT"}:
                keys.append("knowledge")
            if "PROJECT_MANAGER" in roles:
                keys.extend(("members", "config"))
            return {
                "project": {"id": str(project.id), "name": project.name},
                "authorization_version": str(project.authorization_version),
                "policy_version": project.policy_version,
                "capability_policy_version": POLICY_VERSION,
                "evaluated_at": now.isoformat(),
                "navigation_keys": keys,
                "allowed_project_actions": ["project.read"],
                "resource_action_evaluation": "required",
            }

    def _encode_cursor(self, after, account):
        value = str(account) + ":" + str(after)
        signature = hmac.digest(
            self.auth.rate_key, b"citong-project-cursor-v1\0" + value.encode(), "sha256"
        ).hex()
        return base64.urlsafe_b64encode((value + ":" + signature).encode()).decode()

    def _decode_cursor(self, cursor, account):
        try:
            owner, after, _signature = (
                base64.b64decode(cursor, altchars=b"-_", validate=True).decode().split(":")
            )
            expected = self._encode_cursor(UUID(after), account)
            if owner != str(account) or not hmac.compare_digest(cursor, expected):
                raise ValueError
            return UUID(after)
        except (ValueError, UnicodeError):
            deny("REQUEST_VALIDATION_FAILED", 422)


READ_ACTIONS = frozenset(
    {
        "asset.read",
        "task.read",
        "evidence.read",
        "evidence.redacted.read",
        "evidence.history.read",
        "evidence.download",
        "evidence.export",
        "suggestion.read",
        "knowledge.search",
        "report.draft.read",
        "report.published.read",
        "statistics.read",
        "notification.read",
    }
)
