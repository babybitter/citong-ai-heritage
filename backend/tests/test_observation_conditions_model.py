"""Real PostgreSQL observation/relationship invariants; all records are SIM drafts."""

import hashlib
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier, Event
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from test_heritage_assets_model import assets_database as _asset_fixture
from test_heritage_assets_model import new_asset

from citong.migrations import migrate
from citong.modules.observations.models import (
    AssetReference,
    Author,
    ObservationInput,
    TargetCondition,
    VersionConflict,
)
from citong.modules.observations.repository import (
    _new_condition,
    add_candidate,
    associate,
    correct_association,
    create_condition,
    create_observation,
    get_revision,
    read_event,
    restructure,
    revise_condition,
    revise_observation,
    unlink,
)
from citong.settings import Settings

pytestmark = pytest.mark.database

# Register the imported real PostgreSQL fixture explicitly for pytest.
assets_database = _asset_fixture


@pytest.fixture
def graph(assets_database):
    ns, engine, ids = assets_database
    schema = ns.strip('"')
    settings = Settings(_env_file=os.environ["CITONG_TEST_ENV_FILE"])
    migrate(settings, schema=schema, revision="0006")
    author = Author(ids["account"], ids["ma"], 1)
    base = {"schema": schema, "project_id": ids["a"]}
    with engine.begin() as c:
        site = new_asset(c, ns, ids, "site")
        component = new_asset(c, ns, ids, "component", parent=site)
        points = [new_asset(c, ns, ids, "point", parent=component) for _ in range(2)]
        observations, candidates = [], []
        for index, point in enumerate(points):
            data = ObservationInput(
                AssetReference(*point),
                "SIM visible line",
                "SIM no calibrated scale",
                "design_fixture",
                f"SIM planned image {index}; not uploaded",
                datetime(2026, index + 1, 1, tzinfo=UTC),
                "known",
            )
            observation = create_observation(
                c,
                **base,
                code=f"SIM-OBS-{index}",
                data=data,
                author=author,
                reason="SIM capture context",
            )
            observations.append(observation)
            current = []
            for key in range(2 if index == 0 else 1):
                current.append(
                    add_candidate(
                        c,
                        **base,
                        observation_id=observation,
                        observation_version=1,
                        key=f"C-{key}",
                        author=author,
                        reason="SIM tentative candidate",
                        label_hint="SIM line" if key == 0 else "SIM discoloration",
                        box=None,
                    )
                )
            candidates.append(current)
    return {
        "ns": ns,
        "engine": engine,
        "ids": ids,
        "base": base,
        "author": author,
        "observations": observations,
        "candidates": candidates,
        "asset": AssetReference(*component),
        "point": AssetReference(*points[0]),
        "settings": settings,
    }


def condition(c, g, code):
    return create_condition(
        c,
        **g["base"],
        code=code,
        title="SIM tracked line",
        asset=g["asset"],
        author=g["author"],
        reason="SIM manual grouping",
    )


def link(c, g, candidate, target):
    return associate(
        c,
        **g["base"],
        candidate_id=candidate,
        condition_id=target,
        condition_version=1,
        scope_basis="SIM different points on fixture component; no field approval",
        author=g["author"],
        reason="SIM explicit association",
    )


def original_hash(c, g):
    data = (
        c.execute(
            text(
                f"SELECT to_jsonb(v)::text FROM {g['ns']}.observation_versions v ORDER BY observation_id,version"
            )
        )
        .scalars()
        .all()
    )
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def test_multiple_dates_points_and_candidates_share_one_condition(graph):
    g = graph
    with g["engine"].begin() as c:
        target = condition(c, g, "SIM-COND-A")
        links = [link(c, g, candidate, target) for group in g["candidates"] for candidate in group]
    with g["engine"].connect() as c:
        assert len(links) == 3
        rows = c.execute(
            text(
                f"SELECT observed_at,asset_id,evidence_snapshot_id,evidence_state FROM {g['ns']}.observation_versions"
            )
        ).all()
        assert len({row.observed_at for row in rows}) == 2
        assert len({row.asset_id for row in rows}) == 2
        assert all(
            row.evidence_snapshot_id is None and row.evidence_state == "pending_t033"
            for row in rows
        )
        assert c.execute(text(f"SELECT count(*) FROM {g['ns']}.conditions")).scalar_one() == 1


