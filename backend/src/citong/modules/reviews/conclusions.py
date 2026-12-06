from uuid import UUID, uuid4

from sqlalchemy import text

from citong.modules.authorization.models import ResourceRef
from citong.modules.identity.authentication import AuthError
from citong.modules.reviews.workbench import allow_evidence, source_context


def available(service, connection):
    if (
        connection.execute(
            text("SELECT to_regclass(:table)"), {"table": service.ns + ".human_risk_opinions"}
        ).scalar_one()
        is None
    ):
        raise AuthError("REVIEW_UNAVAILABLE", 503)


def record_opinions(service, connection, project, decision_id, source, opinions):
    available(service, connection)
    refs = {(r["observation_id"], r["version"]): r for r in source["observations"]}
    for opinion in opinions:
        ref = refs.get((str(opinion.observation_id), opinion.observation_version))
        if not ref:
            raise AuthError("REVIEW_SOURCE_CHANGED", 409)
        if opinion.candidate_id:
            candidate = connection.execute(
                text(
                    f"SELECT id FROM {service.ns}.observation_candidates WHERE project_id=:p AND id=:id "
                    "AND observation_id=:o AND observation_version=:v"
                ),
                {
                    "p": project,
                    "id": opinion.candidate_id,
                    "o": opinion.observation_id,
                    "v": int(opinion.observation_version),
                },
            ).scalar_one_or_none()
            if not candidate or (
                "candidates" in source
                and str(candidate) not in {c["id"] for c in source["candidates"]}
            ):
                raise AuthError("REVIEW_SOURCE_CHANGED", 409)
        service.insert(
            connection,
            "human_risk_opinions",
            {
                "project_id": project,
                "decision_id": decision_id,
                "snapshot_id": UUID(ref["snapshot_id"]),
                **opinion.model_dump(exclude={"observation_version"}),
                "observation_version": int(opinion.observation_version),
            },
        )


def record_model_run(
    service,
    connection,
    project,
    *,
    observation_id,
    observation_version,
    snapshot_id,
    run_key,
    model_name,
    model_version,
    run_state,
    input_quality,
    service_account_id,
    result_file_id=None,
    candidate_ids=(),
    failure_reason=None,
):
    available(service, connection)
    values = {
        "project_id": project,
        "observation_id": observation_id,
        "observation_version": int(observation_version),
        "snapshot_id": snapshot_id,
        "run_key": run_key,
        "model_name": model_name,
        "model_version": model_version,
        "run_state": run_state,
        "input_quality": input_quality,
        "service_account_id": service_account_id,
        "result_file_id": result_file_id,
        "candidate_ids": sorted(candidate_ids, key=str),
        "failure_reason": failure_reason,
    }
    columns = ", ".join(values)
    parameters = ", ".join(":" + k for k in values)
    inserted = connection.execute(
        text(
            f"INSERT INTO {service.ns}.risk_model_runs(id,{columns}) VALUES(:id,{parameters}) "
            "ON CONFLICT(project_id,run_key) DO NOTHING RETURNING id"
        ),
        {"id": uuid4(), **values},
    ).scalar_one_or_none()
    if inserted:
        return inserted
    prior = (
        connection.execute(
            text(f"SELECT * FROM {service.ns}.risk_model_runs WHERE project_id=:p AND run_key=:k"),
            {"p": project, "k": run_key},
        )
        .mappings()
        .one()
    )
    if any(prior[key] != val for key, val in values.items()):
        raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
    return prior["id"]


def interpretation(runs, opinions):
    model = "尚无模型运行记录"
    if runs:
        latest = runs[-1]
        if latest["run_state"] == "failed":
            model = "模型运行失败，需人工核查"
        elif latest["run_state"] == "inconclusive" or latest["input_quality"] == "insufficient":
            model = "证据质量或模型结果存在不确定性，待复测"
        elif not latest["candidates"]:
            model = "模型未检出候选，仍需人工复核"
        else:
            model = "模型记录了待复核候选"
    human = "尚无针对该观察版本的人工风险意见"
    if opinions:
        labels = {
            "undetermined": "专家记录为尚不确定",
            "needs_retest": "专家要求复测",
            "confirmed_issue": "专家已确认所记录的问题",
            "false_positive": "专家将所复核内容判为误报",
        }
        human = labels[opinions[-1]["assessment"]]
    return {
        "model": model,
        "human": human,
        "confidence_meaning": "置信度描述模型候选，须结合证据与专业意见。",
        "scope": "预防性巡检记录；结构安全鉴定与施工作业批准需另行办理。",
    }


