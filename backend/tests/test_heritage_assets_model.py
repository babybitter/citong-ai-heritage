"""T031 PostgreSQL asset identity, history and project-boundary tests."""

import os
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from citong.infrastructure.database import isolated_test_schema
from citong.migrations import migrate
from citong.modules.assets.repository import get_asset_revision, get_current_asset
from citong.modules.identity.models import MembershipStatus
from citong.modules.identity.repository import persist_authorization_change
from citong.settings import Settings

pytestmark = pytest.mark.database


@pytest.fixture
def assets_database():
    env = os.environ.get("CITONG_TEST_ENV_FILE")
    if not env:
        pytest.skip("Asset integration requires explicit PostgreSQL CITONG_TEST_ENV_FILE")
    settings = Settings(_env_file=env)
    with isolated_test_schema(settings) as (schema, engine):
        migrate(settings, schema=schema, revision="0005")
        ns = f'"{schema}"'
        ids = {k: uuid4() for k in ("org", "actor", "account", "a", "b", "ma", "mb", "place")}
        with engine.begin() as c:
            c.execute(
                text(
                    f"INSERT INTO {ns}.organizations(id,code,name) VALUES (:id,'SIM-ORG','SIM organization')"
                ),
                {"id": ids["org"]},
            )
            c.execute(
                text(f"INSERT INTO {ns}.actor_subjects(id,subject_kind) VALUES (:id,'person')"),
                {"id": ids["actor"]},
            )
            c.execute(
                text(
                    f"INSERT INTO {ns}.accounts(id,actor_subject_id,login_handle,display_name) VALUES (:id,:actor,'sim_asset_author','SIM asset author')"
                ),
                {"id": ids["account"], "actor": ids["actor"]},
            )
            for suffix in ("a", "b"):
                c.execute(
                    text(
                        f"INSERT INTO {ns}.projects(id,organization_id,code,name) VALUES (:id,:org,:code,:code)"
                    ),
                    {"id": ids[suffix], "org": ids["org"], "code": "SIM-PROJECT-" + suffix},
                )
                c.execute(
                    text(
                        f"INSERT INTO {ns}.project_memberships(id,project_id,account_id) VALUES (:id,:project,:account)"
                    ),
                    {"id": ids["m" + suffix], "project": ids[suffix], "account": ids["account"]},
                )
                c.execute(
                    text(
                        f"INSERT INTO {ns}.membership_authorization_versions(project_id,membership_id,version,account_id,status_snapshot,role_codes,changed_by_account_id,reason) VALUES (:project,:member,1,:account,'active',ARRAY['PROJECT_MANAGER'],:account,'SIM authorization')"
                    ),
                    {
                        "project": ids[suffix],
                        "member": ids["m" + suffix],
                        "account": ids["account"],
                    },
                )
            c.execute(
                text(f"INSERT INTO {ns}.heritage_places(id) VALUES (:id)"), {"id": ids["place"]}
            )
        yield ns, engine, ids


def new_asset(
    c,
    ns,
    ids,
    kind,
    *,
    project="a",
    parent=None,
    code=None,
    status="draft",
    location=None,
    verified="unknown",
    recapture=None,
    member=None,
):
    asset = uuid4()
    code = code or kind.upper() + "-" + asset.hex[:8].upper()
    c.execute(
        text(
            f"INSERT INTO {ns}.heritage_assets(id,project_id,code,kind,place_id) VALUES (:id,:project,:code,:kind,:place)"
        ),
        {
            "id": asset,
            "project": ids[project],
            "code": code,
            "kind": kind,
            "place": ids["place"] if kind == "site" else None,
        },
    )
    c.execute(
        text(
            f"INSERT INTO {ns}.heritage_asset_versions(project_id,asset_id,version,kind,name,status,parent_id,parent_version,parent_kind,location_description,location_verification,recapture_requirements,source_kind,source_reference,changed_by_account_id,changed_by_membership_id,changed_by_authorization_version,reason) VALUES (:project,:id,1,:kind,:name,:status,:parent,:pv,:pk,:location,:verified,:recapture,'design_fixture','T031-isolated-fixture',:account,:member,1,'SIM initial version')"
        ),
        {
            "project": ids[project],
            "id": asset,
            "kind": kind,
            "name": "SIM " + kind,
            "status": status,
            "parent": parent[0] if parent else None,
            "pv": parent[1] if parent else None,
            "pk": parent[2] if parent else None,
            "location": location,
            "verified": verified,
            "recapture": recapture,
            "account": ids["account"],
            "member": member or ids["m" + project],
        },
    )
    return asset, 1, kind


