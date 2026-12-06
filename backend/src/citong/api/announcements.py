import hashlib
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from pydantic import Field, model_validator
from sqlalchemy import text

from citong.api.assets import query
from citong.api.authentication import register_request_body, request_body, token
from citong.api.contracts import ResponseModel, UtcTimestamp, VersionString, error_responses
from citong.api.personal import service
from citong.modules.assets.commands import canonical
from citong.modules.identity.authentication import AuthError

router = APIRouter(tags=["notices"])
BASE = "/projects/{project_id}/announcements"
ERRORS = error_responses(401, 403, 404, 409, 422, 503)
Role = Literal["PROJECT_MANAGER", "INSPECTOR", "EXPERT", "KNOWLEDGE_MANAGER", "VIEWER"]
Importance = Literal["normal", "important", "urgent"]


class NoticePreference(ResponseModel):
    show_announcements: bool = Field(strict=True)


class AnnouncementText(ResponseModel):
    title: str = Field(min_length=1, max_length=160)
    body: str = Field(min_length=1, max_length=12000)
    audience: list[Role] = Field(min_length=1, max_length=5)
    expires_at: UtcTimestamp | None = None
    document_id: UUID | None = None
    document_version: VersionString | None = None

    @model_validator(mode="after")
    def sensible(self):
        if (
            not self.title.strip()
            or not self.body.strip()
            or len(set(self.audience)) != len(self.audience)
        ):
            raise ValueError("invalid_announcement")
        if (self.document_id is None) != (self.document_version is None):
            raise ValueError("incomplete_document_reference")
        return self


class AnnouncementWrite(AnnouncementText):
    request_id: UUID
    id: UUID | None = None
    expected_version: VersionString | None = None
    action: Literal["save", "publish", "withdraw", "save_and_publish"]
    importance: Importance | None = None


class Announcement(AnnouncementText):
    importance: Importance = "normal"
    id: UUID
    version: VersionString
    state: Literal["draft", "published", "withdrawn"]
    actor: UUID
    occurred_at: UtcTimestamp


class AnnouncementPage(ResponseModel):
    can_edit: bool
    show_announcements: bool
    items: list[Announcement]
    next_cursor: UUID | None


def project_roles(work, db, params):
    if (
        db.scalar(text("SELECT to_regclass(:t)"), {"t": work.ns + ".current_project_announcements"})
        is None
    ):
        raise AuthError("AUTHORIZATION_RESOURCE_UNAVAILABLE", 503)
    auth = work.authorization
    return auth._project(db, auth._principal(db, params["a"]), params["p"]).roles


def public(row, include_importance):
    result = {name: row[name] for name in Announcement.model_fields if name != "importance"}
    if include_importance:
        result["importance"] = row.get("importance", "normal")
    result["version"] = str(result["version"])
    if result["document_version"] is not None:
        result["document_version"] = str(result["document_version"])
    return result


@router.get(
    BASE, response_model=AnnouncementPage, responses=ERRORS, response_model_exclude_unset=True
)
def listing(
    request: Request, project_id: UUID, after: UUID | None = None, include_importance: bool = False
):
    query(request, {"after", "include_importance"})
    work = service(request)
    with work.context(token(request), project_id, True) as (db, params, at, _):
        roles = project_roles(work, db, params)
        can_edit = "PROJECT_MANAGER" in roles
        where = (
            ""
            if can_edit
            else " AND state='published' AND (expires_at IS NULL OR expires_at>:at) AND audience && CAST(:roles AS text[])"
        )
        rows = (
            db.execute(
                text(
                    f"SELECT * FROM {work.ns}.current_project_announcements WHERE project_id=:p AND id>:after {where} ORDER BY id LIMIT 31"
                ),
                params | {"after": after or UUID(int=0), "roles": list(roles), "at": at},
            )
            .mappings()
            .all()
        )
        pref = db.scalar(
            text(
                f"SELECT show_announcements FROM {work.ns}.personal_notice_preferences WHERE project_id=:p AND account_id=:a"
            ),
            params,
        )
        return {
            "can_edit": can_edit,
            "show_announcements": pref is not False,
            "items": [public(r, include_importance) for r in rows[:30]],
            "next_cursor": rows[29]["id"] if len(rows) > 30 else None,
        }


