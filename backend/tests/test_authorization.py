"""T036 actual PostgreSQL + HTTP guards; probe adapters/routes exist ONLY in tests."""

import hashlib
import secrets
from dataclasses import fields
from uuid import UUID, uuid4

import pytest
from fastapi import APIRouter, Request
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from test_authentication import (
    auth_db as auth_db,  # noqa: PLC0414 -- pytest fixture registration
)
from test_authentication import (
    client_for,
    headers,
    login,
)

from citong.api.authentication import register_request_body, request_body
from citong.migrations import migrate
from citong.modules.authorization.models import ResourceFacts, ResourceRef
from citong.modules.authorization.policy import RULES
from citong.modules.authorization.service import Authorization
from citong.modules.identity.authentication import AuthError
from citong.modules.identity.models import MembershipStatus, ProjectRole
from citong.modules.identity.repository import persist_authorization_change

pytestmark = pytest.mark.database


class ProbeAdapter:
    def __init__(self, ns, lock_attempt=None):
        self.ns = ns
        self.lock_attempt = lock_attempt

    def resolve(self, connection, resource_id, *, lock):
        if lock and self.lock_attempt:
            self.lock_attempt.set()
        row = (
            connection.execute(
                text(
                    f"SELECT * FROM {self.ns}.authz_probe WHERE id=:id"
                    + (" FOR UPDATE" if lock else "")
                ),
                {"id": resource_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        values = {f.name: row[f.name] for f in fields(ResourceFacts) if f.name != "ref"}
        for name in (
            "allowed_actions",
            "collectors",
            "submitters",
            "authors",
            "reviewers",
            "executors",
        ):
            values[name] = frozenset(values[name])
        return ResourceFacts(ResourceRef("probe", resource_id), **values)

    def list_ids(self, connection, project_id):
        return (
            connection.execute(
                text(f"SELECT id FROM {self.ns}.authz_probe WHERE project_id=:project ORDER BY id"),
                {"project": project_id},
            )
            .scalars()
            .all()
        )


def add_member(connection, db, name, project, roles):
    member = uuid4()
    connection.execute(
        text(
            f"INSERT INTO {db['ns']}.project_memberships(id,project_id,account_id) VALUES (:id,:project,:account)"
        ),
        {"id": member, "project": db[project], "account": db["ids"][name]},
    )
    actions = [
        "capture.execute",
        "evidence.download",
        "evidence.export",
        "asset.maintain",
        "sop.draft",
        "sop.publish",
        "knowledge.publish",
        "report.draft",
        "report.publish",
    ]
    connection.execute(
        text(
            f"INSERT INTO {db['ns']}.membership_authorization_versions(project_id,membership_id,version,account_id,status_snapshot,role_codes,explicit_actions,changed_by_account_id,reason) VALUES (:project,:member,1,:account,'active',:roles,:actions,:actor,'SIM initial')"
        ),
        {
            "project": db[project],
            "member": member,
            "account": db["ids"][name],
            "roles": roles,
            "actions": actions,
            "actor": db["ids"]["admin"],
        },
    )
    db["members"][name, project] = member


def grant(connection, db, kind, name="user", *, resource=None, actions=None, valid_seconds=3600):
    identity = uuid4()
    connection.execute(
        text(
            f"INSERT INTO {db['ns']}.resource_authorizations(id,project_id,kind,membership_id,account_id,resource_type,resource_id,verification_status,allowed_actions,data_classes,allowed_purposes,proof_reference,verified_by_account_id,valid_from,valid_until) VALUES (:id,:project,:kind,:member,:account,:type,:resource,'verified',:actions,ARRAY['metadata','redacted','restricted'],ARRAY['inspection','review','download','export','analysis','report','knowledge'],'SIM fixture permission',:actor,clock_timestamp()-interval '1 hour',clock_timestamp()+:seconds*interval '1 second')"
        ),
        {
            "id": identity,
            "project": db["project_a"],
            "kind": kind,
            "member": None if kind == "data_use" else db["members"][name, "project_a"],
            "account": None if kind == "data_use" else db["ids"][name],
            "type": "probe" if resource else "project",
            "resource": resource or db["project_a"],
            "actions": actions or list(RULES),
            "actor": db["ids"]["admin"],
            "seconds": valid_seconds,
        },
    )
    return identity


def qualification(connection, db, *, valid_seconds=3600):
    identity = uuid4()
    connection.execute(
        text(
            f"INSERT INTO {db['ns']}.professional_qualifications(id,actor_subject_id,verification_status,scope_codes,proof_reference,verified_by_account_id,valid_from,valid_until) VALUES (:id,:actor,'verified',ARRAY['sim.surface'],'SIM proof only',:verifier,clock_timestamp()-interval '1 hour',clock_timestamp()+:seconds*interval '1 second')"
        ),
        {
            "id": identity,
            "actor": db["ids"]["user_subject"],
            "verifier": db["ids"]["admin"],
            "seconds": valid_seconds,
        },
    )
    connection.execute(
        text(
            f"INSERT INTO {db['ns']}.project_appointments(project_id,actor_subject_id,qualification_id,verification_status,scope_codes,allowed_actions,proof_reference,verified_by_account_id,valid_from,valid_until) VALUES (:project,:actor,:qualification,'verified',ARRAY['sim.surface'],:actions,'SIM appointment only',:verifier,clock_timestamp()-interval '1 hour',clock_timestamp()+interval '1 hour')"
        ),
        {
            "project": db["project_a"],
            "actor": db["ids"]["user_subject"],
            "qualification": identity,
            "actions": [name for name, rule in RULES.items() if rule.professional],
            "verifier": db["ids"]["admin"],
        },
    )
    return identity


@pytest.fixture
def permissions_db(auth_db):
    db = auth_db
    migrate(db["settings"], schema=db["schema"], revision="0007")
    db.update(
        project_a=uuid4(), project_b=uuid4(), resource_a=uuid4(), resource_b=uuid4(), members={}
    )
    with db["engine"].begin() as connection:
        connection.execute(
            text(
                f"UPDATE {db['ns']}.actor_subjects SET identity_state='verified',identity_reference='SIM mapped person' WHERE id=:id"
            ),
            {"id": db["ids"]["user_subject"]},
        )
        for name, subject, kind in (
            ("clone", db["ids"]["user_subject"], "person"),
            ("worker", uuid4(), "service"),
        ):
            if kind == "service":
                connection.execute(
                    text(
                        f"INSERT INTO {db['ns']}.actor_subjects(id,subject_kind) VALUES (:id,'service')"
                    ),
                    {"id": subject},
                )
            db["ids"][name] = uuid4()
            db["ids"][name + "_subject"] = subject
            connection.execute(
                text(
                    f"INSERT INTO {db['ns']}.accounts(id,actor_subject_id,login_handle,display_name) VALUES (:id,:subject,:handle,:handle)"
                ),
                {"id": db["ids"][name], "subject": subject, "handle": "sim_" + name},
            )
            if name == "clone":
                connection.execute(
                    text(
                        f"INSERT INTO {db['ns']}.account_credentials(account_id,password_hash) SELECT :id,password_hash FROM {db['ns']}.account_credentials WHERE account_id=:user"
                    ),
                    {"id": db["ids"][name], "user": db["ids"]["user"]},
                )
        for suffix in ("a", "b"):
            org = uuid4()
            db["org_" + suffix] = org
            connection.execute(
                text(
                    f"INSERT INTO {db['ns']}.organizations(id,code,name) VALUES (:id,:code,:code)"
                ),
                {"id": org, "code": "SIM-ORG-" + suffix},
            )
            connection.execute(
                text(
                    f"INSERT INTO {db['ns']}.projects(id,organization_id,code,name) VALUES (:id,:org,:code,:code)"
                ),
                {"id": db["project_" + suffix], "org": org, "code": "SIM-PROJECT-" + suffix},
            )
        add_member(connection, db, "user", "project_a", ["EXPERT"])
        add_member(connection, db, "user", "project_b", ["VIEWER"])
        add_member(connection, db, "admin", "project_a", ["PROJECT_MANAGER"])
        add_member(connection, db, "clone", "project_a", ["EXPERT"])
        add_member(connection, db, "worker", "project_a", ["VIEWER"])
        connection.execute(
            text(
                f"CREATE TABLE {db['ns']}.authz_probe(id uuid PRIMARY KEY,project_id uuid NOT NULL REFERENCES {db['ns']}.projects(id),version bigint NOT NULL DEFAULT 1,allowed_actions text[] NOT NULL,classification text NOT NULL DEFAULT 'restricted',professional_scope text DEFAULT 'sim.surface',authors_complete boolean DEFAULT true,evidence_ready boolean DEFAULT true,review_ready boolean DEFAULT true,professional_required boolean DEFAULT true,collectors uuid[],submitters uuid[],authors uuid[],reviewers uuid[],executors uuid[],payload text NOT NULL,writes integer NOT NULL DEFAULT 0)"
            )
        )
        for suffix in ("a", "b"):
            connection.execute(
                text(
                    f"INSERT INTO {db['ns']}.authz_probe(id,project_id,allowed_actions,collectors,submitters,authors,reviewers,executors,payload) VALUES (:id,:project,:actions,:actors,:actors,:actors,:actors,:actors,:payload)"
                ),
                {
                    "id": db["resource_" + suffix],
                    "project": db["project_" + suffix],
                    "actions": list(RULES),
                    "actors": [db["ids"]["other_subject"]],
                    "payload": "SIM private data " + suffix,
                },
            )
        for name in ("user", "clone", "admin"):
            for kind in ("access_scope", "assignment"):
                grant(connection, db, kind, name)
        grant(connection, db, "data_use")
        grant(connection, db, "service_scope", "worker")
        qualification(connection, db)
        db["service_token"] = secrets.token_urlsafe(32)
        connection.execute(
            text(
                f"INSERT INTO {db['ns']}.service_credentials(account_id,token_digest,valid_from,valid_until,issued_by_account_id,reason) VALUES (:account,:digest,clock_timestamp()-interval '1 hour',clock_timestamp()+interval '1 hour',:actor,'SIM worker only')"
            ),
            {
                "account": db["ids"]["worker"],
                "digest": hashlib.sha256(db["service_token"].encode()).hexdigest(),
                "actor": db["ids"]["admin"],
            },
        )
    return db


def instance(client, db, lock_attempt=None):
    return Authorization(
        client.app.state.authentication, adapters={"probe": ProbeAdapter(db["ns"], lock_attempt)}
    )


def change_role(connection, db, *, status=MembershipStatus.ACTIVE, roles=(ProjectRole.EXPERT,)):
    return persist_authorization_change(
        connection,
        schema=db["schema"],
        project_id=db["project_a"],
        membership_id=db["members"]["user", "project_a"],
        expected_version=1,
        status=status,
        role_codes=roles,
        explicit_actions=(),
        changed_by_account_id=db["ids"]["admin"],
        reason="SIM current authorization change",
    )


def guarded(client, db, action, *, name="user", lock_attempt=None):
    value = client.cookies.get("citong_dev_session")
    ref = ResourceRef("probe", db["resource_a"])
    return instance(client, db, lock_attempt).resources(
        value, db["project_a"], action, (ref,), expected_versions={ref: 1}
    )


def test_migration_adjacent_and_input_defaults(auth_db):
    db = auth_db
    migrate(db["settings"], schema=db["schema"], revision="0007")
    with db["engine"].begin() as c:
        row = c.execute(
            text(
                f"INSERT INTO {db['ns']}.professional_qualifications(actor_subject_id) VALUES (:actor) RETURNING verification_status"
            ),
            {"actor": db["ids"]["user_subject"]},
        ).scalar_one()
        assert row == "pending"
    with pytest.raises(IntegrityError), db["engine"].begin() as c:
        c.execute(
            text(
                f"INSERT INTO {db['ns']}.professional_qualifications(actor_subject_id,verification_status) VALUES (:actor,'verified')"
            ),
            {"actor": db["ids"]["user_subject"]},
        )
    migrate(
        db["settings"],
        schema=db["schema"],
        direction="downgrade",
        revision="0006",
        allow_test_downgrade=True,
    )
    migrate(db["settings"], schema=db["schema"], revision="0007")


def test_real_project_api_and_signed_cursor_scope(permissions_db):
    db = permissions_db
    with client_for(db) as client:
        assert client.get("/api/projects").status_code == 401
        login(client, db)
        response = client.get("/api/projects?limit=1")
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert len(response.json()["items"]) == 1
        cursor = response.json()["next_cursor"]
        assert cursor
        assert len(client.get("/api/projects", params={"cursor": cursor}).json()["items"]) == 1
        a = client.get(f"/api/projects/{db['project_a']}/capabilities").json()
        b = client.get(f"/api/projects/{db['project_b']}/capabilities").json()
        assert "reviews" in a["navigation_keys"] and "reviews" not in b["navigation_keys"]
        assert a["authorization_version"] == "1" and a["resource_action_evaluation"] == "required"
        assert client.get(f"/api/projects/{uuid4()}/capabilities").status_code == 404
        login(client, db, name="other")
        assert client.get("/api/projects").json()["items"] == []
        assert client.get("/api/projects", params={"cursor": cursor}).status_code == 422
        assert client.get(f"/api/projects/{db['project_a']}/capabilities").status_code == 404


@pytest.mark.parametrize("scope", ["member", "account", "subject", "organization", "project"])
def test_current_disable_removes_navigation_and_access(permissions_db, scope):
    db = permissions_db
    with client_for(db) as client:
        login(client, db)
        with db["engine"].begin() as c:
            if scope == "member":
                change_role(c, db, status=MembershipStatus.REVOKED, roles=())
            elif scope == "account":
                c.execute(
                    text(
                        f"UPDATE {db['ns']}.accounts SET status='disabled',security_version=security_version+1 WHERE id=:id"
                    ),
                    {"id": db["ids"]["user"]},
                )
            elif scope == "subject":
                c.execute(
                    text(f"UPDATE {db['ns']}.actor_subjects SET status='disabled' WHERE id=:id"),
                    {"id": db["ids"]["user_subject"]},
                )
            elif scope == "organization":
                c.execute(
                    text(f"UPDATE {db['ns']}.organizations SET status='suspended' WHERE id=:id"),
                    {"id": db["org_a"]},
                )
            else:
                c.execute(
                    text(f"UPDATE {db['ns']}.projects SET status='suspended' WHERE id=:id"),
                    {"id": db["project_a"]},
                )
        assert client.get(f"/api/projects/{db['project_a']}/capabilities").status_code in (401, 404)
        with pytest.raises(AuthError), guarded(client, db, "review.decide"):
            pytest.fail("disabled authority passed")


def test_cross_project_details_bulk_download_and_export_are_atomic(permissions_db):
    db = permissions_db
    with client_for(db) as client:
        login(client, db)
        authz = instance(client, db)
        value = client.cookies.get("citong_dev_session")
        for action in ("evidence.read", "evidence.download", "evidence.export"):
            with (
                pytest.raises(AuthError) as caught,
                authz.resources(
                    value,
                    db["project_a"],
                    action,
                    (
                        ResourceRef("probe", db["resource_a"]),
                        ResourceRef("probe", db["resource_b"]),
                    ),
                ),
            ):
                pytest.fail("mixed-project callback must never run")
            assert caught.value.status == 404
        with db["engine"].connect() as c:
            assert (
                c.execute(text(f"SELECT sum(writes) FROM {db['ns']}.authz_probe")).scalar_one() == 0
            )
            assert (
                c.execute(
                    text(
                        f"SELECT count(*) FROM {db['ns']}.authorization_events WHERE outcome='deny'"
                    )
                ).scalar_one()
                == 3
            )


def test_list_scope_filtered_before_limit_and_no_hidden_count(permissions_db):
    db = permissions_db
    hidden = UUID(int=1)
    with db["engine"].begin() as c:
        c.execute(
            text(
                f"INSERT INTO {db['ns']}.authz_probe SELECT :id,project_id,version,allowed_actions,classification,professional_scope,authors_complete,evidence_ready,review_ready,professional_required,collectors,submitters,authors,reviewers,executors,'SIM hidden payload',0 FROM {db['ns']}.authz_probe WHERE id=:source"
            ),
            {"id": hidden, "source": db["resource_a"]},
        )
        c.execute(
            text(
                f"UPDATE {db['ns']}.resource_authorizations SET revoked_at=clock_timestamp() WHERE kind='access_scope' AND account_id=:account"
            ),
            {"account": db["ids"]["user"]},
        )
        grant(c, db, "access_scope", resource=db["resource_a"])
    with client_for(db) as client:
        login(client, db)
        result = instance(client, db).visible_resources(
            client.cookies.get("citong_dev_session"),
            db["project_a"],
            "evidence.read",
            "probe",
            limit=1,
        )
        assert [r.resource.ref.id for r in result] == [db["resource_a"]]


@pytest.mark.parametrize(
    "action",
    [
        "review.accept",
        "review.evidence.request",
        "review.decide",
        "sop.review",
        "knowledge.review",
        "report.review",
        "evidence.read",
        "evidence.download",
        "evidence.export",
        "analysis.request",
        "report.publish",
    ],
)
def test_authorized_positive_controls_and_exact_context(permissions_db, action):
    db = permissions_db
    with client_for(db) as client:
        login(client, db)
        with guarded(client, db, action) as (c, decisions):
            assert len(decisions) == 1 and decisions[0].input_record_ids
            assert decisions[0].principal.actor_subject_id == db["ids"]["user_subject"]
            c.execute(
                text(f"UPDATE {db['ns']}.authz_probe SET writes=writes+1 WHERE id=:id"),
                {"id": db["resource_a"]},
            )
        with db["engine"].connect() as c:
            row = c.execute(
                text(
                    f"SELECT decision_context FROM {db['ns']}.authorization_events WHERE outcome='allow'"
                )
            ).scalar_one()
            assert row[0]["authorization_version"] == "1" and row[0]["resource_version"] == "1"
            assert row[0]["input_record_ids"]


@pytest.mark.parametrize(
    "field,action",
    [
        ("collectors", "review.decide"),
        ("submitters", "review.decide"),
        ("authors", "sop.review"),
        ("authors", "knowledge.review"),
        ("authors", "report.review"),
        ("collectors", "report.review"),
        ("reviewers", "report.publish"),
    ],
)
def test_stable_actor_self_review_including_second_account(permissions_db, field, action):
    db = permissions_db
    with db["engine"].begin() as c:
        c.execute(
            text(f"UPDATE {db['ns']}.authz_probe SET {field}=:actors WHERE id=:id"),
            {"actors": [db["ids"]["user_subject"]], "id": db["resource_a"]},
        )
    with client_for(db) as client:
        login(client, db, name="clone")
        with pytest.raises(AuthError) as caught, guarded(client, db, action):
            pytest.fail("same person second account passed")
        assert caught.value.status == 403


@pytest.mark.parametrize(
    "missing",
    [
        "identity",
        "qualification",
        "appointment",
        "assignment",
        "data_use",
        "scope",
        "lineage",
        "evidence",
        "version",
    ],
)
def test_missing_current_professional_inputs_fail_closed(permissions_db, missing):
    db = permissions_db
    with db["engine"].begin() as c:
        if missing == "identity":
            c.execute(
                text(
                    f"UPDATE {db['ns']}.actor_subjects SET identity_state='unverified' WHERE id=:id"
                ),
                {"id": db["ids"]["user_subject"]},
            )
        elif missing in ("qualification", "appointment"):
            table = (
                "professional_qualifications"
                if missing == "qualification"
                else "project_appointments"
            )
            c.execute(text(f"UPDATE {db['ns']}.{table} SET revoked_at=clock_timestamp()"))
        elif missing in ("assignment", "data_use", "scope"):
            kind = "access_scope" if missing == "scope" else missing
            c.execute(
                text(
                    f"UPDATE {db['ns']}.resource_authorizations SET revoked_at=clock_timestamp() WHERE kind=:kind"
                ),
                {"kind": kind},
            )
        elif missing == "lineage":
            c.execute(text(f"UPDATE {db['ns']}.authz_probe SET authors_complete=false"))
        elif missing == "evidence":
            c.execute(text(f"UPDATE {db['ns']}.authz_probe SET evidence_ready=false"))
        else:
            c.execute(text(f"UPDATE {db['ns']}.authz_probe SET version=2"))
    with client_for(db) as client:
        login(client, db)
        with pytest.raises(AuthError), guarded(client, db, "review.decide"):
            pytest.fail("missing input allowed")


def test_viewer_explicit_action_cannot_override_role_and_sop_publish_is_explicit(permissions_db):
    db = permissions_db
    with client_for(db) as client:
        login(client, db)
        with db["engine"].begin() as c:
            change_role(c, db, roles=(ProjectRole.VIEWER,))
        with pytest.raises(AuthError), guarded(client, db, "evidence.download"):
            pytest.fail("viewer granted download")
        login(client, db, name="admin")
        with guarded(client, db, "sop.publish"):
            pass
        with db["engine"].begin() as c:
            persist_authorization_change(
                c,
                schema=db["schema"],
                project_id=db["project_a"],
                membership_id=db["members"]["admin", "project_a"],
                expected_version=1,
                status=MembershipStatus.ACTIVE,
                role_codes=(ProjectRole.PROJECT_MANAGER,),
                explicit_actions=(),
                changed_by_account_id=db["ids"]["other"],
                reason="SIM withdraw publication",
            )
        with pytest.raises(AuthError), guarded(client, db, "sop.publish"):
            pytest.fail("implicit manager publication")


def test_service_job_intersection_and_no_professional_impersonation(permissions_db):
    db = permissions_db
    ref = ResourceRef("probe", db["resource_a"])
    with client_for(db) as client:
        authz = instance(client, db)
        args = (db["service_token"], db["ids"]["user"], db["project_a"], "analysis.request", (ref,))
        with authz.job_resources(*args, expected_versions={ref: 1}):
            pass
        for action in ("review.decide", "report.publish", "followup.close.professional"):
            with (
                pytest.raises(AuthError),
                authz.job_resources(
                    db["service_token"],
                    db["ids"]["user"],
                    db["project_a"],
                    action,
                    (ref,),
                    expected_versions={ref: 1},
                ),
            ):
                pytest.fail("service signoff")
        with db["engine"].begin() as c:
            change_role(c, db, status=MembershipStatus.REVOKED, roles=())
        with pytest.raises(AuthError), authz.job_resources(*args, expected_versions={ref: 1}):
            pytest.fail("stale initiator authority")


def test_http_business_csrf_and_separate_streaming_budget(permissions_db):
    db = permissions_db
    with client_for(db) as client:
        login_csrf = login(client, db)
        app = client.app

        test_router = APIRouter()

        @test_router.post("/test-only-upload")
        @request_body(max_bytes=65536, media_types=("application/octet-stream",), streaming=True)
        async def upload(request: Request):
            with guarded(client, db, "evidence.read"):
                data = await request.body()
                return {"received": len(data)}

        app.include_router(test_router, prefix="/api")
        register_request_body(app, "POST", "/api/test-only-upload", upload)

        @app.post("/api/test-only-unregistered")
        def unregistered():
            return {"must_not_run": True}

        payload = b"x" * 32768
        assert (
            client.post(
                "/api/test-only-upload",
                content=payload,
                headers={"Content-Type": "application/octet-stream"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/test-only-upload",
                content=payload,
                headers=headers(login_csrf, origin="https://wrong.invalid")
                | {"Content-Type": "application/octet-stream"},
            ).status_code
            == 403
        )
        good = headers(login_csrf) | {"Content-Type": "application/octet-stream"}
        result = client.post("/api/test-only-upload", content=payload, headers=good)
        assert result.status_code == 200 and result.json() == {"received": 32768}
        assert (
            client.post("/api/test-only-upload", content=b"x" * 65537, headers=good).status_code
            == 413
        )
        assert (
            client.post(
                "/api/test-only-unregistered", json={}, headers=headers(login_csrf)
            ).status_code
            == 503
        )


def test_no_domain_fallback_and_denial_audit_survives_rollback(permissions_db):
    db = permissions_db
    with client_for(db) as client:
        login(client, db)
        assert client.app.state.authorization.adapters == {}
        assert not any(
            "test-only" in path for path in client.get("/api/openapi.json").json()["paths"]
        )
        with pytest.raises(AuthError), guarded(client, db, "review.decide") as (c, _):
            c.execute(text(f"UPDATE {db['ns']}.authz_probe SET writes=10"))
            raise AuthError("AUTH_FORBIDDEN", 403)
        with db["engine"].connect() as c:
            assert (
                c.execute(text(f"SELECT sum(writes) FROM {db['ns']}.authz_probe")).scalar_one() == 0
            )
            outcomes = (
                c.execute(text(f"SELECT outcome FROM {db['ns']}.authorization_events"))
                .scalars()
                .all()
            )
            assert outcomes == ["deny"]


@pytest.mark.parametrize(
    "role,action,classification,allowed",
    [
        (ProjectRole.INSPECTOR, "capture.execute", "restricted", True),
        (ProjectRole.INSPECTOR, "observation.submit", "restricted", True),
        (ProjectRole.INSPECTOR, "review.decide", "restricted", False),
        (ProjectRole.PROJECT_MANAGER, "review.decide", "restricted", False),
        (ProjectRole.PROJECT_MANAGER, "followup.close.administrative", "restricted", False),
        (ProjectRole.PROJECT_MANAGER, "report.publish", "restricted", True),
        (ProjectRole.VIEWER, "report.published.read", "redacted", True),
        (ProjectRole.VIEWER, "evidence.read", "restricted", False),
        (ProjectRole.KNOWLEDGE_MANAGER, "knowledge.search", "metadata", True),
        (ProjectRole.KNOWLEDGE_MANAGER, "review.decide", "restricted", False),
    ],
)
def test_t005_execution_read_and_signoff_role_boundaries(
    permissions_db, role, action, classification, allowed
):
    db = permissions_db
    with db["engine"].begin() as c:
        change_role(c, db, roles=(role,))
        c.execute(
            text(f"UPDATE {db['ns']}.authz_probe SET classification=:classification"),
            {"classification": classification},
        )
    with client_for(db) as client:
        login(client, db)
        if allowed:
            with guarded(client, db, action):
                pass
        else:
            with pytest.raises(AuthError), guarded(client, db, action):
                pytest.fail("role cannot acquire another role's authority")


@pytest.mark.parametrize("action", ["evidence.read", "review.decide"])
def test_platform_admin_without_membership_cannot_access_project(permissions_db, action):
    db = permissions_db
    with client_for(db) as client:
        login(client, db, name="other")
        with pytest.raises(AuthError) as caught, guarded(client, db, action):
            pytest.fail("platform privileges crossed project boundary")
        assert caught.value.status == 404


@pytest.mark.parametrize(
    "missing",
    ["review", "reviewers", "purpose", "assignment_action", "scope_class", "qualification_scope"],
)
def test_exact_publish_and_input_scopes_are_required(permissions_db, missing):
    db = permissions_db
    action = "review.decide"
    with db["engine"].begin() as c:
        if missing in ("review", "reviewers"):
            action = "sop.publish"
            sql = "review_ready=false" if missing == "review" else "reviewers=ARRAY[]::uuid[]"
            c.execute(text(f"UPDATE {db['ns']}.authz_probe SET {sql}"))
        elif missing == "purpose":
            c.execute(
                text(
                    f"UPDATE {db['ns']}.resource_authorizations SET revoked_at=clock_timestamp() WHERE kind='data_use'"
                )
            )
            record = grant(c, db, "data_use")
            # An immutable cloned replacement is restricted to training, not review.
            c.execute(
                text(
                    f"UPDATE {db['ns']}.resource_authorizations SET revoked_at=clock_timestamp() WHERE id=:id"
                ),
                {"id": record},
            )
            c.execute(
                text(
                    f"INSERT INTO {db['ns']}.resource_authorizations (project_id,kind,resource_type,resource_id,verification_status,allowed_actions,data_classes,allowed_purposes,proof_reference,verified_by_account_id,valid_from,valid_until) SELECT project_id,kind,resource_type,resource_id,verification_status,allowed_actions,data_classes,ARRAY['training'],proof_reference,verified_by_account_id,valid_from,valid_until FROM {db['ns']}.resource_authorizations WHERE id=:id"
                ),
                {"id": record},
            )
        elif missing == "assignment_action":
            c.execute(
                text(
                    f"UPDATE {db['ns']}.resource_authorizations SET revoked_at=clock_timestamp() WHERE kind='assignment'"
                )
            )
            grant(c, db, "assignment", actions=["review.accept"])
        elif missing == "scope_class":
            c.execute(text(f"UPDATE {db['ns']}.authz_probe SET classification='unknown'"))
        else:
            c.execute(
                text(
                    f"UPDATE {db['ns']}.authz_probe SET professional_scope='outside.qualification'"
                )
            )
    with client_for(db) as client:
        login(client, db, name="admin" if action == "sop.publish" else "user")
        with pytest.raises(AuthError), guarded(client, db, action):
            pytest.fail("incomplete or mismatched authority inputs allowed")
