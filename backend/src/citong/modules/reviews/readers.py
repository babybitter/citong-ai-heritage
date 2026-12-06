from dataclasses import asdict
from uuid import UUID

from sqlalchemy import text

from citong.modules.conditions.authority import DecisionRecord
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import row
from citong.modules.observations.contexts import ReturnRecord
from citong.modules.reviews import data


class Decisions:
    def __init__(self, service):
        self.service, self.ns = service, service.ns

    def ready(self, connection, code):
        if (
            connection.execute(
                text("SELECT to_regclass(:name)"), {"name": self.ns + ".expert_reviews"}
            ).scalar_one()
            is None
        ):
            raise AuthError(code, 503)

    def rows(self, connection, project, kind, target, *, fingerprint=None):
        self.ready(
            connection,
            "CONDITION_AUTHORITY_UNAVAILABLE"
            if kind == "condition"
            else "OBSERVATION_RETURN_UNAVAILABLE",
        )
        column = "component_id" if kind == "condition" else "execution_id"
        sql = f"SELECT r.id AS review_id,r.{column},v.version,v.submitted_version,v.evidence,v.evidence_fingerprint,v.state,v.consumption_assignment_id,d.* FROM {self.ns}.expert_reviews r JOIN {self.ns}.expert_review_versions v ON (v.project_id,v.review_id,v.version)=(r.project_id,r.id,r.current_version) JOIN {self.ns}.expert_review_decisions d ON (d.project_id,d.id)=(v.project_id,v.decision_id) WHERE r.project_id=:p AND r.kind=:kind AND r.{column}=:target AND v.state=:state"
        values = {
            "p": project,
            "kind": kind,
            "target": target,
            "state": "confirmed" if kind == "condition" else "needs_evidence",
        }
        if fingerprint is not None:
            sql += " AND v.evidence_fingerprint=:fingerprint"
            values["fingerprint"] = fingerprint
        return (
            connection.execute(
                text(sql + " ORDER BY d.created_at DESC,d.id FOR SHARE OF r,v,d"), values
            )
            .mappings()
            .all()
        )

    def identities(self, connection, project, kind, target):
        try:
            self.ready(connection, "REVIEW_UNAVAILABLE")
        except AuthError:
            return ()
        column = "component_id" if kind == "condition" else "execution_id"
        values = (
            connection.execute(
                text(
                    f"SELECT DISTINCT v.expert_account_id FROM {self.ns}.expert_reviews r JOIN {self.ns}.expert_review_versions v ON (v.project_id,v.review_id,v.version)=(r.project_id,r.id,r.current_version) WHERE r.project_id=:p AND r.kind=:kind AND r.{column}=:target AND v.state=:state ORDER BY v.expert_account_id"
                ),
                {
                    "p": project,
                    "kind": kind,
                    "target": target,
                    "state": "confirmed" if kind == "condition" else "needs_evidence",
                },
            )
            .scalars()
            .all()
        )
        if len(values) > 8:
            raise AuthError("REVIEW_SCOPE_LIMIT", 422)
        return tuple(values)


class ConditionReader(Decisions):
    def signed_proposal(self, connection, project, decision, version, fingerprint):
        self.ready(connection, "CONDITION_AUTHORITY_UNAVAILABLE")
        return connection.execute(
            text(
                f"SELECT v.evidence FROM {self.ns}.expert_review_decisions d "
                f"JOIN {self.ns}.expert_review_versions v ON (v.project_id,v.review_id,v.version,v.decision_id)="
                "(d.project_id,d.review_id,d.review_version,d.id) "
                f"JOIN {self.ns}.expert_reviews r ON (r.project_id,r.id)=(d.project_id,d.review_id) "
                "WHERE d.project_id=:p AND d.id=:id AND d.review_version=:version AND r.kind='condition' "
                "AND v.state='confirmed' AND v.evidence_fingerprint=:fingerprint AND d.evidence_fingerprint=:fingerprint"
            ),
            {"p": project, "id": decision, "version": version, "fingerprint": fingerprint},
        ).scalar_one_or_none()

    def identity_accounts(self, connection, project, component):
        return self.identities(connection, project, "condition", component)

    def current(self, connection, proposal, now):
        project, component = UUID(proposal["project_id"]), UUID(proposal["component_id"])
        for item in self.rows(
            connection, project, "condition", component, fingerprint=proposal["fingerprint"]
        ):
            if item["evidence"] != proposal or not item["valid_from"] <= now < item["valid_until"]:
                continue
            return DecisionRecord(
                proposal["fingerprint"],
                project,
                component,
                proposal["command_kind"],
                item["id"],
                item["review_version"],
                item["expert_account_id"],
                item["expert_actor_id"],
                item["consumption_assignment_id"],
                item["professional_scope"],
                f"expert-review:{item['review_id']}/decision:{item['id']}",
                item["reason"],
                item["valid_from"],
                item["valid_until"],
            )
        return None


class ReturnReader(Decisions):
    def identity_accounts(self, connection, project, execution):
        return self.identities(connection, project, "inspection", execution)

    def current(self, connection, proposal, now):
        self.ready(connection, "OBSERVATION_RETURN_UNAVAILABLE")
        current = row(
            connection,
            f"SELECT v.state FROM {self.ns}.inspection_executions e JOIN {self.ns}.inspection_execution_versions v ON (v.project_id,v.execution_id,v.version)=(e.project_id,e.id,e.current_version) WHERE e.project_id=:p AND e.id=:id",
            {"p": proposal.project_id, "id": proposal.execution_id},
        )
        if not current or current["state"] not in {"awaiting_review", "needs_supplement"}:
            return None
        for item in self.rows(connection, proposal.project_id, "inspection", proposal.execution_id):
            if (
                item["submitted_version"] != proposal.submitted_version
                or item["evidence"]["return_proposal"] != data.public(asdict(proposal))
                or not item["valid_from"] <= now < item["valid_until"]
            ):
                continue
            return ReturnRecord(
                proposal,
                item["id"],
                item["review_version"],
                item["consumption_assignment_id"],
                item["expert_account_id"],
                item["expert_actor_id"],
                item["professional_scope"],
                f"expert-review:{item['review_id']}/decision:{item['id']}",
                tuple(f"{v['point_id']}: {v['requirement']}" for v in item["missing_items"]),
                item["reason"],
                item["valid_from"],
                item["valid_until"],
            )
        return None
