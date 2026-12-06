from contextlib import contextmanager

from sqlalchemy import text

from citong.modules.authorization.models import ResourceFacts, ResourceRef
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import lock_domain

READ = {"inspection": "task.read", "expert_review": "review.read", "followup": "task.read"}


def personal_work_query(ns):
    return text(f"""
        WITH work AS (
            SELECT resource_kind,resource_id,state,title,due_at FROM {ns}.personal_work_items
            WHERE project_id=:p AND recipient=:a
        ), review AS (
            SELECT r.id,r.execution_id,r.component_id,v.evidence
            FROM work w JOIN {ns}.expert_reviews r
              ON w.resource_kind='expert_review' AND r.project_id=:p AND r.id=w.resource_id
            JOIN {ns}.expert_review_versions v
              ON (v.project_id,v.review_id,v.version)=(r.project_id,r.id,r.current_version)
        ), executions AS (
            SELECT resource_kind,resource_id,resource_id AS execution_id FROM work WHERE resource_kind='inspection'
            UNION ALL SELECT 'expert_review',id,execution_id FROM review WHERE execution_id IS NOT NULL
        ), bound_assets AS (
            SELECT x.resource_kind,x.resource_id,i.asset_id,i.asset_version
            FROM executions x JOIN {ns}.inspection_executions e ON e.project_id=:p AND e.id=x.execution_id
            JOIN {ns}.inspection_plan_points i
              ON (i.project_id,i.plan_id,i.plan_version)=(e.project_id,e.plan_id,e.plan_version)
            UNION ALL
            SELECT w.resource_kind,w.resource_id,t.point_id,t.point_version
            FROM work w JOIN {ns}.followup_tasks t
              ON w.resource_kind='followup' AND t.project_id=:p AND t.id=w.resource_id
            UNION ALL
            SELECT 'expert_review',id,component_id,(evidence->>'component_version')::bigint
            FROM review WHERE component_id IS NOT NULL
            UNION ALL
            SELECT 'expert_review',r.id,s.point_id,s.point_version
            FROM review r CROSS JOIN LATERAL jsonb_to_recordset(r.evidence->'observations')
              AS s(point_id uuid,point_version bigint)
            WHERE r.component_id IS NOT NULL
        )
        SELECT w.* FROM work w WHERE NOT EXISTS (
            SELECT 1 FROM bound_assets b JOIN {ns}.heritage_asset_versions a
              ON (a.project_id,a.asset_id,a.version)=(:p,b.asset_id,b.asset_version)
            WHERE (b.resource_kind,b.resource_id)=(w.resource_kind,w.resource_id) AND a.source_kind='design_fixture'
        ) ORDER BY w.resource_id,w.resource_kind
    """)


