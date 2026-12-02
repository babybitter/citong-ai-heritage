"""T033 real PostgreSQL negatives and existing generated fixture byte provenance."""

import hashlib
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from test_heritage_assets_model import assets_database as _assets
from test_observation_conditions_model import graph as _graph

from citong.migrations import migrate
from citong.modules.evidence.repository import (
    add_evidence_candidate,
    append_annotation,
    bind_observation_snapshot,
    create_coordinate_space,
    create_snapshot,
    read_snapshot,
    record_capture,
    register_file,
    verify_local_bytes,
)
from citong.modules.observations.models import Author, VersionConflict

pytestmark = pytest.mark.database
assets_database = _assets
graph = _graph
FIXTURES = Path(
    os.environ.get(
        "CITONG_TEST_FIXTURE_DIR", Path(__file__).resolve().parents[2] / "test-data" / "images"
    )
)


def file_metadata(index=1, **changes):
    path = FIXTURES / f"inspection-test-{index:02}.png"
    metadata = dict(
        verify_local_bytes(path),
        file_kind="original",
        media_type="image/png",
        width=1448,
        height=1086,
        exif_orientation=1,
        source_kind="generated_fixture",
        source_reference=f"image-fixtures-v1/inspection-test-{index:02}; generated; no field ground truth",
        byte_state="local_bytes_verified",
        verification_reference=f"local_sha256:{path.name}; byte integrity only; no upload",
        transform_kind="none",
    )
    metadata.update(changes)
    return metadata


def capture(c, g, original, **changes):
    values = {
        "original_file_id": original,
        "asset": g["point"],
        "context_reference": "SIM capture context; generated fixture",
        "privacy_state": "reviewed_clear",
        "privacy_reference": "SIM generated fixture workflow review",
        "allowed_uses": ["store", "review"],
        "authorization_reference": "DEC-20261201-03 engineering fixture only",
        "retention_basis": "temporary engineering fixture; remove on user cleanup; no approved production retention",
        "limitations": "generated fixture; no real site, scale, field time or expert ground truth",
    }
    values.update(changes)
    return record_capture(c, **g["base"], author=g["author"], **values)


def annotation(c, g, **changes):
    values = {
        "working_image_id": g["work"],
        "coordinate_space_id": g["space"],
        "geometry": {"type": "rect", "coordinates": [0.25, 0.25, 0.75, 0.75]},
        "label": "SIM visible appearance; no professional diagnosis",
        "reason": "SIM versioned engineering annotation",
    }
    values.update(changes)
    return append_annotation(c, **g["base"], author=g["author"], **values)


def snapshot(c, g, **changes):
    values = {
        "files": [(g["original"], g["capture"], "detail"), (g["work"], g["capture"], "preview")],
        "annotation_version_ids": [],
        "reason": "SIM immutable evidence snapshot",
    }
    values.update(changes)
    return create_snapshot(c, **g["base"], author=g["author"], **values)


@pytest.fixture
def evidence(graph):
    g = graph
    migrate(
        g["settings"], schema=g["schema"] if "schema" in g else g["base"]["schema"], revision="0008"
    )
    with g["engine"].begin() as c:
        g["original"] = register_file(c, **g["base"], author=g["author"], metadata=file_metadata())
        g["capture"] = capture(c, g, g["original"])
        g["work"] = register_file(
            c,
            **g["base"],
            author=g["author"],
            metadata=file_metadata(
                file_kind="derived",
                transform_kind="normalize_orientation",
                transform_version="exif-boundary-v1",
            ),
            inputs=[(g["original"], "original")],
        )
        g["space"] = create_coordinate_space(
            c, **g["base"], working_image_id=g["work"], original_file_id=g["original"]
        )
    return g