def projection(
    service, connection, project, review_id, review_version, observation_id, observation_version
):
    available(service, connection)
    review, ref, _, _ = source_context(
        service, connection, project, review_id, review_version, observation_id, observation_version
    )
    args = {
        "p": project,
        "o": observation_id,
        "v": observation_version,
        "s": UUID(ref["snapshot_id"]),
        "r": review_id,
        "rv": review_version,
        "cutoff": review["created_at"],
    }
    runs = []
    for row in connection.execute(
        text(
            f"SELECT * FROM {service.ns}.risk_model_runs WHERE project_id=:p AND observation_id=:o AND observation_version=:v AND snapshot_id=:s AND created_at<=:cutoff ORDER BY created_at,id"
        ),
        args,
    ).mappings():
        candidates = (
            connection.execute(
                text(
                    f"SELECT id,candidate_key,label_hint,confidence FROM {service.ns}.observation_candidates WHERE project_id=:p AND id=ANY(:ids) ORDER BY id"
                ),
                {"p": project, "ids": row["candidate_ids"]},
            )
            .mappings()
            .all()
        )
        runs.append(
            {
                **{
                    key: row[key]
                    for key in (
                        "id",
                        "run_key",
                        "model_name",
                        "model_version",
                        "run_state",
                        "input_quality",
                        "result_file_id",
                        "failure_reason",
                        "created_at",
                    )
                },
                "candidates": [
                    {
                        "candidate_id": c["id"],
                        "candidate_key": c["candidate_key"],
                        "label": c["label_hint"],
                        "confidence": float(c["confidence"])
                        if c["confidence"] is not None
                        else None,
                    }
                    for c in candidates
                ],
            }
        )
    opinions = [
        {**dict(row), "review_version": str(row["review_version"])}
        for row in connection.execute(
            text(
                f"SELECT d.id AS decision_id,d.review_id,d.review_version,d.expert_account_id,d.expert_actor_id,d.created_at,"
                f"h.assessment,h.risk_opinion,h.basis,h.change_description,h.candidate_id FROM {service.ns}.human_risk_opinions h "
                f"JOIN {service.ns}.expert_review_decisions d ON (d.project_id,d.id)=(h.project_id,h.decision_id) "
                "WHERE h.project_id=:p AND h.observation_id=:o AND h.observation_version=:v AND h.snapshot_id=:s "
                "AND d.review_id=:r AND d.review_version<=:rv ORDER BY d.review_version"
            ),
            args,
        ).mappings()
    ]
    labels = interpretation(runs, opinions)
    if opinions and review["state"] == "disputed":
        labels["human"] = "该复核版本已登记异议，以下为保留的历史人工意见"
    return {
        "review_id": review_id,
        "review_version": str(review_version),
        "review_state": review["state"],
        "observation_id": observation_id,
        "observation_version": str(observation_version),
        "snapshot_id": ref["snapshot_id"],
        "manifest_sha256": ref["manifest_sha256"],
        "model_runs": runs,
        "expert_opinions": opinions,
        "interpretation": labels,
    }


def read(
    service,
    token,
    project,
    review_id,
    review_version,
    observation_id,
    observation_version,
    *,
    export=False,
):
    with service.authorization.resources(
        token, project, "review.read", (ResourceRef("expert_review", review_id),)
    ) as (connection, decisions):

        def check():
            allow_evidence(service, connection, decisions[0])
            if export:
                allow_evidence(service, connection, decisions[0], "evidence.export")

        check()
        result = projection(
            service,
            connection,
            project,
            review_id,
            review_version,
            observation_id,
            observation_version,
        )
        check()
        return result
