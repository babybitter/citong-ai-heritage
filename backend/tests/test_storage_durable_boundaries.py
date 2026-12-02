"""Real PG/S3 contention, rollback, retention and exact mapping verification."""

import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from test_authentication import auth_db as auth_db  # noqa: PLC0414
from test_authentication import client_for, login
from test_authorization import permissions_db as permissions_db  # noqa: PLC0414
from test_storage_s3 import store as store  # noqa: PLC0414
from test_storage_upload_service import build, confirmed, payload, tiny_image
from test_storage_upload_service import upload_db as upload_db  # noqa: PLC0414

from citong.modules.identity.authentication import AuthError
from citong.modules.storage import service as service_module
from citong.modules.storage.commands import CancelUpload, ConfirmUpload
from citong.modules.storage.core import ContentExpectation, ObjectLocator, StorageFault
from citong.modules.storage.reconciliation import verify_backup_mapping

pytestmark = pytest.mark.database


def staged(client, db):
    token = client.cookies.get("citong_dev_session")
    service, data = build(client, db), tiny_image()
    command = payload(db, data)
    first = service.initialize(token, db["project_a"], command, "initialize", request_id=uuid4())
    upload = UUID(first["result"]["upload_id"])
    service.receive(token, db["project_a"], upload, 1, [data], request_id=uuid4())
    confirm = ConfirmUpload(
        expected_upload_version="3",
        expected_sha256=command.expected_sha256,
        byte_length=len(data),
        reason="SIM durable boundary",
    )
    return service, token, upload, confirm


def test_two_instances_same_key_commit_one_evidence_and_replay_original_event(upload_db):
    db = upload_db
    with client_for(db) as client:
        login(client, db)
        service, token, upload, command = staged(client, db)
        other = build(client, db)
        ready = Barrier(2)

        def run(instance):
            ready.wait(timeout=5)
            for _ in range(30):
                try:
                    return instance.confirm(
                        token, db["project_a"], upload, command, "same-key", request_id=uuid4()
                    )
                except StorageFault as error:
                    # Process-wide bounded decoding can reject concurrent work.
                    # Retry the SAME intent/key; do not manufacture a new operation.
                    if error.code != "IMAGE_DECODER_BUSY":
                        raise
                    time.sleep(0.05)
            pytest.fail("bounded same-key retry did not finish")

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(run, instance) for instance in (service, other)]
            results = [future.result(timeout=30) for future in futures]
        assert results[0]["operation_id"] == results[1]["operation_id"]
        assert results[0]["result"] == results[1]["result"]
        with db["engine"].connect() as c:
            assert (
                c.execute(text(f"SELECT count(*) FROM {db['ns']}.evidence_files")).scalar_one() == 2
            )
            assert (
                c.execute(text(f"SELECT count(*) FROM {db['ns']}.evidence_captures")).scalar_one()
                == 1
            )
            events = (
                c.execute(
                    text(
                        f"SELECT event_type,outcome,causation_event_id FROM {db['ns']}.business_audit_events WHERE object_id=:u ORDER BY occurred_at,event_id"
                    ),
                    {"u": upload},
                )
                .mappings()
                .all()
            )
            assert sum(e["event_type"] == "upload.confirmed" for e in events) == 1
            assert sum(e["outcome"] == "replayed" for e in events) == 1
            assert (
                next(e for e in events if e["outcome"] == "replayed")["causation_event_id"]
                is not None
            )


def test_business_audit_failure_rolls_back_files_capture_and_operation_result(
    upload_db, monkeypatch
):
    db = upload_db
    with client_for(db) as client:
        login(client, db)
        service, token, upload, command = staged(client, db)
        real = service_module.append_business_event

        def unavailable(*args, **kwargs):
            raise RuntimeError("SIM audit append unavailable")

        monkeypatch.setattr(service_module, "append_business_event", unavailable)
        with pytest.raises(RuntimeError, match="SIM audit append unavailable"):
            service.confirm(
                token, db["project_a"], upload, command, "atomic-key", request_id=uuid4()
            )
        with db["engine"].connect() as c:
            for table in ("evidence_files", "evidence_captures", "evidence_coordinate_spaces"):
                assert c.execute(text(f"SELECT count(*) FROM {db['ns']}.{table}")).scalar_one() == 0
            assert (
                c.execute(text(f"SELECT state FROM {db['ns']}.upload_intents")).scalar_one()
                == "staged"
            )
            assert (
                c.execute(text(f"SELECT count(*) FROM {db['ns']}.upload_operations")).scalar_one()
                == 1
            )
            assert (
                c.execute(
                    text(f"SELECT count(*) FROM {db['ns']}.storage_objects WHERE state='verified'")
                ).scalar_one()
                == 2
            )
        monkeypatch.setattr(service_module, "append_business_event", real)
        assert (
            service.confirm(
                token, db["project_a"], upload, command, "atomic-key", request_id=uuid4()
            )["result"]["state"]
            == "confirmed"
        )