def clone_revision(c, ns, ids, asset, version, name, status=None):
    c.execute(
        text(
            f"UPDATE {ns}.heritage_assets SET current_version=:version WHERE project_id=:project AND id=:id"
        ),
        {"version": version, "project": ids["a"], "id": asset},
    )
    c.execute(
        text(
            f"INSERT INTO {ns}.heritage_asset_versions(project_id,asset_id,version,kind,name,status,parent_id,parent_version,parent_kind,location_description,location_verification,recapture_requirements,source_kind,source_reference,changed_by_account_id,changed_by_membership_id,changed_by_authorization_version,reason) SELECT project_id,asset_id,:version,kind,:name,coalesce(:status,status),parent_id,parent_version,parent_kind,location_description,location_verification,recapture_requirements,source_kind,source_reference,changed_by_account_id,changed_by_membership_id,changed_by_authorization_version,'SIM revision' FROM {ns}.heritage_asset_versions WHERE project_id=:project AND asset_id=:id AND version=1"
        ),
        {"version": version, "name": name, "status": status, "project": ids["a"], "id": asset},
    )


def test_optional_building_and_shared_physical_place(assets_database):
    ns, engine, ids = assets_database
    with engine.begin() as c:
        site_a = new_asset(c, ns, ids, "site")
        site_b = new_asset(c, ns, ids, "site", project="b")
        component = new_asset(c, ns, ids, "component", parent=site_a)
        point = new_asset(
            c,
            ns,
            ids,
            "point",
            parent=component,
            status="active",
            location="SIM carved border center",
            verified="confirmed",
            recapture="SIM retain whole border; record lighting and view direction",
        )
    with engine.connect() as c:
        assert (
            c.execute(
                text(f"SELECT count(*) FROM {ns}.heritage_assets WHERE place_id=:place"),
                {"place": ids["place"]},
            ).scalar_one()
            == 2
        )
        assert (
            c.execute(
                text(f"SELECT count(*) FROM {ns}.heritage_assets WHERE kind='building'")
            ).scalar_one()
            == 0
        )
        assert (
            c.execute(
                text(f"SELECT parent_id FROM {ns}.heritage_asset_versions WHERE asset_id=:id"),
                {"id": point[0]},
            ).scalar_one()
            == component[0]
        )
        assert site_b[0] != site_a[0]


def test_cross_project_parent_and_author_rejected(assets_database):
    ns, engine, ids = assets_database
    with engine.begin() as c:
        site_a = new_asset(c, ns, ids, "site")
        site_b = new_asset(c, ns, ids, "site", project="b")
    with pytest.raises(IntegrityError), engine.begin() as c:
        new_asset(c, ns, ids, "point", project="b", parent=site_a)
    with pytest.raises(IntegrityError), engine.begin() as c:
        new_asset(c, ns, ids, "component", project="b", parent=site_b, member=ids["ma"])


def test_typed_hierarchy_null_parent_and_unconfirmed_active_point_rejected(assets_database):
    ns, engine, ids = assets_database
    with engine.begin() as c:
        site = new_asset(c, ns, ids, "site")
        point = new_asset(c, ns, ids, "point", parent=site)
    for kind, parent, status in [
        ("component", point, "draft"),
        ("building", None, "draft"),
        ("component", (site[0], 1, None), "draft"),
        ("point", site, "active"),
        ("point", (site[0], None, "site"), "draft"),
        ("point", (site[0], 999, "site"), "draft"),
    ]:
        with pytest.raises(IntegrityError), engine.begin() as c:
            new_asset(c, ns, ids, kind, parent=parent, status=status)


def test_self_reference_is_rejected(assets_database):
    ns, engine, ids = assets_database
    with engine.begin() as c:
        site = new_asset(c, ns, ids, "site")
        component = new_asset(c, ns, ids, "component", parent=site)
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(
            text(f"UPDATE {ns}.heritage_assets SET current_version=2 WHERE id=:id"),
            {"id": component[0]},
        )
        c.execute(
            text(
                f"INSERT INTO {ns}.heritage_asset_versions(project_id,asset_id,version,kind,name,status,parent_id,parent_version,parent_kind,source_kind,source_reference,changed_by_account_id,changed_by_membership_id,changed_by_authorization_version,reason) SELECT project_id,asset_id,2,kind,name,status,asset_id,1,kind,source_kind,source_reference,changed_by_account_id,changed_by_membership_id,1,'SIM forbidden self parent' FROM {ns}.heritage_asset_versions WHERE asset_id=:id AND version=1"
            ),
            {"id": component[0]},
        )


