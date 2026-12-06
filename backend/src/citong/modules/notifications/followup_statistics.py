from datetime import UTC

from sqlalchemy import text

from citong.modules.notifications.statistics import statistics_window


def followup_statistics(work, token, project, start, end):
    with statistics_window(work, token, project, start, end) as (
        db,
        params,
        at,
        visible,
        simulated,
    ):
        rows = []
        if not simulated:
            for r in db.execute(
                text(f"""
                SELECT t.id,t.current_version,t.predecessor_id,next.id AS successor,
                       a.name AS point,t.purpose,original.due_at AS original_due,v.due_at,
                       v.state,t.baseline IS NOT NULL AS has_baseline,v.feedback IS NOT NULL AS has_feedback
                FROM {work.ns}.followup_tasks t
                JOIN {work.ns}.followup_task_versions original
                  ON (original.project_id,original.followup_id,original.version)=(t.project_id,t.id,1)
                JOIN {work.ns}.followup_task_versions v
                  ON (v.project_id,v.followup_id,v.version)=(t.project_id,t.id,t.current_version)
                JOIN {work.ns}.heritage_asset_versions a
                  ON (a.project_id,a.asset_id,a.version)=(t.project_id,t.point_id,t.point_version)
                LEFT JOIN {work.ns}.followup_tasks next ON next.project_id=t.project_id AND next.predecessor_id=t.id
                WHERE t.project_id=:p AND original.due_at>=:start AND original.due_at<:end
                  AND a.source_kind<>'design_fixture'
                ORDER BY original.due_at,t.id
            """),
                params,
            ).mappings():
                if not visible({"resource_kind": "followup", "resource_id": r["id"]}):
                    continue
                successor = r["successor"] is not None and visible(
                    {"resource_kind": "followup", "resource_id": r["successor"]}
                )
                rows.append(
                    {
                        "followup_id": str(r["id"]),
                        "version": str(r["current_version"]),
                        "point_name": r["point"],
                        "purpose": r["purpose"],
                        "state": r["state"],
                        "original_due": r["original_due"].astimezone(UTC),
                        "current_due": r["due_at"].astimezone(UTC),
                        "overdue": r["state"] not in ("closed", "cancelled") and r["due_at"] < at,
                        "reopened_round": r["predecessor_id"] is not None,
                        "visible_successor": successor,
                        "has_baseline": r["has_baseline"],
                        "has_feedback": r["has_feedback"],
                    }
                )
        return {
            "project_id": project,
            "window_start": params["start"],
            "window_end": params["end"],
            "as_of": at,
            "excluded_demonstration_project": simulated,
            "rows": rows,
            "denominator": len(rows),
            "closed": sum(r["state"] == "closed" and not r["visible_successor"] for r in rows),
            "overdue": sum(r["overdue"] for r in rows),
            "paired": sum(r["has_baseline"] and r["has_feedback"] for r in rows),
        }
