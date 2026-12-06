from datetime import datetime
from pathlib import Path
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import text

from citong.modules.authorization.models import ResourceRef
from citong.modules.conditions import data as conditions
from citong.modules.followups import access
from citong.modules.followups.contracts import AcceptFollowup
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import lock_domain
from citong.modules.reviews import data as reviews
from citong.modules.reviews.workbench import allow_evidence, source_context


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    followup_id: UUID
    decision_id: UUID
    material: str = Field(min_length=1, max_length=160)
    component: str = Field(min_length=1, max_length=160)
    environment: str = Field(min_length=1, max_length=160)
    rights_reference: str = Field(min_length=1, max_length=500)
    valid_until: AwareDatetime


class Catalog(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: UUID
    entries: list[Entry] = Field(max_length=200)


def descriptors(directory: Path | None, project: UUID):
    if directory is None:
        return []
    path = directory / (str(project) + ".json")
    try:
        if not path.is_file():
            return []
        with path.open("rb") as stream:
            raw = stream.read(256 * 1024 + 1)
        if len(raw) > 256 * 1024:
            raise ValueError("oversize catalog")
        catalog = Catalog.model_validate_json(raw)
        if catalog.project_id != project or len({r.followup_id for r in catalog.entries}) != len(
            catalog.entries
        ):
            raise ValueError("invalid project catalog")
        return catalog.entries
    except (OSError, ValueError, ValidationError):
        raise AuthError("REVIEW_UNAVAILABLE", 503) from None


def search(service, token, project, material, component, environment, request_id):
    auth = service.authorization
    with service.auth.transaction() as conn:
        identity = service.auth.locked_identity(conn, token)
        principal = auth._principal(conn, identity.account_id)
        context = auth._project(conn, principal, project)
        inputs = auth._lock_inputs(conn, principal, context)
        lock_domain(conn, project)
        now = service.auth.recheck_locked_identity(conn, identity)
        candidates = []
        entries = descriptors(service.auth.settings.case_directory, project)
        for entry in entries:
            if entry.valid_until <= now or entry.material.casefold() != material.casefold():
                continue
            try:
                task = access.current(service, conn, project, entry.followup_id)
                if (
                    task["state"] not in {"professionally_checked", "closed"}
                    or not task["acceptance"]
                ):
                    continue
                accepted = AcceptFollowup.model_validate(task["acceptance"])
                if accepted.decision_id != entry.decision_id:
                    continue
                condition = conditions.condition(
                    service.conditions, conn, project, task["condition_id"]
                )
                if (
                    condition["version"] != task["condition_version"]
                    or condition["tracking_state"] != "tracking"
                ):
                    continue
                checks = [
                    ("task.read", ResourceRef("followup", entry.followup_id)),
                    ("condition.read", ResourceRef("condition_scope", condition["asset_id"])),
                    ("review.read", ResourceRef("expert_review", accepted.review_id)),
                ]
                used = set()
                for action, resource in checks:
                    facts = auth._facts(conn, [resource], project, lock=True)[0]
                    decision = auth._evaluate(principal, context, facts, action, inputs, now)
                    used.update(decision.input_record_ids)
                evidence_decision = allow_evidence(service.reviews, conn, decision)
                used.update(evidence_decision.input_record_ids)
                service.validate_acceptance(conn, project, task, accepted)
                follow_source = task["feedback"]["source"]
                review, _, observed, snapshot = source_context(
                    service.reviews,
                    conn,
                    project,
                    accepted.review_id,
                    int(accepted.review_version),
                    UUID(follow_source["observation_id"]),
                    int(follow_source["observation_version"]),
                )
                current = reviews.current(service.reviews, conn, project, accepted.review_id)
                if current["decision_id"] != entry.decision_id or current["state"] not in {
                    "confirmed",
                    "corrected",
                }:
                    continue
                if conn.scalar(
                    text(f"""SELECT EXISTS(SELECT 1 FROM {service.ns}.expert_reviews
                        WHERE project_id=:p AND predecessor_review_id=:r)"""),
                    {"p": project, "r": accepted.review_id},
                ):
                    continue
                if observed.get("source_kind") == "design_fixture" or not snapshot["files"]:
                    continue
                deadlines = [entry.valid_until, review["valid_until"]]
                deadlines.extend(
                    r["valid_until"]
                    for group in inputs
                    for r in group
                    if r["id"] in used and r.get("valid_until")
                )
                hashes = []
                for member in snapshot["files"]:
                    f = member["file"]
                    if until := member["capture"].get("retain_until"):
                        deadlines.append(datetime.fromisoformat(until))
                    if f["source_kind"] == "generated_fixture":
                        break
                    if member["role"] not in ("preview", "annotation"):
                        hashes.append(str(f["sha256"]))
                else:
                    if not hashes:
                        continue
                    matches = ["材质"] + [
                        name
                        for name, want, got in (
                            ("部位", component, entry.component),
                            ("环境", environment, entry.environment),
                        )
                        if want and want.casefold() == got.casefold()
                    ]
                    differences = [
                        name
                        for name, want, got in (
                            ("部位", component, entry.component),
                            ("环境", environment, entry.environment),
                        )
                        if want and want.casefold() != got.casefold()
                    ]
                    candidates.append(
                        {
                            "material": entry.material,
                            "component": entry.component,
                            "environment": entry.environment,
                            "matches": matches,
                            "differences": differences,
                            "review_state": review["state"],
                            "followup_state": task["state"],
                            "outcome": task["feedback"]["observation"],
                            "condition_id": task["condition_id"],
                            "condition_version": str(condition["version"]),
                            "title": condition["title"],
                            "review_id": accepted.review_id,
                            "review_version": accepted.review_version,
                            "decision_id": accepted.decision_id,
                            "followup_id": entry.followup_id,
                            "followup_version": str(task["version"]),
                            "sample_snapshot_id": follow_source["snapshot_id"],
                            "sample_hashes": hashes,
                            "rights_reference": entry.rights_reference,
                            "valid_until": min(deadlines),
                        }
                    )
            except AuthError as exc:
                if exc.status not in (403, 404, 409):
                    raise
        at = service.auth.recheck_locked_identity(conn, identity)
        auth._event(
            conn, request_id, principal.account_id, project, "review.read", "allow", "ALLOWED"
        )
        current = [r for r in candidates if r["valid_until"] > at]
        current.sort(
            key=lambda r: (-len(r["matches"]), len(r["differences"]), str(r["followup_id"]))
        )
        return {"project_id": project, "evaluated_at": at, "items": current}