def test_correction_preserves_before_after_and_original_observation(graph):
    g = graph
    with g["engine"].begin() as c:
        wrong, right = condition(c, g, "SIM-WRONG"), condition(c, g, "SIM-RIGHT")
        old_link = link(c, g, g["candidates"][0][0], wrong)
        original = original_hash(c, g)
    with g["engine"].begin() as c:
        event, new_link = correct_association(
            c,
            **g["base"],
            link_id=old_link,
            expected_version=1,
            target_condition_id=right,
            target_condition_version=1,
            scope_basis="SIM reviewed object relationship correction",
            author=g["author"],
            reason="SIM wrong association corrected",
        )
    with g["engine"].connect() as c:
        detail = read_event(c, **g["base"], event_id=event)
        assert {row["relation_state"] for row in detail["association_changes"]} == {
            "active",
            "unlinked",
        }
        assert (
            get_revision(c, **g["base"], entity="association", identity=old_link, version=1)[
                "relation_state"
            ]
            == "active"
        )
        assert (
            get_revision(c, **g["base"], entity="association", identity=old_link, version=2)[
                "relation_state"
            ]
            == "unlinked"
        )
        assert (
            get_revision(c, **g["base"], entity="association", identity=new_link, version=1)[
                "condition_id"
            ]
            == right
        )
        assert original_hash(c, g) == original


def test_merge_then_split_preserves_old_codes_reports_and_candidate_destinations(
    graph, record_property
):
    g = graph
    first, second = g["candidates"][0][0], g["candidates"][1][0]
    with g["engine"].begin() as c:
        a, b = condition(c, g, "SIM-ISSUE-A"), condition(c, g, "SIM-ISSUE-B")
        link(c, g, first, a)
        link(c, g, second, b)
        c.execute(
            text(
                f"CREATE TABLE {g['ns']}.report_reference_probe(project_id uuid,condition_id uuid,version bigint, FOREIGN KEY(project_id,condition_id,version) REFERENCES {g['ns']}.condition_versions(project_id,condition_id,version))"
            )
        )
        c.execute(
            text(f"INSERT INTO {g['ns']}.report_reference_probe VALUES (:project,:id,1)"),
            {"project": g["base"]["project_id"], "id": a},
        )
        original = original_hash(c, g)
    with g["engine"].begin() as c:
        merge_event, merged = restructure(
            c,
            **g["base"],
            kind="merge",
            source_versions={a: 1, b: 1},
            targets=(
                TargetCondition(
                    "SIM-MERGED",
                    "SIM merged issue",
                    g["asset"],
                    (first, second),
                    "SIM explicit merge hypothesis",
                ),
            ),
            author=g["author"],
            reason="SIM merge requiring later correction",
        )
    with g["engine"].begin() as c:
        split_event, split = restructure(
            c,
            **g["base"],
            kind="split",
            source_versions={merged[0]: 1},
            targets=(
                TargetCondition(
                    "SIM-SPLIT-A", "SIM separated A", g["asset"], (first,), "SIM corrected split A"
                ),
                TargetCondition(
                    "SIM-SPLIT-B", "SIM separated B", g["asset"], (second,), "SIM corrected split B"
                ),
            ),
            author=g["author"],
            reason="SIM evidence suggests distinct issues",
        )
    with g["engine"].connect() as c:
        merge_detail = read_event(c, **g["base"], event_id=merge_event)
        split_detail = read_event(c, **g["base"], event_id=split_event)
        assert len(merge_detail["participants"]) == len(split_detail["participants"]) == 3
        assert (
            len(merge_detail["association_changes"])
            == len(split_detail["association_changes"])
            == 4
        )
        assert (
            c.execute(text(f"SELECT count(*) FROM {g['ns']}.report_reference_probe")).scalar_one()
            == 1
        )
        assert (
            get_revision(c, **g["base"], entity="condition", identity=a, version=1)[
                "tracking_state"
            ]
            == "tracking"
        )
        assert (
            get_revision(c, **g["base"], entity="condition", identity=a, version=2)[
                "tracking_state"
            ]
            == "superseded"
        )
        assert (
            get_revision(c, **g["base"], entity="condition", identity=merged[0], version=2)[
                "tracking_state"
            ]
            == "superseded"
        )
        assert len(split) == 2 and original_hash(c, g) == original
        codes = (
            c.execute(text(f"SELECT code FROM {g['ns']}.conditions ORDER BY code")).scalars().all()
        )
        assert set(codes) == {
            "SIM-ISSUE-A",
            "SIM-ISSUE-B",
            "SIM-MERGED",
            "SIM-SPLIT-A",
            "SIM-SPLIT-B",
        }
        rows = c.execute(
            text(
                f"SELECT l.candidate_id,l.condition_id FROM {g['ns']}.candidate_condition_links l JOIN {g['ns']}.candidate_condition_link_versions v ON v.project_id=l.project_id AND v.link_id=l.id AND v.version=l.current_version WHERE v.relation_state='active'"
            )
        ).all()
        assert set(rows) == {(first, split[0]), (second, split[1])}
        record_property(
            "merge_split_history",
            json.dumps(
                {
                    "source_codes_retained": codes,
                    "original_observation_hash_unchanged": True,
                    "old_report_reference_count": 1,
                    "final_active_links": 2,
                }
            ),
        )


