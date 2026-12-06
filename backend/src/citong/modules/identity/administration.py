from contextlib import contextmanager

from sqlalchemy import text

from citong.modules.authorization.models import ResourceFacts, ResourceRef
from citong.modules.identity.authentication import AuthError
from citong.modules.identity.models import AuthorizationVersionConflict
from citong.modules.identity.repository import persist_authorization_change
from citong.modules.inspections.repository import lock_domain

DEFAULT_TEMPLATE = "inspection-reading-template-v1"
MEASUREMENT_TEMPLATE = "inspection-measurement-template-v1"


def current_template(conn, ns, project):
    if (
        conn.scalar(
            text("SELECT to_regclass(:name)"), {"name": ns + ".project_assistance_settings"}
        )
        is None
    ):
        return {"version": 0, "selected": DEFAULT_TEMPLATE}
    row = (
        conn.execute(
            text(f"""SELECT version,selected FROM {ns}.project_assistance_settings
        WHERE project_id=:p ORDER BY version DESC LIMIT 1"""),
            {"p": project},
        )
        .mappings()
        .first()
    )
    return dict(row) if row else {"version": 0, "selected": DEFAULT_TEMPLATE}


@contextmanager
def authorized(auth, token, project, request_id):
    with auth.auth.transaction() as conn:
        identity = auth.auth.locked_identity(conn, token)
        lock_domain(conn, project)
        principal = auth._principal(conn, identity.account_id)
        ctx = auth._project(conn, principal, project)
        inputs = auth._lock_inputs(conn, principal, ctx)
        facts = ResourceFacts(
            ResourceRef("project_administration", project),
            project,
            1,
            frozenset({"project.admin"}),
            "metadata",
            professional_required=False,
        )
        now = auth.auth.recheck_locked_identity(conn, identity)
        d = auth._evaluate(principal, ctx, facts, "project.admin", inputs, now)
        yield conn, ctx, principal
        now = auth.auth.recheck_locked_identity(conn, identity)
        auth._evaluate(principal, ctx, facts, "project.admin", inputs, now)
        auth._event(
            conn,
            request_id,
            principal.account_id,
            project,
            "project.admin",
            "allow",
            "ALLOWED",
            decisions=[d],
        )


def members_sql(ns, where=""):
    return f"""SELECT m.id AS member_id,m.account_id,a.display_name,v.version,v.status_snapshot AS status,
            v.role_codes,v.explicit_actions,v.changed_by_account_id,v.reason,v.changed_at AS created_at
        FROM {ns}.project_memberships m JOIN {ns}.accounts a ON a.id=m.account_id
        JOIN {ns}.membership_authorization_versions v ON (v.project_id,v.membership_id)=(m.project_id,m.id)
        WHERE m.project_id=:p {where}"""


def members(auth, token, project, request_id):
    with authorized(auth, token, project, request_id) as (conn, _, principal):
        items = (
            conn.execute(
                text(
                    members_sql(
                        auth.ns,
                        "AND v.version=m.authorization_version ORDER BY a.display_name,m.id",
                    )
                ),
                {"p": project},
            )
            .mappings()
            .all()
        )
        return {
            "project_id": project,
            "items": [
                dict(
                    r,
                    version=str(r["version"]),
                    editable=r["account_id"] != principal.account_id
                    and "PROJECT_MANAGER" not in r["role_codes"],
                )
                for r in items
            ],
        }


def member_history(auth, token, project, member, request_id):
    with authorized(auth, token, project, request_id) as (conn, _, _principal):
        rows = (
            conn.execute(
                text(members_sql(auth.ns, "AND m.id=:m ORDER BY v.version DESC")),
                {"p": project, "m": member},
            )
            .mappings()
            .all()
        )
        if not rows:
            raise AuthError("RESOURCE_UNAVAILABLE", 404)
        return {
            "project_id": project,
            "items": [dict(r, version=str(r["version"]), editable=False) for r in rows],
        }


def change_member(auth, token, project, member, body, request_id):
    with authorized(auth, token, project, request_id) as (conn, ctx, principal):
        current = (
            conn.execute(
                text(
                    members_sql(
                        auth.ns, "AND m.id=:m AND v.version=m.authorization_version FOR UPDATE OF m"
                    )
                ),
                {"p": project, "m": member},
            )
            .mappings()
            .first()
        )
        if not current:
            raise AuthError("RESOURCE_UNAVAILABLE", 404)
        if (
            current["account_id"] == principal.account_id
            or "PROJECT_MANAGER" in current["role_codes"]
            or "PROJECT_MANAGER" in body.roles
        ):
            raise AuthError("AUTH_FORBIDDEN", 403)
        version = int(body.expected_version)
        same = set(current["role_codes"]) == set(body.roles) and current["status"] == body.status
        if version != current["version"]:
            if (
                same
                and current["version"] == version + 1
                and current["changed_by_account_id"] == principal.account_id
                and current["reason"] == body.reason
            ):
                return {"version": str(current["version"])}
            raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
        if same:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        if not set(current["explicit_actions"]).issubset(ctx.explicit_actions):
            raise AuthError("AUTH_FORBIDDEN", 403)
        try:
            snapshot = persist_authorization_change(
                conn,
                schema=auth.auth.settings.auth_schema,
                project_id=project,
                membership_id=member,
                expected_version=version,
                status=body.status,
                role_codes=tuple(sorted(body.roles)),
                explicit_actions=tuple(current["explicit_actions"]),
                changed_by_account_id=principal.account_id,
                reason=body.reason,
            )
        except AuthorizationVersionConflict:
            raise AuthError("RESOURCE_VERSION_CONFLICT", 409) from None
        return {"version": str(snapshot.version)}


def configuration(auth, token, project, request_id):
    with authorized(auth, token, project, request_id) as (conn, _, _principal):
        rows = (
            conn.execute(
                text(f"""SELECT version,previous,selected,actor_id,reason,created_at
          FROM {auth.ns}.project_assistance_settings WHERE project_id=:p ORDER BY version DESC"""),
                {"p": project},
            )
            .mappings()
            .all()
        )
        c = current_template(conn, auth.ns, project)
        return {
            "project_id": project,
            "version": str(c["version"]),
            "selected": c["selected"],
            "history": [dict(r, version=str(r["version"])) for r in rows],
        }


def change_configuration(auth, token, project, body, request_id):
    with authorized(auth, token, project, request_id) as (conn, _, principal):
        current = current_template(conn, auth.ns, project)
        expected = int(body.expected_version)
        if expected != current["version"]:
            matching = conn.scalar(
                text(f"""SELECT EXISTS(SELECT FROM {auth.ns}.project_assistance_settings
              WHERE project_id=:p AND version=:v AND selected=:s AND actor_id=:a AND reason=:r)"""),
                {
                    "p": project,
                    "v": expected + 1,
                    "s": body.selected,
                    "a": principal.account_id,
                    "r": body.reason,
                },
            )
            if matching and current["version"] == expected + 1:
                return {"version": str(expected + 1)}
            raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
        if body.selected == current["selected"]:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        conn.execute(
            text(f"""INSERT INTO {auth.ns}.project_assistance_settings
          (project_id,version,previous,selected,reason,actor_id) VALUES(:p,:v,:b,:s,:r,:a)"""),
            {
                "p": project,
                "v": expected + 1,
                "b": current["selected"],
                "s": body.selected,
                "r": body.reason,
                "a": principal.account_id,
            },
        )
        return {"version": str(expected + 1)}