def test_late_old_upload_after_cancel_cleanup_is_fenced_and_tombstone_reconciles(
    upload_db, monkeypatch
):
    db = upload_db
    entered, release = Event(), Event()
    with client_for(db) as client:
        login(client, db)
        token = client.cookies.get("citong_dev_session")
        service, data = build(client, db), tiny_image()
        first = service.initialize(
            token, db["project_a"], payload(db, data), "initialize", request_id=uuid4()
        )
        upload = UUID(first["result"]["upload_id"])
        real_write = service._write_verify

        def blocked_write(*args, **kwargs):
            entered.set()
            assert release.wait(10), "test release deadline"
            return real_write(*args, **kwargs)

        monkeypatch.setattr(service, "_write_verify", blocked_write)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                service.receive, token, db["project_a"], upload, 1, [data], request_id=uuid4()
            )
            try:
                assert entered.wait(10)
                cancelled = service.cancel(
                    token,
                    db["project_a"],
                    upload,
                    CancelUpload(expected_upload_version="2", reason="SIM cancel inflight"),
                    "cancel-key",
                    request_id=uuid4(),
                )
                cleaned = service.cleanup(
                    token,
                    db["project_a"],
                    upload,
                    CancelUpload(
                        expected_upload_version=cancelled["result"]["version"],
                        reason="SIM clean before late IO",
                    ),
                    "cleanup-first",
                    request_id=uuid4(),
                )
            finally:
                release.set()
            with pytest.raises(StorageFault, match="UPLOAD_ATTEMPT_FENCED"):
                future.result(timeout=20)
        # The late IO can exist on S3, but cannot regain database registration.
        with db["engine"].connect() as c:
            objects = c.execute(text(f"SELECT * FROM {db['ns']}.storage_objects")).mappings().all()
            assert len(objects) == 2 and all(o["state"] == "deleted" for o in objects)
            assert (
                c.execute(text(f"SELECT count(*) FROM {db['ns']}.evidence_files")).scalar_one() == 0
            )
        for obj in objects:
            with db["store"].read_verified(
                ObjectLocator(db["project_a"], obj["id"], obj["generation"]),
                ContentExpectation(obj["sha256"], obj["byte_length"], obj["media_type"]),
            ):
                pass
        service.cleanup(
            token,
            db["project_a"],
            upload,
            CancelUpload(
                expected_upload_version=cleaned["result"]["version"],
                reason="SIM reconcile exact tombstone",
            ),
            "cleanup-second",
            request_id=uuid4(),
        )
        for obj in objects:
            with (
                pytest.raises(StorageFault, match="STORAGE_OBJECT_MISSING"),
                db["store"].read_verified(
                    ObjectLocator(db["project_a"], obj["id"], obj["generation"]),
                    ContentExpectation(obj["sha256"], obj["byte_length"], obj["media_type"]),
                ),
            ):
                pytest.fail("cleaned tombstone still has bytes")


def test_final_domain_lock_recheck_rejects_session_expired_after_command_yield(
    upload_db, monkeypatch
):
    db = upload_db
    attempted = Event()
    with client_for(db) as client:
        login(client, db)
        service, token, upload, _ = staged(client, db)
        real_lock = service._lock_intent

        def observing_lock(*args, **kwargs):
            attempted.set()
            return real_lock(*args, **kwargs)

        monkeypatch.setattr(service, "_lock_intent", observing_lock)
        with db["engine"].begin() as c:
            deadline = c.execute(
                text(
                    f"UPDATE {db['ns']}.auth_sessions SET idle_expires_at=clock_timestamp()+interval '2 seconds',absolute_expires_at=clock_timestamp()+interval '2 seconds' RETURNING absolute_expires_at"
                )
            ).scalar_one()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with db["engine"].begin() as blocker:
                blocker.execute(text(f"SELECT * FROM {db['ns']}.upload_intents FOR UPDATE"))
                future = pool.submit(
                    service.cancel,
                    token,
                    db["project_a"],
                    upload,
                    CancelUpload(expected_upload_version="3", reason="SIM after lock"),
                    "expiry-key",
                    request_id=uuid4(),
                )
                assert attempted.wait(1.5), "must reach domain lock after command yield"
                assert not future.done()
                blocker.execute(
                    text(
                        "SELECT pg_sleep(GREATEST(EXTRACT(EPOCH FROM (CAST(:deadline AS timestamptz)-clock_timestamp())),0)+0.05)"
                    ),
                    {"deadline": deadline},
                )
            with pytest.raises(AuthError) as error:
                future.result(timeout=5)
            assert (error.value.code, error.value.status) == ("AUTH_SESSION_INVALID", 401)
        with db["engine"].connect() as c:
            assert (
                c.execute(text(f"SELECT state FROM {db['ns']}.upload_intents")).scalar_one()
                == "staged"
            )
            assert (
                c.execute(text(f"SELECT count(*) FROM {db['ns']}.upload_operations")).scalar_one()
                == 1
            )


