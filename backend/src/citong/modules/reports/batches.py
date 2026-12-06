import hashlib
import json
import re
from contextlib import contextmanager
from datetime import datetime, time, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import text

from citong.api.report_contracts import GenerateReport, ReportText
from citong.modules.assets.commands import canonical
from citong.modules.authorization.models import ResourceFacts, ResourceRef
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import row
from citong.modules.notifications.inbox import PersonalWork
from citong.modules.reviews import data

CHINA = timezone(timedelta(hours=8))


def check_statistics(service, conn, decision, stats):
    project = decision.project.id
    if str(project) != str(stats["project_id"]):
        raise AuthError("RESOURCE_UNAVAILABLE", 404)
    service.authorize(
        conn,
        decision,
        ResourceFacts(
            ResourceRef("project", project), project, 1, frozenset({"statistics.read"}), "metadata"
        ),
        "statistics.read",
    )
    refs = set()
    for r in stats["rows"]:
        kind, identity = (
            ("inspection", r.get("execution_id"))
            if r.get("execution_id")
            else ("inspection_plan", r.get("plan_id"))
        )
        if not identity:
            raise AuthError("REPORT_STATISTICS_UNAVAILABLE", 409)
        refs.add(ResourceRef(kind, UUID(str(identity))))
    for ref in sorted(refs, key=lambda v: (v.kind, str(v.id))):
        facts = service.authorization._facts(conn, (ref,), project, lock=True)[0]
        service.authorize(conn, decision, facts, "task.read")
        if "PROJECT_MANAGER" not in decision.project.roles:
            table = "inspection_executions" if ref.kind == "inspection" else "inspection_plans"
            versions = (
                "inspection_execution_versions"
                if ref.kind == "inspection"
                else "inspection_plan_versions"
            )
            column = "execution_id" if ref.kind == "inspection" else "plan_id"
            assigned = conn.execute(
                text(
                    f"SELECT v.assignee_account_id FROM {service.ns}.{table} t "
                    f"JOIN {service.ns}.{versions} v ON (v.project_id,v.{column},v.version)=(t.project_id,t.id,t.current_version) "
                    "WHERE t.project_id=:p AND t.id=:id"
                ),
                {"p": project, "id": ref.id},
            ).scalar_one_or_none()
            if assigned != decision.principal.account_id:
                raise AuthError("AUTH_FORBIDDEN", 403)
    for review in stats.get("review_workload", {}).get("rows", []):
        ref = ResourceRef("expert_review", UUID(review["review_id"]))
        facts = service.authorization._facts(conn, (ref,), project, lock=True)[0]
        service.authorize(conn, decision, facts, "review.read")


@contextmanager
def context(service, token, project, batch=None):
    with service.authorization.resources(
        token, project, "report.draft.read", (ResourceRef("report_collection", project),)
    ) as (conn, checks):
        actor = checks[0]
        value = None
        if batch:
            value = row(
                conn,
                f"SELECT * FROM {service.ns}.periodic_report_batches WHERE project_id=:p AND id=:id AND account_id=:a",
                {"p": project, "id": batch, "a": actor.principal.account_id},
            )
            if not value:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            check_statistics(service, conn, actor, value["statistics"])
        yield conn, actor, value


def summary(b):
    return {
        "batch_id": b["id"],
        **{
            k: b[k]
            for k in ("template", "window_start", "window_end", "created_at", "metrics_digest")
        },
    }


def detail(service, token, project, batch):
    with context(service, token, project, batch) as (conn, _, b):
        items = conn.execute(
            text(
                f"SELECT ordinal,review_id,review_version,state,error_code,report_id,report_version "
                f"FROM {service.ns}.periodic_report_items WHERE project_id=:p AND batch_id=:id ORDER BY ordinal"
            ),
            {"p": project, "id": batch},
        ).mappings()
        return {
            **summary(b),
            "statistics": b["statistics"],
            "items": [data.public(dict(item)) for item in items],
        }


def listing(service, token, project, limit, cursor):
    with context(service, token, project) as (conn, actor, _):
        cursor_scope = UUID(
            bytes=hashlib.sha256(
                canonical(["report-batches", str(project), str(actor.principal.account_id)])
            ).digest()[:16]
        )
        after = (
            service.authorization._decode_cursor(cursor, cursor_scope) if cursor else UUID(int=0)
        )
        batch = (
            conn.execute(
                text(
                    f"SELECT * FROM {service.ns}.periodic_report_batches "
                    "WHERE project_id=:p AND account_id=:a AND id>:after ORDER BY id LIMIT :limit"
                ),
                {"p": project, "a": actor.principal.account_id, "after": after, "limit": limit + 1},
            )
            .mappings()
            .all()
        )
        readable = []
        for b in batch[:limit]:
            try:
                check_statistics(service, conn, actor, b["statistics"])
            except AuthError as exc:
                if exc.status not in (403, 404):
                    raise
                continue
            readable.append(summary(b))
        return {
            "items": readable,
            "next_cursor": service.authorization._encode_cursor(
                batch[limit - 1]["id"], cursor_scope
            )
            if len(batch) > limit
            else None,
        }