def test_bad_merge_destination_rolls_back_entire_change(graph):
    g = graph
    with g["engine"].begin() as c:
        a, b = condition(c, g, "SIM-A"), condition(c, g, "SIM-B")
        link(c, g, g["candidates"][0][0], a)
        link(c, g, g["candidates"][1][0], b)
    with (
        pytest.raises(IntegrityError, match="lineage_candidates_must_be_preserved"),
        g["engine"].begin() as c,
    ):
        restructure(
            c,
            **g["base"],
            kind="merge",
            source_versions={a: 1, b: 1},
            targets=(
                TargetCondition(
                    "SIM-INVALID",
                    "SIM loses source candidate",
                    g["asset"],
                    (g["candidates"][0][0],),
                    "SIM invalid",
                ),
            ),
            author=g["author"],
            reason="SIM missing destination must fail",
        )
    with g["engine"].connect() as c:
        assert c.execute(text(f"SELECT count(*) FROM {g['ns']}.conditions")).scalar_one() == 2
        assert set(
            c.execute(text(f"SELECT current_version FROM {g['ns']}.conditions")).scalars()
        ) == {1}


def test_single_source_merge_is_rejected(graph):
    g = graph
    with g["engine"].begin() as c:
        a = condition(c, g, "SIM-A")
        link(c, g, g["candidates"][0][0], a)
    with (
        pytest.raises(IntegrityError, match="lineage_event_cardinality_invalid"),
        g["engine"].begin() as c,
    ):
        restructure(
            c,
            **g["base"],
            kind="merge",
            source_versions={a: 1},
            targets=(
                TargetCondition(
                    "SIM-B",
                    "SIM invalid merge",
                    g["asset"],
                    (g["candidates"][0][0],),
                    "SIM invalid",
                ),
            ),
            author=g["author"],
            reason="SIM cardinality negative",
        )