@router.post(BASE + "/preferences", response_model=NoticePreference, responses=ERRORS)
@request_body(max_bytes=128)
def preferences(request: Request, project_id: UUID, body: NoticePreference):
    query(request, set())
    work = service(request)
    with work.context(token(request), project_id, True) as (db, params, _, _visible):
        project_roles(work, db, params)
        db.execute(
            text(
                f"INSERT INTO {work.ns}.personal_notice_preferences VALUES(:p,:a,:show) ON CONFLICT(project_id,account_id) DO UPDATE SET show_announcements=EXCLUDED.show_announcements"
            ),
            params | {"show": body.show_announcements},
        )
        return body


@router.post(BASE, response_model=Announcement, responses=ERRORS, response_model_exclude_unset=True)
@request_body(max_bytes=65536)
def change(
    request: Request, project_id: UUID, body: AnnouncementWrite, include_importance: bool = False
):
    query(request, {"include_importance"})
    work = service(request)
    with work.context(token(request), project_id, True) as (db, params, at, _):
        if "PROJECT_MANAGER" not in project_roles(work, db, params):
            raise AuthError("AUTH_FORBIDDEN", 403)
        submitted = body.model_dump(mode="json")
        if body.importance is None:
            submitted.pop("importance")
        digest = hashlib.sha256(canonical(submitted)).hexdigest()
        table = f"{work.ns}.project_announcement_versions"
        old = (
            db.execute(
                text(
                    f"SELECT * FROM {table} WHERE project_id=:p AND actor=:a AND request_id=:request"
                ),
                params | {"request": body.request_id},
            )
            .mappings()
            .one_or_none()
        )
        if old:
            if old["request_hash"] != digest:
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            return public(old, include_importance)
        if (body.id is None) != (body.expected_version is None):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        previous = None
        if body.id:
            previous = (
                db.execute(
                    text(
                        f"SELECT * FROM {work.ns}.current_project_announcements WHERE project_id=:p AND id=:id"
                    ),
                    params | {"id": body.id},
                )
                .mappings()
                .one_or_none()
            )
            if previous is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            if str(previous["version"]) != body.expected_version:
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
        old_state = previous["state"] if previous else None
        editing = body.action in {"save", "save_and_publish"}
        publishing = body.action in {"publish", "save_and_publish"}
        if editing and old_state == "published":
            raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
        if (
            body.action == "publish"
            and old_state != "draft"
            or body.action == "withdraw"
            and old_state != "published"
        ):
            raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
        fields = body.model_dump(include=set(AnnouncementText.model_fields))
        if not editing:
            fields = {k: previous[k] for k in AnnouncementText.model_fields}
        if publishing and fields["expires_at"] and fields["expires_at"] <= at:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        if fields["document_id"]:
            fields["document_version"] = int(fields["document_version"])
            edition = request.app.state.knowledge.load(
                db, project_id, fields["document_id"], fields["document_version"]
            )
            if publishing and (
                edition["state"] != "effective"
                or at < edition["valid_from"]
                or (edition["valid_until"] is not None and at >= edition["valid_until"])
            ):
                raise AuthError("KNOWLEDGE_STATE_CONFLICT", 409)
        level = previous.get("importance") if previous else None
        if editing and body.importance is not None:
            if not db.scalar(
                text("""SELECT EXISTS(SELECT 1 FROM pg_attribute
                    WHERE attrelid=to_regclass(:t) AND attname='importance' AND NOT attisdropped)"""),
                {"t": table},
            ):
                raise AuthError("AUTHORIZATION_RESOURCE_UNAVAILABLE", 503)
            level = body.importance
        level_column = ",importance" if level is not None else ""
        level_value = ",:importance" if level is not None else ""
        insert = text(f"""INSERT INTO {table}
            (project_id,id,version,title,body,audience,state,expires_at,document_id,document_version,
             actor,occurred_at,request_id,request_hash{level_column})
            VALUES(:p,:id,:v,:title,:body,:audience,:state,:expires_at,:document_id,:document_version,
             :a,:at,:request,:digest{level_value}) RETURNING *""")
        values = (
            params
            | fields
            | {
                "id": body.id or uuid4(),
                "v": int(body.expected_version or 0) + 1,
                "at": at,
                "request": body.request_id,
                "digest": digest,
                "importance": level,
            }
        )
        if body.action == "save_and_publish":
            db.execute(insert, values | {"state": "draft", "request": uuid4()})
            values["v"] += 1
        state = "published" if publishing else "draft" if editing else "withdrawn"
        saved = db.execute(insert, values | {"state": state}).mappings().one()
        return public(saved, include_importance)


def install_announcements(app):
    app.include_router(router, prefix="/api")
    register_request_body(app, "POST", "/api" + BASE, change)
    register_request_body(app, "POST", "/api" + BASE + "/preferences", preferences)