def test_five_actual_fixture_hashes_and_duplicate_capture_contexts(evidence):
    g = evidence
    expected = [
        "902151aeb9742a536786a0c24fa9b088e4c430d126ce38b8d4046aaac4579f65",
        "092adf236dc5fe3f182c3f808e3451e3189bc154ac2c705ab6958069f3f380b2",
        "dccebeabcf7b71544ca871cbd3cf59ea99c5d5ea2d00701952e96019c25e0825",
        "a20b4c363096b67c6718698f36b55bb5990359aa50831a00845e09801d22c6c9",
        "4736d60a7cb3ba0caed6e4c625f97bed21ac86ec028d10457f5cf2f5b63fe86e",
    ]
    with g["engine"].begin() as c:
        ids = [g["original"]]
        for i in range(2, 6):
            ids.append(register_file(c, **g["base"], author=g["author"], metadata=file_metadata(i)))
        second = capture(
            c,
            g,
            g["original"],
            context_reference="SIM second context same bytes; not independent field sample",
        )
    with g["engine"].connect() as c:
        rows = (
            c.execute(
                text(
                    f"SELECT sha256,byte_length,uploaded_at,uploaded_time_source,source_kind FROM {g['ns']}.evidence_files WHERE id=ANY(:ids)"
                ),
                {"ids": ids},
            )
            .mappings()
            .all()
        )
        assert len(rows) == 5 and len({r["sha256"] for r in rows}) == 5
        assert set(expected) == {r["sha256"] for r in rows}
        assert sum(r["byte_length"] for r in rows) == 18403794
        assert all(
            r["uploaded_at"] is None
            and r["uploaded_time_source"] == "unknown"
            and r["source_kind"] == "generated_fixture"
            for r in rows
        )
        assert (
            c.execute(
                text(
                    f"SELECT count(*) FROM {g['ns']}.evidence_captures WHERE original_file_id=:id"
                ),
                {"id": g["original"]},
            ).scalar_one()
            == 2
        )
        assert second != g["capture"]


def test_old_snapshot_replays_exact_annotation_after_revision(evidence):
    g = evidence
    with g["engine"].begin() as c:
        first = annotation(c, g)
        old = snapshot(c, g, annotation_version_ids=[first["id"]])
    with g["engine"].connect() as c:
        before = read_snapshot(c, **g["base"], snapshot_id=old)
    with g["engine"].begin() as c:
        second = annotation(
            c,
            g,
            annotation_id=first["annotation_id"],
            expected_version=1,
            geometry={"type": "polygon", "coordinates": [[0.1, 0.1], [0.6, 0.2], [0.4, 0.9]]},
        )
        new = snapshot(c, g, annotation_version_ids=[second["id"]])
    with g["engine"].connect() as c:
        after = read_snapshot(c, **g["base"], snapshot_id=old)
        assert before == after
        assert (
            hashlib.sha256(after["manifest_text"].encode()).hexdigest() == after["manifest_sha256"]
        )
        assert after["annotations"][0]["annotation"]["version"] == 1
        assert (
            read_snapshot(c, **g["base"], snapshot_id=new)["annotations"][0]["annotation"][
                "version"
            ]
            == 2
        )
        assert (
            read_snapshot(c, schema=g["base"]["schema"], project_id=g["ids"]["b"], snapshot_id=old)
            is None
        )


@pytest.mark.parametrize(
    "geometry",
    [
        {"type": "rect", "coordinates": [0.4, 0.1, 0.2, 0.9]},
        {"type": "rect", "coordinates": [0, 0, 1.1, 1]},
        {"type": "rect", "coordinates": [0, 0, None, 1]},
        {"type": "polygon", "coordinates": [[0, 0], [0.5, 0.5], [1, 1]]},
        {"type": "polygon", "coordinates": [[0, 0], [1, 1], [0, 1], [1, 0]]},
        {"type": "polygon", "coordinates": [[0, 0], [1, 0], [0, 0]]},
    ],
)
def test_database_rejects_invalid_geometry(evidence, geometry):
    g = evidence
    with pytest.raises(IntegrityError), g["engine"].begin() as c:
        annotation(c, g, geometry=geometry)