def test_committed_event_cannot_accept_late_child(graph):
    g = graph
    with g["engine"].begin() as c:
        target = condition(c, g, "SIM-TARGET")
    with g["engine"].connect() as c:
        event = get_revision(c, **g["base"], entity="condition", identity=target, version=1)[
            "event_id"
        ]
    with (
        pytest.raises(IntegrityError, match="event_children_require_creating_transaction"),
        g["engine"].begin() as c,
    ):
        c.execute(
            text(f"UPDATE {g['ns']}.conditions SET current_version=2 WHERE id=:id"), {"id": target}
        )
        c.execute(
            text(
                f"INSERT INTO {g['ns']}.condition_versions SELECT project_id,condition_id,2,title,tracking_state,event_id,created_at FROM {g['ns']}.condition_versions WHERE condition_id=:id AND version=1"
            ),
            {"id": target},
        )
    with g["engine"].connect() as c:
        assert len(read_event(c, **g["base"], event_id=event)["condition_changes"]) == 1


def test_empty_event_cannot_commit(graph):
    g = graph
    with (
        pytest.raises(IntegrityError, match="association_event_shape_invalid"),
        g["engine"].begin() as c,
    ):
        c.execute(
            text(
                f"INSERT INTO {g['ns']}.condition_change_events(project_id,event_kind,reason,author_account_id,author_membership_id,author_authorization_version) VALUES (:project,'link','SIM empty event',:account,:member,1)"
            ),
            {
                "project": g["base"]["project_id"],
                "account": g["ids"]["account"],
                "member": g["ids"]["ma"],
            },
        )


@pytest.mark.parametrize(
    "table,key",
    [("observation_versions", "observation_id"), ("observation_candidates", "observation_id")],
)
def test_raw_observation_and_candidate_never_overwritten(graph, table, key):
    g = graph
    for action in (
        f"DELETE FROM {g['ns']}.{table} WHERE {key}=:id",
        f"UPDATE {g['ns']}.{table} SET reason='rewritten' WHERE {key}=:id",
    ):
        with pytest.raises(IntegrityError, match="history_is_immutable"), g["engine"].begin() as c:
            c.execute(text(action), {"id": g["observations"][0]})


def test_observation_revision_preserves_old_candidates_and_requires_expected_version(graph):
    g = graph
    data = ObservationInput(
        g["point"],
        "SIM amended description",
        "SIM limitations",
        "design_fixture",
        "SIM supplementary source; pending T033",
    )
    with g["engine"].begin() as c:
        assert (
            revise_observation(
                c,
                **g["base"],
                observation_id=g["observations"][0],
                expected_version=1,
                data=data,
                author=g["author"],
                reason="SIM supplement",
            )
            == 2
        )
    with pytest.raises(VersionConflict), g["engine"].begin() as c:
        revise_observation(
            c,
            **g["base"],
            observation_id=g["observations"][0],
            expected_version=1,
            data=data,
            author=g["author"],
            reason="SIM stale write",
        )
    with g["engine"].connect() as c:
        assert (
            get_revision(
                c, **g["base"], entity="observation", identity=g["observations"][0], version=1
            )["visible_description"]
            == "SIM visible line"
        )
        assert (
            get_revision(
                c, **g["base"], entity="observation", identity=g["observations"][0], version=2
            )["visible_description"]
            == data.description
        )
        assert set(
            c.execute(
                text(f"SELECT observation_version FROM {g['ns']}.observation_candidates")
            ).scalars()
        ) == {1}