def test_mapping_actual_get_detects_missing_registered_object_and_sticks_fault(upload_db):
    db = upload_db
    with client_for(db) as client:
        login(client, db)
        confirmed(client, db, tiny_image())
        manifest = verify_backup_mapping(
            db["engine"], schema=db["schema"], project_id=db["project_a"], store=db["store"]
        )
        assert "not snapshot/backup/restore" in manifest["scope"]
        assert len(manifest["files"]) == 2 and all(
            f["actual_bytes_verified"] for f in manifest["files"]
        )
        original = next(f for f in manifest["files"] if f["file_kind"] == "original")
        derived = next(f for f in manifest["files"] if f["file_kind"] == "derived")
        assert derived["input_file_ids"] == [original["file_id"]]
        assert (
            verify_backup_mapping(
                db["engine"], schema=db["schema"], project_id=db["project_b"], store=db["store"]
            )["files"]
            == []
        )
        # Fault injection only in this owned random test project; emulate storage loss.
        db["store"].client.delete_object(Bucket=db["store"].bucket, Key=original["object_key"])
        with pytest.raises(StorageFault, match="STORAGE_OBJECT_MISSING"):
            verify_backup_mapping(
                db["engine"], schema=db["schema"], project_id=db["project_a"], store=db["store"]
            )

        with db["engine"].connect() as c:
            fault = c.execute(
                text(
                    f"SELECT state,integrity_fault_code,integrity_fault_at FROM {db['ns']}.storage_objects WHERE id=:id"
                ),
                {"id": UUID(original["object_id"])},
            ).one()
            assert fault[0:2] == ("registered", "STORAGE_OBJECT_MISSING") and fault[2] is not None
            assert (
                c.execute(text(f"SELECT count(*) FROM {db['ns']}.evidence_files")).scalar_one() == 2
            )
        with pytest.raises(StorageFault, match="STORAGE_INTEGRITY_FAILURE"):
            verify_backup_mapping(
                db["engine"], schema=db["schema"], project_id=db["project_a"], store=db["store"]
            )


@pytest.mark.parametrize("target", ["intent", "object"])
def test_hold_before_cleanup_claim_blocks_every_object_delete(upload_db, monkeypatch, target):
    db = upload_db
    with client_for(db) as client:
        login(client, db)
        service, token, upload, _ = staged(client, db)
        service.cancel(
            token,
            db["project_a"],
            upload,
            CancelUpload(expected_upload_version="3", reason="SIM cancel"),
            "cancel-hold",
            request_id=uuid4(),
        )
        with db["engine"].begin() as c:
            if target == "intent":
                c.execute(text(f"UPDATE {db['ns']}.upload_intents SET hold=true,version=version+1"))
            else:
                c.execute(text(f"UPDATE {db['ns']}.storage_objects SET hold=true"))

        def forbidden(*args, **kwargs):
            pytest.fail("retained upload reached object deletion")

        monkeypatch.setattr(db["store"], "delete_claimed", forbidden)
        with pytest.raises(StorageFault, match="STORAGE_RETAINED_OBJECT"):
            service.cleanup(
                token,
                db["project_a"],
                upload,
                CancelUpload(
                    expected_upload_version="5" if target == "intent" else "4",
                    reason="SIM held cleanup",
                ),
                "cleanup-hold",
                request_id=uuid4(),
            )
        monkeypatch.undo()  # fixture teardown owns exact-key deletion of test-only objects
        with db["engine"].connect() as c:
            assert (
                c.execute(
                    text(f"SELECT count(*) FROM {db['ns']}.storage_objects WHERE state='verified'")
                ).scalar_one()
                == 2
            )


def test_cleanup_claim_commits_before_io_and_late_hold_sql_fails_explicitly(upload_db, monkeypatch):
    db = upload_db
    claimed, release = Event(), Event()
    with client_for(db) as client:
        login(client, db)
        service, token, upload, _ = staged(client, db)
        service.cancel(
            token,
            db["project_a"],
            upload,
            CancelUpload(expected_upload_version="3", reason="SIM cancel"),
            "cancel-hold",
            request_id=uuid4(),
        )
        real_delete = db["store"].delete_claimed

        def stalled_delete(*args, **kwargs):
            claimed.set()
            assert release.wait(10)
            return real_delete(*args, **kwargs)

        monkeypatch.setattr(db["store"], "delete_claimed", stalled_delete)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                service.cleanup,
                token,
                db["project_a"],
                upload,
                CancelUpload(expected_upload_version="4", reason="SIM claim linearization"),
                "cleanup-hold",
                request_id=uuid4(),
            )
            try:
                assert claimed.wait(5)
                for statement in (
                    f"UPDATE {db['ns']}.upload_intents SET hold=true,version=version+1",
                    f"UPDATE {db['ns']}.storage_objects SET hold=true",
                ):
                    with (
                        pytest.raises(IntegrityError, match="hold_after_cleanup_claim_conflict"),
                        db["engine"].begin() as c,
                    ):
                        c.execute(text("SET LOCAL statement_timeout='2s'"))
                        c.execute(text(statement))
            finally:
                release.set()
            assert future.result(timeout=10)["result"]["cleanup_state"] == "completed"