def test_annotation_conflict_rolls_back_and_other_image_space_rejected(evidence):
    g = evidence
    with g["engine"].begin() as c:
        first = annotation(c, g)
        annotation(c, g, annotation_id=first["annotation_id"], expected_version=1)
    with pytest.raises(VersionConflict), g["engine"].begin() as c:
        annotation(c, g, annotation_id=first["annotation_id"], expected_version=1)
    with pytest.raises(IntegrityError), g["engine"].begin() as c:
        annotation(c, g, working_image_id=g["original"])


@pytest.mark.parametrize(
    "target",
    [
        "evidence_files",
        "evidence_captures",
        "evidence_coordinate_spaces",
        "evidence_annotation_versions",
        "evidence_snapshots",
        "evidence_snapshot_files",
        "evidence_snapshot_annotations",
        "evidence_file_inputs",
    ],
)
def test_all_evidence_history_tables_reject_mutation(evidence, target):
    g = evidence
    with g["engine"].begin() as c:
        av = annotation(c, g)
        snapshot(c, g, annotation_version_ids=[av["id"]])
    with pytest.raises(IntegrityError), g["engine"].begin() as c:
        c.execute(text(f"DELETE FROM {g['ns']}.{target}"))


def test_cross_project_file_input_capture_and_space_are_rejected(evidence):
    g = evidence
    with pytest.raises(IntegrityError), g["engine"].begin() as c:
        c.execute(
            text(
                f"INSERT INTO {g['ns']}.evidence_file_inputs(project_id,output_file_id,input_file_id,input_role,ordinal) VALUES (:p,:out,:input,'forbidden',0)"
            ),
            {"p": g["ids"]["b"], "out": g["work"], "input": g["original"]},
        )
    with pytest.raises(IntegrityError), g["engine"].begin() as c:
        record_capture(
            c,
            schema=g["base"]["schema"],
            project_id=g["ids"]["b"],
            author=g["author"],
            original_file_id=g["original"],
            asset=g["point"],
            context_reference="bad",
            privacy_state="reviewed_clear",
            privacy_reference="bad",
            allowed_uses=["review"],
            authorization_reference="bad",
            retention_basis="bad",
            limitations="bad",
        )
    with pytest.raises(ValueError), g["engine"].begin() as c:
        create_coordinate_space(
            c,
            schema=g["base"]["schema"],
            project_id=g["ids"]["b"],
            working_image_id=g["work"],
            original_file_id=g["original"],
        )


def test_snapshot_commit_then_append_and_early_constraints_append_rejected(evidence):
    g = evidence
    with g["engine"].begin() as c:
        av = annotation(c, g)
        snap = snapshot(c, g)
    with pytest.raises(IntegrityError, match="creating_transaction"), g["engine"].begin() as c:
        c.execute(
            text(f"INSERT INTO {g['ns']}.evidence_snapshot_annotations VALUES (:p,:s,:a)"),
            {"p": g["ids"]["a"], "s": snap, "a": av["id"]},
        )
    with pytest.raises(IntegrityError, match="exact_manifest"), g["engine"].begin() as c:
        snap = snapshot(c, g)
        c.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        c.execute(
            text(f"INSERT INTO {g['ns']}.evidence_snapshot_annotations VALUES (:p,:s,:a)"),
            {"p": g["ids"]["a"], "s": snap, "a": av["id"]},
        )