def test_cross_project_link_and_reader_scope(graph):
    g = graph
    with g["engine"].begin() as c:
        target = condition(c, g, "SIM-A")
    with pytest.raises(VersionConflict), g["engine"].begin() as c:
        associate(
            c,
            schema=g["base"]["schema"],
            project_id=g["ids"]["b"],
            candidate_id=g["candidates"][0][0],
            condition_id=target,
            condition_version=1,
            scope_basis="SIM cross-project must fail",
            author=Author(g["ids"]["account"], g["ids"]["mb"], 1),
            reason="SIM negative",
        )
    with pytest.raises(IntegrityError), g["engine"].begin() as c:
        c.execute(
            text(
                f"INSERT INTO {g['ns']}.candidate_condition_links(project_id,candidate_id,condition_id) VALUES (:project,:candidate,:condition)"
            ),
            {"project": g["ids"]["b"], "candidate": g["candidates"][0][0], "condition": target},
        )
    with g["engine"].connect() as c:
        assert (
            get_revision(
                c,
                schema=g["base"]["schema"],
                project_id=g["ids"]["b"],
                entity="condition",
                identity=target,
                version=1,
            )
            is None
        )


@pytest.mark.parametrize(
    "box", [(0.1, None, 0.5, 0.5), (0.8, 0.1, 0.2, 0.9), (0, 0, 2, 1), (0.1, 0.1, 0.5, 0.5)]
)
def test_unbound_candidate_geometry_is_rejected_even_when_normalized(graph, box):
    g = graph
    with pytest.raises(IntegrityError), g["engine"].begin() as c:
        c.execute(
            text(
                f"INSERT INTO {g['ns']}.observation_candidates(project_id,observation_id,observation_version,candidate_key,origin_kind,x1,y1,x2,y2,reason,author_account_id,author_membership_id,author_authorization_version) VALUES (:project,:observation,1,'SIM-unbound-geometry','human',:x1,:y1,:x2,:y2,'SIM cannot locate without image binding',:account,:member,1)"
            ),
            {
                "project": g["base"]["project_id"],
                "observation": g["observations"][0],
                "x1": box[0],
                "y1": box[1],
                "x2": box[2],
                "y2": box[3],
                "account": g["ids"]["account"],
                "member": g["ids"]["ma"],
            },
        )
    with pytest.raises(ValueError, match="requires_T033"), g["engine"].begin() as c:
        add_candidate(
            c,
            **g["base"],
            observation_id=g["observations"][0],
            observation_version=1,
            key="SIM-unbound",
            author=g["author"],
            reason="SIM rejected before persistence",
            box=box,
        )


def test_draft_cannot_claim_existing_evidence_or_unknown_capture_time(graph):
    g = graph
    with pytest.raises(IntegrityError), g["engine"].begin() as c:
        data = ObservationInput(
            g["point"], "SIM", "", "design_fixture", "SIM", datetime.now(UTC), "unknown"
        )
        create_observation(
            c,
            **g["base"],
            code="SIM-TIME",
            data=data,
            author=g["author"],
            reason="SIM invalid unknown time",
        )
    with pytest.raises(IntegrityError), g["engine"].begin() as c:
        c.execute(
            text(
                f"INSERT INTO {g['ns']}.observation_versions SELECT project_id,observation_id,99,asset_id,asset_version,asset_kind,observed_at,time_certainty,visible_description,limitations,source_kind,source_reference,:fake,evidence_state,reason,created_at,author_account_id,author_membership_id,author_authorization_version,author_authorization_status FROM {g['ns']}.observation_versions WHERE observation_id=:id AND version=1"
            ),
            {"fake": uuid4(), "id": g["observations"][0]},
        )


def test_unlink_reactivation_keeps_all_relationship_versions(graph):
    g = graph
    with g["engine"].begin() as c:
        target = condition(c, g, "SIM-A")
        identity = link(c, g, g["candidates"][0][0], target)
    with g["engine"].begin() as c:
        unlink(
            c,
            **g["base"],
            link_id=identity,
            expected_version=1,
            scope_basis="SIM association withdrawn",
            author=g["author"],
            reason="SIM correction pending",
        )
    with g["engine"].begin() as c:
        assert link(c, g, g["candidates"][0][0], target) == identity
    with g["engine"].connect() as c:
        assert [
            get_revision(c, **g["base"], entity="association", identity=identity, version=v)[
                "relation_state"
            ]
            for v in (1, 2, 3)
        ] == ["active", "unlinked", "active"]