def test_archive_preserves_exact_history_and_reader_scope(assets_database):
    ns, engine, ids = assets_database
    with engine.begin() as c:
        site = new_asset(c, ns, ids, "site")
        point = new_asset(c, ns, ids, "point", parent=site)
    with engine.begin() as c:
        clone_revision(c, ns, ids, site[0], 2, "SIM stopped site", "inactive")
        clone_revision(c, ns, ids, site[0], 3, "SIM archived site", "archived")
    with engine.connect() as c:
        current = get_current_asset(c, schema=ns.strip('"'), project_id=ids["a"], asset_id=site[0])
        old = get_asset_revision(
            c, schema=ns.strip('"'), project_id=ids["a"], asset_id=site[0], version=1
        )
        assert current.version == 3 and current.status == "archived"
        assert old.version == 1 and old.name == "SIM site"
        assert (
            get_asset_revision(
                c, schema=ns.strip('"'), project_id=ids["b"], asset_id=site[0], version=1
            )
            is None
        )
        child = get_current_asset(c, schema=ns.strip('"'), project_id=ids["a"], asset_id=point[0])
        assert child.parent_id == site[0] and child.parent_version == 1
        # Keeping a historical parent does not authorize new capture under it.
        with pytest.raises(ValueError, match="positive_exact_asset_version"):
            get_asset_revision(
                c, schema=ns.strip('"'), project_id=ids["a"], asset_id=site[0], version=True
            )


def test_author_account_and_authorization_snapshot_must_match(assets_database):
    ns, engine, ids = assets_database
    other = uuid4()
    with engine.begin() as c:
        c.execute(
            text(
                f"INSERT INTO {ns}.accounts(id,actor_subject_id,login_handle,display_name) VALUES (:id,:actor,'sim_other_asset_account','SIM other account')"
            ),
            {"id": other, "actor": ids["actor"]},
        )
        site = new_asset(c, ns, ids, "site")
    mismatched = dict(ids, account=other)
    with pytest.raises(IntegrityError), engine.begin() as c:
        new_asset(c, ns, mismatched, "component", parent=site)
    with engine.begin() as c:
        persist_authorization_change(
            c,
            schema=ns.strip('"'),
            project_id=ids["a"],
            membership_id=ids["ma"],
            expected_version=1,
            status=MembershipStatus.REVOKED,
            role_codes=(),
            explicit_actions=(),
            changed_by_account_id=ids["account"],
            reason="SIM revoked",
        )
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(
            text(f"UPDATE {ns}.heritage_assets SET current_version=2 WHERE id=:id"), {"id": site[0]}
        )
        c.execute(
            text(
                f"INSERT INTO {ns}.heritage_asset_versions(project_id,asset_id,version,kind,name,status,source_kind,source_reference,changed_by_account_id,changed_by_membership_id,changed_by_authorization_version,reason) SELECT project_id,asset_id,2,kind,name,status,source_kind,source_reference,changed_by_account_id,changed_by_membership_id,2,'SIM revoked version as active' FROM {ns}.heritage_asset_versions WHERE asset_id=:id AND version=1"
            ),
            {"id": site[0]},
        )
    with engine.connect() as c:
        assert (
            c.execute(
                text(
                    f"SELECT changed_by_authorization_version FROM {ns}.heritage_asset_versions WHERE asset_id=:id"
                ),
                {"id": site[0]},
            ).scalar_one()
            == 1
        )


def test_rename_preserves_id_code_and_exact_old_parent_version(assets_database):
    ns, engine, ids = assets_database
    with engine.begin() as c:
        site = new_asset(c, ns, ids, "site", code="SITE-001")
        component = new_asset(c, ns, ids, "component", parent=site, code="COMP-001")
        point = new_asset(c, ns, ids, "point", parent=component)
    with engine.begin() as c:
        clone_revision(c, ns, ids, component[0], 2, "SIM renamed component")
    with engine.connect() as c:
        names = c.execute(
            text(
                f"SELECT version,name FROM {ns}.heritage_asset_versions WHERE asset_id=:id ORDER BY version"
            ),
            {"id": component[0]},
        ).all()
        assert names == [(1, "SIM component"), (2, "SIM renamed component")]
        assert (
            c.execute(
                text(f"SELECT code FROM {ns}.heritage_assets WHERE id=:id"), {"id": component[0]}
            ).scalar_one()
            == "COMP-001"
        )
        assert c.execute(
            text(
                f"SELECT p.parent_version, parent.name FROM {ns}.heritage_asset_versions p JOIN {ns}.heritage_asset_versions parent ON parent.project_id=p.project_id AND parent.asset_id=p.parent_id AND parent.version=p.parent_version WHERE p.asset_id=:id"
            ),
            {"id": point[0]},
        ).one() == (1, "SIM component")