def test_file_append_after_commit_early_constraints_and_indirect_cycle_rejected(evidence):
    g = evidence
    with pytest.raises(IntegrityError, match="new_output"), g["engine"].begin() as c:
        c.execute(
            text(f"INSERT INTO {g['ns']}.evidence_file_inputs VALUES (:p,:out,:input,'late',9)"),
            {"p": g["ids"]["a"], "out": g["work"], "input": g["original"]},
        )
    with pytest.raises(IntegrityError, match="input_manifest"), g["engine"].begin() as c:
        original = register_file(c, **g["base"], author=g["author"], metadata=file_metadata(2))
        c.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        c.execute(
            text(f"INSERT INTO {g['ns']}.evidence_file_inputs VALUES (:p,:out,:input,'extra',0)"),
            {"p": g["ids"]["a"], "out": original, "input": g["original"]},
        )
    with pytest.raises(IntegrityError, match="earlier_source"), g["engine"].begin() as c:
        first = register_file(c, **g["base"], author=g["author"], metadata=file_metadata(2))
        second = register_file(
            c,
            **g["base"],
            author=g["author"],
            metadata=file_metadata(
                2,
                file_kind="derived",
                transform_kind="normalize_orientation",
                transform_version="fixture-v1",
            ),
            inputs=[(first, "source")],
        )
        c.execute(
            text(f"INSERT INTO {g['ns']}.evidence_file_inputs VALUES (:p,:out,:input,'cycle',0)"),
            {"p": g["ids"]["a"], "out": first, "input": second},
        )


@pytest.mark.parametrize(
    "change",
    [
        {"byte_state": "unverified", "verification_reference": None},
        {"byte_state": "local_bytes_verified", "verification_reference": None},
        {"byte_state": "storage_confirmed", "storage_reference": "fake", "uploaded_at": None},
    ],
)
def test_unverified_or_false_storage_metadata_cannot_bind(evidence, change):
    g = evidence
    with pytest.raises(IntegrityError), g["engine"].begin() as c:
        f = register_file(c, **g["base"], author=g["author"], metadata=file_metadata(2, **change))
        cap = capture(c, g, f)
        snapshot(c, g, files=[(f, cap, "detail")])


@pytest.mark.parametrize("change", [{"allowed_uses": ["store"]}, {"privacy_state": "unknown"}])
def test_missing_review_purpose_or_unknown_privacy_blocks_snapshot(evidence, change):
    g = evidence
    with pytest.raises(IntegrityError, match="not_admissible"), g["engine"].begin() as c:
        cap = capture(c, g, g["original"], **change)
        snapshot(c, g, files=[(g["original"], cap, "detail")])


def test_model_output_exact_inputs_and_independent_ids(evidence):
    g = evidence
    payload = b'{"fixture":"deterministic metadata, no model execution"}'
    with g["engine"].begin() as c:
        output = register_file(
            c,
            **g["base"],
            author=g["author"],
            metadata={
                "file_kind": "model_output",
                "sha256": hashlib.sha256(payload).hexdigest(),
                "byte_length": len(payload),
                "media_type": "application/json",
                "source_kind": "generated_fixture",
                "source_reference": "SIM model output fixture; no actual inference",
                "byte_state": "local_bytes_verified",
                "verification_reference": "hash of inline deterministic test payload",
                "transform_kind": "model_output",
                "transform_version": "SIM-v1",
                "model_run": {
                    "run_id": "SIM-run",
                    "model": "SIM-no-model-executed",
                    "version": "fixture-v1",
                    "parameters": {},
                },
            },
            inputs=[(g["work"], "working_image")],
        )
        av = annotation(c, g, model_output_file_id=output)
        snap = snapshot(
            c,
            g,
            files=[
                (g["original"], g["capture"], "detail"),
                (g["work"], g["capture"], "preview"),
                (output, g["capture"], "analysis"),
            ],
            annotation_version_ids=[av["id"]],
        )
    with g["engine"].connect() as c:
        assert len({g["original"], g["work"], output, av["id"], snap}) == 5
        assert read_snapshot(c, **g["base"], snapshot_id=snap)["annotations"][0]["annotation"][
            "model_output_file_id"
        ] == str(output)
    with pytest.raises(IntegrityError), g["engine"].begin() as c:
        annotation(c, g, model_output_file_id=g["original"])