def test_module_migration_roundtrip_preserves_assets(graph):
    g = graph
    migrate(
        g["settings"],
        schema=g["base"]["schema"],
        direction="downgrade",
        revision="0005",
        allow_test_downgrade=True,
    )
    with g["engine"].connect() as c:
        assert c.execute(text(f"SELECT count(*) FROM {g['ns']}.heritage_assets")).scalar_one() == 4
    migrate(g["settings"], schema=g["base"]["schema"], revision="0006")
    with g["engine"].connect() as c:
        assert c.execute(text(f"SELECT count(*) FROM {g['ns']}.observations")).scalar_one() == 0


def test_one_observation_can_refer_to_two_distinct_issues(graph):
    g = graph
    with g["engine"].begin() as c:
        a, b = condition(c, g, "SIM-LINE"), condition(c, g, "SIM-DISCOLORATION")
        link(c, g, g["candidates"][0][0], a)
        link(c, g, g["candidates"][0][1], b)
    with g["engine"].connect() as c:
        rows = c.execute(
            text(
                f"SELECT c.observation_id,c.label_hint,l.condition_id FROM {g['ns']}.observation_candidates c JOIN {g['ns']}.candidate_condition_links l ON l.project_id=c.project_id AND l.candidate_id=c.id"
            )
        ).all()
        assert {row.observation_id for row in rows} == {g["observations"][0]}
        assert len({row.condition_id for row in rows}) == 2
        assert {row.label_hint for row in rows} == {"SIM line", "SIM discoloration"}


def test_observation_missing_predecessor_and_half_pointer_are_rejected(graph):
    g = graph
    for final_version in (2, 3):
        with pytest.raises(IntegrityError), g["engine"].begin() as c:
            for version in range(2, final_version + 1):
                c.execute(
                    text(
                        f"UPDATE {g['ns']}.observations SET current_version=:version WHERE id=:id"
                    ),
                    {"version": version, "id": g["observations"][0]},
                )
            if final_version == 3:
                c.execute(
                    text(
                        f"INSERT INTO {g['ns']}.observation_versions SELECT project_id,observation_id,3,asset_id,asset_version,asset_kind,observed_at,time_certainty,visible_description,limitations,source_kind,source_reference,evidence_snapshot_id,evidence_state,reason,created_at,author_account_id,author_membership_id,author_authorization_version,author_authorization_status FROM {g['ns']}.observation_versions WHERE observation_id=:id AND version=1"
                    ),
                    {"id": g["observations"][0]},
                )
    with g["engine"].connect() as c:
        assert (
            c.execute(
                text(f"SELECT current_version FROM {g['ns']}.observations WHERE id=:id"),
                {"id": g["observations"][0]},
            ).scalar_one()
            == 1
        )


def test_wrong_existing_author_account_is_rejected(graph):
    g = graph
    other = uuid4()
    with g["engine"].begin() as c:
        c.execute(
            text(
                f"INSERT INTO {g['ns']}.accounts(id,actor_subject_id,login_handle,display_name) VALUES (:id,:actor,'sim_other_obs_author','SIM other author')"
            ),
            {"id": other, "actor": g["ids"]["actor"]},
        )
    with pytest.raises(IntegrityError), g["engine"].begin() as c:
        add_candidate(
            c,
            **g["base"],
            observation_id=g["observations"][0],
            observation_version=1,
            key="wrong-author",
            author=Author(other, g["ids"]["ma"], 1),
            reason="SIM wrong account composite FK",
        )