class PersonalWork:
    def __init__(self, authorization):
        self.authorization = authorization
        self.auth, self.ns = authorization.auth, authorization.ns

    def statistics(self, token, project, start, end):
        from citong.modules.notifications.statistics import inspection_statistics

        return inspection_statistics(self, token, project, start, end)

    @contextmanager
    def context(self, token, project, inbox=False):
        a = self.authorization
        with self.auth.transaction() as db:
            identity = self.auth.locked_identity(db, token)
            actor = a._principal(db, identity.account_id)
            membership = a._project(db, actor, project)
            inputs = a._lock_inputs(db, actor, membership)
            lock_domain(db, project)
            at = self.auth.recheck_locked_identity(db, identity)
            if inbox:
                a._evaluate(
                    actor,
                    membership,
                    ResourceFacts(
                        ResourceRef("project", project),
                        project,
                        1,
                        frozenset({"notification.read"}),
                        "metadata",
                    ),
                    "notification.read",
                    inputs,
                    at,
                )
            if not db.scalar(
                text("SELECT to_regclass(:table) IS NOT NULL"),
                {"table": self.ns + ".personal_notices"},
            ):
                raise AuthError("AUTHORIZATION_RESOURCE_UNAVAILABLE", 503)
            cache = {}

            def visible(row):
                ref = (row["resource_kind"], row["resource_id"])
                if ref in cache:
                    return cache[ref]
                facts = a._adapter(ref[0]).resolve(db, ref[1], lock=True)
                if facts is None or facts.project_id != project:
                    cache[ref] = False
                    return False
                if ref[0] == "inspection" and "PROJECT_MANAGER" not in membership.roles:
                    assigned = db.scalar(
                        text(
                            f"SELECT v.assignee_account_id FROM {self.ns}.inspection_executions e "
                            f"JOIN {self.ns}.inspection_execution_versions v ON (v.project_id,v.execution_id,v.version)=(e.project_id,e.id,e.current_version) "
                            "WHERE e.project_id=:p AND e.id=:id"
                        ),
                        {"p": project, "id": ref[1]},
                    )
                    if assigned != actor.account_id:
                        cache[ref] = False
                        return False
                try:
                    a._evaluate(
                        actor,
                        membership,
                        facts,
                        READ[ref[0]],
                        inputs,
                        self.auth.recheck_locked_identity(db, identity),
                    )
                except AuthError as err:
                    if err.status not in {403, 404}:
                        raise
                    cache[ref] = False
                else:
                    cache[ref] = True
                return cache[ref]

            yield db, {"p": project, "a": actor.account_id}, at, visible
            self.auth.recheck_locked_identity(db, identity)

    def refresh(self, db, params):
        db.execute(
            text(f"""
            INSERT INTO {self.ns}.personal_notices(project_id,recipient,resource_kind,resource_id,event_kind,event_key,occurred_at)
            SELECT project_id,recipient,resource_kind,resource_id,event_kind,event_key,occurred_at
            FROM {self.ns}.personal_notice_sources WHERE project_id=:p AND recipient=:a
            ON CONFLICT (project_id,recipient,resource_kind,resource_id,event_kind,event_key) DO NOTHING
        """),
            params,
        )

    def inbox(self, token, project, *, after=None, unread=False):
        with self.context(token, project, True) as (db, params, at, visible):
            self.refresh(db, params)
            more = ""
            if after:
                prior = db.execute(
                    text(
                        f"SELECT occurred_at FROM {self.ns}.personal_notices WHERE project_id=:p AND recipient=:a AND id=:id"
                    ),
                    params | {"id": after},
                ).scalar_one_or_none()
                if prior is None:
                    raise AuthError("REQUEST_VALIDATION_FAILED", 422)
                more = " AND (occurred_at,id)<(:prior,:after)"
                params |= {"prior": prior, "after": after}
            if unread:
                more += " AND read_at IS NULL"
            rows = db.execute(
                text(
                    f"SELECT id,resource_kind,resource_id,event_kind,read_at,occurred_at FROM {self.ns}.personal_notices WHERE project_id=:p AND recipient=:a {more} ORDER BY occurred_at DESC,id DESC"
                ),
                params,
            ).mappings()
            items = []
            for row in rows:
                if visible(row):
                    items.append(dict(row))
                if len(items) > 30:
                    break
            return {
                "project_id": project,
                "items": items[:30],
                "next_cursor": items[29]["id"] if len(items) > 30 else None,
                "evaluated_at": at,
            }

    def mark_read(self, token, project, notice):
        with self.context(token, project, True) as (db, params, at, visible):
            params |= {"id": notice}
            row = (
                db.execute(
                    text(
                        f"SELECT * FROM {self.ns}.personal_notices WHERE project_id=:p AND recipient=:a AND id=:id FOR UPDATE"
                    ),
                    params,
                )
                .mappings()
                .one_or_none()
            )
            if row is None or not visible(row):
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            db.execute(
                text(
                    f"UPDATE {self.ns}.personal_notices SET read_at=COALESCE(read_at,:now) WHERE project_id=:p AND recipient=:a AND id=:id"
                ),
                params | {"now": at},
            )
            return {"id": notice, "read_at": row["read_at"] or at}

    def dashboard(self, token, project, bucket, after):
        with self.context(token, project) as (db, params, at, visible):
            counts = dict.fromkeys(["inspection", "expert_review", "followup", "overdue"], 0)
            sample = db.scalar(
                text(
                    f"SELECT EXISTS(SELECT 1 FROM {self.ns}.project_source_metadata WHERE project_id=:p AND classification='simulated')"
                ),
                params,
            )
            items = []
            if not sample:
                rows = db.execute(personal_work_query(self.ns), params).mappings()
                for row in rows:
                    if not visible(row):
                        continue
                    overdue = row["due_at"] is not None and row["due_at"] < at
                    counts[row["resource_kind"]] += 1
                    counts["overdue"] += int(overdue)
                    if (
                        len(items) <= 30
                        and (after is None or str(row["resource_id"]) > str(after))
                        and (bucket == row["resource_kind"] or bucket == "overdue" and overdue)
                    ):
                        items.append(dict(row))
            return {
                "project_id": project,
                "evaluated_at": at,
                "totals": counts,
                "items": items[:30],
                "excluded_demonstration": bool(sample),
                "next_cursor": items[29]["resource_id"] if len(items) > 30 else None,
            }