def test_observation_new_version_binds_snapshot_old_pending_unchanged(evidence):
    g = evidence
    with g["engine"].connect() as c:
        before = c.execute(
            text(
                f"SELECT to_jsonb(v) FROM {g['ns']}.observation_versions v WHERE observation_id=:id AND version=1"
            ),
            {"id": g["observations"][0]},
        ).scalar_one()
    with g["engine"].begin() as c:
        snap = snapshot(c, g)
        version = bind_observation_snapshot(
            c,
            **g["base"],
            observation_id=g["observations"][0],
            expected_version=1,
            snapshot_id=snap,
            author=g["author"],
            reason="SIM append binding",
        )
        candidate = add_evidence_candidate(
            c,
            **g["base"],
            observation_id=g["observations"][0],
            observation_version=version,
            snapshot_id=snap,
            working_image_id=g["work"],
            coordinate_space_id=g["space"],
            box=[0.25, 0.25, 0.75, 0.75],
            author=g["author"],
            reason="SIM precise working box",
            key="BOUND",
        )
    with g["engine"].connect() as c:
        after = c.execute(
            text(
                f"SELECT to_jsonb(v) FROM {g['ns']}.observation_versions v WHERE observation_id=:id AND version=1"
            ),
            {"id": g["observations"][0]},
        ).scalar_one()
        assert before == after and after["evidence_state"] == "pending_t033"
        assert (
            c.execute(
                text(
                    f"SELECT evidence_snapshot_id FROM {g['ns']}.observation_candidates WHERE id=:id"
                ),
                {"id": candidate},
            ).scalar_one()
            == snap
        )
    with pytest.raises(IntegrityError), g["engine"].begin() as c:
        add_evidence_candidate(
            c,
            **g["base"],
            observation_id=g["observations"][0],
            observation_version=1,
            snapshot_id=snap,
            working_image_id=g["work"],
            coordinate_space_id=g["space"],
            box=[0.25, 0.25, 0.75, 0.75],
            author=g["author"],
            reason="cannot backwrite v1",
            key="INVALID",
        )
    with pytest.raises(IntegrityError, match="asset_context_mismatch"), g["engine"].begin() as c:
        bind_observation_snapshot(
            c,
            **g["base"],
            observation_id=g["observations"][1],
            expected_version=1,
            snapshot_id=snap,
            author=g["author"],
            reason="wrong point",
        )


def test_migration_rollback_requires_no_binding_and_preserves_upstream(evidence):
    g = evidence
    migrate(
        g["settings"],
        schema=g["base"]["schema"],
        revision="0007",
        direction="downgrade",
        allow_test_downgrade=True,
    )
    with g["engine"].connect() as c:
        assert c.execute(text(f"SELECT count(*) FROM {g['ns']}.observations")).scalar_one() == 2
        assert (
            c.execute(
                text(f"SELECT evidence_state FROM {g['ns']}.observation_versions LIMIT 1")
            ).scalar_one()
            == "pending_t033"
        )
    migrate(g["settings"], schema=g["base"]["schema"], revision="0008")


def test_capture_time_sources_and_generated_fixture_time_rejection(evidence):
    g = evidence
    with pytest.raises(IntegrityError, match="no_field_capture_time"), g["engine"].begin() as c:
        capture(
            c,
            g,
            g["original"],
            captured_at=datetime(2026, 1, 1, tzinfo=UTC),
            capture_time_source="manual",
            time_certainty="estimated",
        )
    with pytest.raises(IntegrityError), g["engine"].begin() as c:
        capture(c, g, g["original"], capture_time_source="exif", time_certainty="known")


def test_snapshot_missing_original_or_annotation_working_image_rejected(evidence):
    g = evidence
    with pytest.raises(IntegrityError), g["engine"].begin() as c:
        snapshot(c, g, files=[(g["work"], g["capture"], "preview")])
    with pytest.raises(IntegrityError, match="exact_files"), g["engine"].begin() as c:
        av = annotation(c, g)
        snapshot(
            c, g, files=[(g["original"], g["capture"], "detail")], annotation_version_ids=[av["id"]]
        )