def test_two_real_transactions_cannot_both_merge_same_sources(graph, record_property):
    g = graph
    first, second = g["candidates"][0][0], g["candidates"][1][0]
    with g["engine"].begin() as c:
        a, b = condition(c, g, "SIM-A"), condition(c, g, "SIM-B")
        link(c, g, first, a)
        link(c, g, second, b)
    barrier = Barrier(2)

    def contender(code):
        try:
            with g["engine"].begin() as c:
                c.exec_driver_sql("SET LOCAL lock_timeout='5s'")
                c.exec_driver_sql("SET LOCAL statement_timeout='10s'")
                pid = c.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()
                versions = dict(
                    c.execute(
                        text(
                            f"SELECT id,current_version FROM {g['ns']}.conditions WHERE id=ANY(:ids)"
                        ),
                        {"ids": [a, b]},
                    ).all()
                )
                barrier.wait(timeout=10)
                restructure(
                    c,
                    **g["base"],
                    kind="merge",
                    source_versions=versions,
                    targets=(
                        TargetCondition(
                            code,
                            "SIM competing merge",
                            g["asset"],
                            (first, second),
                            "SIM explicit competing relationship",
                        ),
                    ),
                    author=g["author"],
                    reason="SIM concurrency probe",
                )
            outcome = "committed"
        except VersionConflict:
            outcome = "conflict"
        return {"pid": pid, "observed": sorted(versions.values()), "outcome": outcome}

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(contender, code) for code in ("SIM-WINNER-A", "SIM-WINNER-B")]
        results = [future.result(timeout=20) for future in futures]
    assert len({row["pid"] for row in results}) == 2
    assert all(row["observed"] == [1, 1] for row in results)
    assert sorted(row["outcome"] for row in results) == ["committed", "conflict"]
    with g["engine"].connect() as c:
        assert c.execute(text(f"SELECT count(*) FROM {g['ns']}.conditions")).scalar_one() == 3
        assert (
            c.execute(
                text(
                    f"SELECT count(*) FROM {g['ns']}.condition_change_events WHERE event_kind='merge'"
                )
            ).scalar_one()
            == 1
        )
    record_property("actual_concurrent_merge", json.dumps(results))


def test_early_header_validation_cannot_hide_later_children(graph):
    g = graph
    with (
        pytest.raises(IntegrityError, match="condition_event_shape_invalid"),
        g["engine"].begin() as c,
    ):
        original = condition(c, g, "SIM-EARLY-ONE")
        event = c.execute(
            text(f"SELECT created_event_id FROM {g['ns']}.conditions WHERE id=:id"),
            {"id": original},
        ).scalar_one()
        c.exec_driver_sql(f"SET CONSTRAINTS {g['ns']}.complete_condition_event IMMEDIATE")
        _new_condition(
            c,
            g["ns"],
            g["base"]["project_id"],
            event,
            "SIM-EARLY-TWO",
            "SIM extra child",
            g["asset"],
        )
    with g["engine"].connect() as c:
        assert c.execute(text(f"SELECT count(*) FROM {g['ns']}.conditions")).scalar_one() == 0


def test_new_association_requires_current_condition_version(graph):
    g = graph
    with g["engine"].begin() as c:
        target = condition(c, g, "SIM-REVISED")
    with g["engine"].begin() as c:
        revise_condition(
            c,
            **g["base"],
            condition_id=target,
            expected_version=1,
            title="SIM revised title",
            tracking_state="tracking",
            author=g["author"],
            reason="SIM metadata correction",
        )
    with (
        pytest.raises(VersionConflict, match="condition_version_changed"),
        g["engine"].begin() as c,
    ):
        link(c, g, g["candidates"][0][0], target)
    with g["engine"].begin() as c:
        associate(
            c,
            **g["base"],
            candidate_id=g["candidates"][0][0],
            condition_id=target,
            condition_version=2,
            scope_basis="SIM explicitly inspected v2",
            author=g["author"],
            reason="SIM current version",
        )