def create(service, token, project, command, key):
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{8,128}", key):
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    start = datetime.combine(command.start_date, time.min, CHINA)
    end = datetime.combine(command.end_date_exclusive, time.min, CHINA)
    key_hash = hashlib.sha256(key.encode()).hexdigest()
    fingerprint = hashlib.sha256(canonical(command.model_dump(mode="json"))).hexdigest()
    stats = None
    for _ in range(2):
        with context(service, token, project) as (conn, actor, _):
            service.authorize(conn, actor, actor.resource, "report.draft")
            args = {"p": project, "a": actor.principal.account_id, "k": key_hash}
            old = row(
                conn,
                f"SELECT id,request_digest FROM {service.ns}.periodic_report_batches WHERE project_id=:p AND account_id=:a AND key_digest=:k",
                args,
            )
            if old:
                if old["request_digest"] != fingerprint:
                    raise AuthError("REPORT_IDEMPOTENCY_CONFLICT", 409)
                batch = old["id"]
                break
            if stats is not None:
                check_statistics(service, conn, actor, stats)
                batch = uuid4()
                conn.execute(
                    text(
                        f"INSERT INTO {service.ns}.periodic_report_batches(id,project_id,account_id,template,window_start,window_end,key_digest,request_digest,statistics,metrics_digest) "
                        "VALUES(:b,:p,:a,:template,:start,:end,:k,:request,CAST(:stats AS jsonb),:digest)"
                    ),
                    args
                    | {
                        "b": batch,
                        "template": command.template,
                        "start": start,
                        "end": end,
                        "request": fingerprint,
                        "stats": json.dumps(stats, ensure_ascii=False),
                        "digest": stats["digest"],
                    },
                )
                for n, source in enumerate(command.reviews, 1):
                    conn.execute(
                        text(
                            f"INSERT INTO {service.ns}.periodic_report_items(project_id,batch_id,ordinal,review_id,review_version,state) "
                            "VALUES(:p,:b,:n,:r,:v,'pending')"
                        ),
                        {
                            "p": project,
                            "b": batch,
                            "n": n,
                            "r": source.review_id,
                            "v": int(source.review_version),
                        },
                    )
                break
        stats = data.public(
            PersonalWork(service.authorization).statistics(token, project, start, end)
        )
    return execute(
        service, token, project, batch, list(range(1, len(command.reviews) + 1)), retry=False
    )


def execute(service, token, project, batch, ordinals, *, retry):
    initial = detail(service, token, project, batch)
    all_items = {i["ordinal"]: i for i in initial["items"]}
    if len(set(ordinals)) != len(ordinals) or not set(ordinals) <= all_items.keys():
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    for n in ordinals:
        candidate = all_items[n]
        if candidate["state"] == "succeeded" or (candidate["state"] == "failed" and not retry):
            continue
        try:
            with context(service, token, project, batch) as (conn, actor, b):
                service.authorize(conn, actor, actor.resource, "report.draft")
                source = data.current(
                    service.reviews,
                    conn,
                    project,
                    candidate["review_id"],
                    version=int(candidate["review_version"]),
                )
                execution = str(source["execution_id"])
                if not any(
                    str(r.get("execution_id")) == execution and r.get("included") is True
                    for r in b["statistics"]["rows"]
                ):
                    raise AuthError("REPORT_BATCH_OUTSIDE_WINDOW", 409)
                periodic = {
                    "batch_id": str(batch),
                    "template": b["template"],
                    "time_zone": "Asia/Shanghai",
                    "metrics_digest": b["metrics_digest"],
                    "statistics": b["statistics"],
                }
            stats = periodic["statistics"]
            name = "巡检日报" if periodic["template"] == "daily" else "周期巡检报告"
            coverage = (
                "覆盖范围待核对"
                if stats["numerator"] is None
                else f"已核实覆盖 {stats['numerator']} 项"
            )
            counts = ""
            if workload := stats.get("review_workload"):
                counts = f"可读取的巡检复核记录 {len(workload['rows'])} 份，其中待复核 {workload['pending']} 份。"
            content = ReportText(
                title=name,
                scope=f"{initial['window_start'].isoformat()} 至 {initial['window_end'].isoformat()}（不含结束时刻）",
                audience="项目获授权的报告读者",
                body=f"本期期内计划项 {stats['denominator']} 项，{coverage}。{counts}明细锁定于批次 {batch}。",
                limitations="仅报告冻结时间窗中已核实的指标与该份复核来源。未测指标保持未知。",
                citations=[],
            )
            command = GenerateReport(
                review_id=candidate["review_id"],
                review_version=candidate["review_version"],
                content=content,
                reason="按冻结窗口生成周期报告草稿",
            )
            result = service.write(
                token,
                project,
                None,
                command,
                f"periodic-report-{batch}-{n}",
                uuid4(),
                periodic=periodic,
            )
            state, code, report, version = (
                "succeeded",
                None,
                result["report_id"],
                int(result["version"]),
            )
        except AuthError as exc:
            state, code, report, version = (
                "failed",
                ("RESOURCE_UNAVAILABLE" if exc.status in (403, 404) else exc.code),
                None,
                None,
            )
        with context(service, token, project, batch) as (conn, _, _):
            conn.execute(
                text(
                    f"UPDATE {service.ns}.periodic_report_items SET state=:state,error_code=:code,report_id=:r,report_version=:v "
                    "WHERE project_id=:p AND batch_id=:b AND ordinal=:n AND state<>'succeeded'"
                ),
                {
                    "state": state,
                    "code": code,
                    "r": report,
                    "v": version,
                    "p": project,
                    "b": batch,
                    "n": n,
                },
            )
    return detail(service, token, project, batch)
