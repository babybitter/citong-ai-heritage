from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import text

from citong.modules.authorization.models import ResourceFacts, ResourceRef
from citong.modules.identity.authentication import AuthError

PROFESSIONAL_ACTIONS = ("review.accept", "review.decide", "review.evidence.request")


def eligibility(
    service,
    connection,
    project,
    account,
    scope,
    authors,
    review_id,
    *,
    assignment_grant_id,
    locked_accounts,
):
    if account not in locked_accounts:
        raise AuthError("REVIEW_ASSIGNMENT_CHANGED", 409)
    auth = service.authorization
    principal = auth._principal(connection, account)
    context = auth._project(connection, principal, project)
    inputs = auth._lock_inputs(connection, principal, context)
    excluded = frozenset(UUID(str(v)) for v in authors)
    facts = ResourceFacts(
        ResourceRef("expert_review", review_id),
        project,
        1,
        frozenset(PROFESSIONAL_ACTIONS),
        "metadata",
        professional_scope=scope,
        assignment_grant_id=assignment_grant_id,
        authors_complete=bool(excluded),
        evidence_ready=True,
        collectors=excluded,
        submitters=excluded,
    )
    decisions = [
        auth._evaluate(
            principal,
            context,
            facts,
            action,
            inputs,
            connection.execute(text("SELECT clock_timestamp()")).scalar_one(),
        )
        for action in PROFESSIONAL_ACTIONS
    ]
    return principal, context, decisions


def dispatch(
    service, connection, decision, identity, kind, target, command, authors, *, locked_accounts
):
    auth = service.authorization
    if command.expert_account_id not in locked_accounts:
        raise AuthError("REVIEW_ASSIGNMENT_CHANGED", 409)
    principal = auth._principal(connection, command.expert_account_id)
    project = auth._project(connection, principal, decision.project.id)
    now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
    if not now < command.valid_until <= now + timedelta(days=7):
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    values = []
    for grant_kind, resource_kind, resource_id, actions in (
        ("assignment", "expert_review", identity, list(PROFESSIONAL_ACTIONS)),
        ("access_scope", "expert_review", identity, ["review.read", "review.dispute"]),
        (
            "assignment",
            "inspection" if kind == "inspection" else "condition_scope",
            target,
            ["review.evidence.request"] if kind == "inspection" else ["review.decide"],
        ),
    ):
        grant = uuid4()
        values.append(grant)
        service.insert(
            connection,
            "resource_authorizations",
            {
                "id": grant,
                "project_id": project.id,
                "kind": grant_kind,
                "membership_id": project.membership_id,
                "account_id": principal.account_id,
                "resource_type": resource_kind,
                "resource_id": resource_id,
                "verification_status": "verified",
                "allowed_actions": actions,
                "data_classes": ["metadata"],
                "allowed_purposes": [],
                "proof_reference": f"expert-review:{identity}; explicit manager dispatch",
                "verified_by_account_id": decision.principal.account_id,
                "valid_from": now,
                "valid_until": command.valid_until,
            },
        )
    eligibility(
        service,
        connection,
        project.id,
        principal.account_id,
        command.professional_scope,
        authors,
        identity,
        assignment_grant_id=values[0],
        locked_accounts=locked_accounts,
    )
    return {
        "expert_account_id": principal.account_id,
        "expert_actor_id": principal.actor_subject_id,
        "expert_membership_id": project.membership_id,
        "professional_scope": command.professional_scope,
        "review_assignment_id": values[0],
        "review_access_id": values[1],
        "consumption_assignment_id": values[2],
        "valid_from": now,
        "valid_until": command.valid_until,
    }


def revoke(service, connection, project, previous):
    for identity in sorted(
        (
            previous["review_assignment_id"],
            previous["review_access_id"],
            previous["consumption_assignment_id"],
        ),
        key=str,
    ):
        connection.execute(
            text(
                f"UPDATE {service.ns}.resource_authorizations SET revoked_at=clock_timestamp() WHERE project_id=:p AND id=:id AND revoked_at IS NULL"
            ),
            {"p": project, "id": identity},
        )