@pytest.mark.parametrize(
    "schedule", ["merge_first", "link_first_incomplete", "link_first_complete"]
)
def test_actual_association_merge_race_is_serialized(graph, record_property, schedule):
    g = graph
    first, extra, second = g["candidates"][0][0], g["candidates"][0][1], g["candidates"][1][0]
    with g["engine"].begin() as c:
        a, b = condition(c, g, "SIM-RACE-A"), condition(c, g, "SIM-RACE-B")
        link(c, g, first, a)
        link(c, g, second, b)
    ready = Event()
    worker_info = {}

    def merging(c):
        destinations = (
            (first, second, extra) if schedule == "link_first_complete" else (first, second)
        )
        return restructure(
            c,
            **g["base"],
            kind="merge",
            source_versions={a: 1, b: 1},
            targets=(
                TargetCondition(
                    "SIM-RACE-TARGET",
                    "SIM race",
                    g["asset"],
                    destinations,
                    "SIM explicit destinations",
                ),
            ),
            author=g["author"],
            reason="SIM controlled transaction ordering",
        )

    def linking(c):
        return link(c, g, extra, a)

    def worker():
        try:
            with g["engine"].begin() as c:
                c.exec_driver_sql("SET LOCAL lock_timeout='5s'")
                c.exec_driver_sql("SET LOCAL statement_timeout='8s'")
                worker_info["pid"] = c.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()
                ready.set()
                (linking if schedule == "merge_first" else merging)(c)
                c.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")
            return "committed"
        except VersionConflict:
            return "version_conflict"
        except IntegrityError as error:
            assert "lineage_candidates_must_be_preserved" in str(error.orig)
            return "candidate_mapping_rejected"

    with g["engine"].connect() as leading, ThreadPoolExecutor(max_workers=1) as executor:
        leading.begin()
        leading_pid = leading.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()
        (merging if schedule == "merge_first" else linking)(leading)
        future = executor.submit(worker)
        try:
            assert ready.wait(timeout=3)
            blocked_by = []
            with g["engine"].connect() as observer:
                until = time.monotonic() + 3
                while time.monotonic() < until:
                    blocked_by = observer.execute(
                        text("SELECT pg_blocking_pids(:pid)"), {"pid": worker_info["pid"]}
                    ).scalar_one()
                    if leading_pid in blocked_by:
                        break
                    time.sleep(0.01)
            assert leading_pid in blocked_by
            leading.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")
            leading.commit()
        finally:
            leading.rollback()
        outcome = future.result(timeout=10)
    expected = {
        "merge_first": "version_conflict",
        "link_first_incomplete": "candidate_mapping_rejected",
        "link_first_complete": "committed",
    }
    assert outcome == expected[schedule]
    with g["engine"].connect() as c:
        remaining = c.execute(
            text(
                f"SELECT count(*) FROM {g['ns']}.candidate_condition_links l JOIN {g['ns']}.candidate_condition_link_versions v ON (v.project_id,v.link_id,v.version)=(l.project_id,l.id,l.current_version) JOIN {g['ns']}.conditions d ON (d.project_id,d.id)=(l.project_id,l.condition_id) JOIN {g['ns']}.condition_versions s ON (s.project_id,s.condition_id,s.version)=(d.project_id,d.id,d.current_version) WHERE s.tracking_state='superseded' AND v.relation_state='active'"
            )
        ).scalar_one()
        assert remaining == 0
        if schedule == "link_first_incomplete":
            assert (
                c.execute(
                    text(f"SELECT count(*) FROM {g['ns']}.candidate_condition_links")
                ).scalar_one()
                == 3
            )
            assert c.execute(text(f"SELECT count(*) FROM {g['ns']}.conditions")).scalar_one() == 2
    record_property(
        "association_merge_race",
        json.dumps(
            {
                "schedule": schedule,
                "leading_pid": leading_pid,
                "waiting_pid": worker_info["pid"],
                "observed_blocking_pids": blocked_by,
                "leading": "committed",
                "waiting": outcome,
                "superseded_active_links": remaining,
            }
        ),
    )