def test_wrong_normalization_dimensions_and_unknown_transform_rejected(evidence):
    g = evidence
    with pytest.raises(IntegrityError, match="normalization_requires"), g["engine"].begin() as c:
        register_file(
            c,
            **g["base"],
            author=g["author"],
            metadata=file_metadata(
                file_kind="derived",
                transform_kind="normalize_orientation",
                transform_version="bad",
                width=1086,
                height=1448,
            ),
            inputs=[(g["original"], "original")],
        )
    with pytest.raises(IntegrityError), g["engine"].begin() as c:
        register_file(
            c,
            **g["base"],
            author=g["author"],
            metadata=file_metadata(
                file_kind="derived", transform_kind="crop", transform_version="not-supported"
            ),
            inputs=[(g["work"], "source")],
        )
    with pytest.raises(IntegrityError, match="exact_upright_lineage"), g["engine"].begin() as c:
        c.execute(
            text(
                f"INSERT INTO {g['ns']}.evidence_coordinate_spaces(id,project_id,working_image_id,original_file_id,transform_spec) VALUES (:id,:p,:work,:original,'{{}}')"
            ),
            {"id": uuid4(), "p": g["ids"]["a"], "work": g["work"], "original": g["original"]},
        )


def test_snapshot_manifest_digest_is_server_computed_and_missing_children_fail(evidence):
    g = evidence
    with pytest.raises(IntegrityError, match="exact_manifest"), g["engine"].begin() as c:
        c.execute(
            text(
                f"INSERT INTO {g['ns']}.evidence_snapshots(id,project_id,manifest,manifest_sha256,reason,author_account_id,author_membership_id,author_authorization_version) VALUES (:id,:p,'{{\"files\":[],\"annotations\":[]}}','tampered','incomplete',:a,:m,1)"
            ),
            {"id": uuid4(), "p": g["ids"]["a"], "a": g["ids"]["account"], "m": g["ids"]["ma"]},
        )
        c.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


def test_candidate_requires_image_in_exact_observation_snapshot(evidence):
    g = evidence
    with g["engine"].begin() as c:
        snap = snapshot(c, g, files=[(g["original"], g["capture"], "detail")])
        version = bind_observation_snapshot(
            c,
            **g["base"],
            observation_id=g["observations"][0],
            expected_version=1,
            snapshot_id=snap,
            author=g["author"],
            reason="SIM original only",
        )
    with pytest.raises(IntegrityError, match="missing_from_snapshot"), g["engine"].begin() as c:
        add_evidence_candidate(
            c,
            **g["base"],
            observation_id=g["observations"][0],
            observation_version=version,
            snapshot_id=snap,
            working_image_id=g["work"],
            coordinate_space_id=g["space"],
            box=[0.1, 0.1, 0.9, 0.9],
            author=g["author"],
            reason="SIM invalid working image",
            key="missing-image",
        )


def test_populated_binding_downgrade_fails_atomically(evidence):
    g = evidence
    with g["engine"].begin() as c:
        snap = snapshot(c, g)
        bind_observation_snapshot(
            c,
            **g["base"],
            observation_id=g["observations"][0],
            expected_version=1,
            snapshot_id=snap,
            author=g["author"],
            reason="SIM binding retained",
        )
    with pytest.raises(IntegrityError):
        migrate(
            g["settings"],
            schema=g["base"]["schema"],
            revision="0007",
            direction="downgrade",
            allow_test_downgrade=True,
        )
    with g["engine"].connect() as c:
        assert (
            c.execute(text(f"SELECT version_num FROM {g['ns']}.alembic_version")).scalar_one()
            == "0008"
        )
        assert read_snapshot(c, **g["base"], snapshot_id=snap) is not None


def test_cross_project_source_hits_real_composite_foreign_key(evidence):
    g = evidence
    with pytest.raises(IntegrityError) as failure, g["engine"].begin() as c:
        register_file(
            c,
            schema=g["base"]["schema"],
            project_id=g["ids"]["b"],
            author=Author(g["ids"]["account"], g["ids"]["mb"], 1),
            metadata=file_metadata(
                file_kind="derived",
                transform_kind="normalize_orientation",
                transform_version="SIM-v1",
            ),
            inputs=[(g["original"], "forbidden cross-project input")],
        )
    assert failure.value.orig.sqlstate == "23503"
