from uuid import UUID

from sqlalchemy import text

from citong.modules.authorization.models import ResourceFacts, ResourceRef
from citong.modules.conditions import data as condition_data
from citong.modules.inspections.repository import get_execution, lock_domain, row
from citong.modules.reviews import data


class TargetAdapter:
    def __init__(self, service, kind):
        self.service, self.kind = service, kind

    def resolve(self, connection, resource_id, *, lock):
        s = self.service
        table = "inspection_executions" if self.kind == "review_inspection" else "heritage_assets"
        head = row(
            connection, f"SELECT project_id FROM {s.ns}.{table} WHERE id=:id", {"id": resource_id}
        )
        if head is None:
            return None
        if lock:
            lock_domain(connection, head["project_id"])
        if self.kind == "review_inspection":
            item = get_execution(connection, s.ns, head["project_id"], resource_id, lock=lock)
            version = item["version"]
        else:
            item = condition_data.component(
                s.conditions, connection, head["project_id"], resource_id
            )
            version = item.version
        return ResourceFacts(
            ResourceRef(self.kind, resource_id),
            head["project_id"],
            version,
            frozenset({"review.assign"}),
            "metadata",
            professional_required=False,
        )

    def list_ids(self, connection, project):
        return []


class ReviewAdapter:
    def __init__(self, service):
        self.service = service

    def resolve(self, connection, resource_id, *, lock):
        s = self.service
        data.available(s, connection)
        head = row(
            connection,
            f"SELECT project_id FROM {s.ns}.expert_reviews WHERE id=:id",
            {"id": resource_id},
        )
        if head is None:
            return None
        if lock:
            lock_domain(connection, head["project_id"])
        item = data.current(s, connection, head["project_id"], resource_id, lock=lock)
        authors = frozenset(UUID(str(v)) for v in item["excluded_actor_ids"])
        return ResourceFacts(
            ResourceRef("expert_review", resource_id),
            head["project_id"],
            item["version"],
            frozenset(
                {
                    "review.read",
                    "review.assign",
                    "review.accept",
                    "review.decide",
                    "review.evidence.request",
                    "review.dispute",
                }
            ),
            "metadata",
            professional_scope=item["professional_scope"],
            assignment_grant_id=item["review_assignment_id"],
            authors_complete=bool(authors),
            evidence_ready=item["evidence"].get("evidence_ready") is True,
            collectors=authors,
            submitters=authors,
        )

    def list_ids(self, connection, project):
        data.available(self.service, connection)
        return (
            connection.execute(
                text(
                    f"SELECT id FROM {self.service.ns}.expert_reviews WHERE project_id=:p ORDER BY id"
                ),
                {"p": project},
            )
            .scalars()
            .all()
        )