def test_identity_and_history_cannot_be_replaced(assets_database):
    ns, engine, ids = assets_database
    with engine.begin() as c:
        site = new_asset(c, ns, ids, "site", code="SITE-001")
    for sql in [
        f"UPDATE {ns}.heritage_assets SET code='REPLACED' WHERE id=:id",
        f"DELETE FROM {ns}.heritage_assets WHERE id=:id",
        f"UPDATE {ns}.heritage_asset_versions SET name='changed' WHERE asset_id=:id",
        f"DELETE FROM {ns}.heritage_asset_versions WHERE asset_id=:id",
    ]:
        with pytest.raises(IntegrityError), engine.begin() as c:
            c.execute(text(sql), {"id": site[0]})
    with pytest.raises(IntegrityError), engine.begin() as c:
        new_asset(c, ns, ids, "site", code="SITE-001")


def test_missing_middle_revision_rejected_but_contiguous_batch_allowed(assets_database):
    ns, engine, ids = assets_database
    with engine.begin() as c:
        site = new_asset(c, ns, ids, "site")
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(
            text(f"UPDATE {ns}.heritage_assets SET current_version=2 WHERE id=:id"), {"id": site[0]}
        )
        clone_revision(c, ns, ids, site[0], 3, "SIM missing middle")
    with engine.begin() as c:
        clone_revision(c, ns, ids, site[0], 2, "SIM version two")
        clone_revision(c, ns, ids, site[0], 3, "SIM version three")
    with engine.connect() as c:
        assert c.execute(
            text(
                f"SELECT version FROM {ns}.heritage_asset_versions WHERE asset_id=:id ORDER BY version"
            ),
            {"id": site[0]},
        ).scalars().all() == [1, 2, 3]


@pytest.mark.parametrize(
    ("location", "recapture"),
    [
        (None, "SIM requirements"),
        ("   ", "SIM requirements"),
        ("SIM location", None),
        ("SIM location", "   "),
    ],
)
def test_active_point_requires_nonempty_location_and_recapture(
    assets_database, location, recapture
):
    ns, engine, ids = assets_database
    with engine.begin() as c:
        site = new_asset(c, ns, ids, "site")
    with pytest.raises(IntegrityError), engine.begin() as c:
        new_asset(
            c,
            ns,
            ids,
            "point",
            parent=site,
            status="active",
            verified="confirmed",
            location=location,
            recapture=recapture,
        )


def test_physical_place_identity_is_immutable(assets_database):
    ns, engine, ids = assets_database
    for sql in [
        f"UPDATE {ns}.heritage_places SET created_at=created_at+interval '1 second' WHERE id=:id",
        f"DELETE FROM {ns}.heritage_places WHERE id=:id",
    ]:
        with pytest.raises(IntegrityError), engine.begin() as c:
            c.execute(text(sql), {"id": ids["place"]})


def test_asset_migration_roundtrip_preserves_upstream_identity(assets_database):
    ns, engine, ids = assets_database
    schema = ns.strip('"')
    settings = Settings(_env_file=os.environ["CITONG_TEST_ENV_FILE"])
    with engine.begin() as c:
        new_asset(c, ns, ids, "site")
    migrate(
        settings, schema=schema, direction="downgrade", revision="0004", allow_test_downgrade=True
    )
    with engine.connect() as c:
        assert (
            c.execute(
                text("SELECT to_regclass(:table)"), {"table": f"{schema}.heritage_assets"}
            ).scalar_one()
            is None
        )
        assert (
            c.execute(
                text(f"SELECT id FROM {ns}.accounts WHERE id=:id"), {"id": ids["account"]}
            ).scalar_one()
            == ids["account"]
        )
        assert (
            c.execute(text(f"SELECT version_num FROM {ns}.alembic_version")).scalar_one() == "0004"
        )
    migrate(settings, schema=schema, revision="0005")
    with engine.connect() as c:
        assert c.execute(text(f"SELECT count(*) FROM {ns}.heritage_assets")).scalar_one() == 0
        assert c.execute(text(f"SELECT count(*) FROM {ns}.auth_sessions")).scalar_one() == 0
        assert (
            c.execute(text(f"SELECT version_num FROM {ns}.alembic_version")).scalar_one() == "0005"
        )
