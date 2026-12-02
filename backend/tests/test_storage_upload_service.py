"""Actual 0011 PG/S3 integration with a SERVER-ONLY SIM reader.

T039 accepted 0010 is the real parent. No draft DDL or migration placeholder.
"""

import hashlib
import io
import secrets
import time
from dataclasses import replace
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from PIL import Image
from sqlalchemy import text
from test_authentication import auth_db as auth_db  # noqa: PLC0414
from test_authentication import client_for, login
from test_authorization import ProbeAdapter
from test_authorization import permissions_db as permissions_db  # noqa: PLC0414
from test_heritage_assets_model import new_asset
from test_storage_s3 import store as store  # noqa: PLC0414

from citong.migrations import migrate
from citong.modules.authorization.models import ResourceRef
from citong.modules.authorization.policy import deny
from citong.modules.authorization.service import Authorization
from citong.modules.identity.authentication import AuthError
from citong.modules.observations.models import AssetReference
from citong.modules.storage.commands import CancelUpload, ConfirmUpload, InitializeUpload
from citong.modules.storage.contexts import CaptureContext
from citong.modules.storage.core import ContentExpectation, ObjectLocator, StorageFault
from citong.modules.storage.downloads import DownloadService
from citong.modules.storage.operations import IdempotencyKeys, key_commitment
from citong.modules.storage.service import UploadService

pytestmark = pytest.mark.database


class SimContextReader:
    def __init__(self, db):
        assert db["settings"].app_env == "test" and db["schema"].startswith("ct_test_")
        self.db = db

    def resolve(self, connection, decision, *, asset_ref, capture_claim, sha256):
        db = self.db
        if decision.resource.ref != ResourceRef("probe", db["resource_a"]):
            deny("RESOURCE_UNAVAILABLE", 404)
        row = (
            connection.execute(
                text(
                    f"SELECT a.current_version,v.kind,v.status FROM {db['ns']}.heritage_assets a JOIN {db['ns']}.heritage_asset_versions v "
                    "ON (v.project_id,v.asset_id,v.version)=(a.project_id,a.id,a.current_version) "
                    "WHERE a.project_id=:p AND a.id=:id FOR SHARE OF a"
                ),
                {"p": decision.project.id, "id": asset_ref.object_id},
            )
            .mappings()
            .one_or_none()
        )
        if not row or (row["current_version"], row["kind"]) != (
            int(asset_ref.version),
            asset_ref.object_kind,
        ):
            deny("RESOURCE_UNAVAILABLE", 404)
        if (
            capture_claim["privacy_reference"] != "SIM privacy record"
            or capture_claim["authorization_reference"] != "SIM use record"
            or capture_claim["retention_basis_reference"] != "SIM temporary engineering retention"
        ):
            deny("RESOURCE_UNAVAILABLE", 404)
        return CaptureContext(
            AssetReference(asset_ref.object_id, int(asset_ref.version), asset_ref.object_kind),
            "SIM task context; not a field fact",
            "reviewed_clear",
            "SIM privacy record",
            ("capture", "store", "review"),
            "SIM use record",
            "SIM temporary engineering retention",
            "SIM engineering fixture; no professional assessment",
        )

    def assert_result_visible(self, connection, decision, intent, result):
        from citong.modules.storage.commands import ExactReference

        ref = ExactReference(
            project_id=intent["project_id"],
            object_id=intent["asset_id"],
            object_kind=intent["asset_kind"],
            version=str(intent["asset_version"]),
        )
        self.resolve(
            connection,
            decision,
            asset_ref=ref,
            capture_claim=intent["capture_claim"],
            sha256=intent["expected_sha256"],
        )
        if result and result.get("state") == "confirmed":
            row = connection.execute(
                text(
                    f"SELECT c.id FROM {self.db['ns']}.evidence_captures c JOIN {self.db['ns']}.storage_objects o "
                    "ON (o.project_id,o.file_id)=(c.project_id,c.original_file_id) "
                    "WHERE c.project_id=:p AND c.id=:capture AND c.original_file_id=:file AND o.upload_id=:upload AND o.state='registered'"
                ),
                {
                    "p": intent["project_id"],
                    "capture": UUID(result["capture_id"]),
                    "file": UUID(result["file_id"]),
                    "upload": intent["id"],
                },
            ).first()
            if not row:
                deny("RESOURCE_UNAVAILABLE", 404)


@pytest.fixture
def upload_db(permissions_db, store):
    db = permissions_db
    migrate(db["settings"], schema=db["schema"], revision="0011")
    keys = IdempotencyKeys(1, "k1", {"k1": secrets.token_bytes(32)})
    with db["engine"].begin() as c:
        c.execute(text(f"SET LOCAL search_path TO {db['ns']},public"))
        c.execute(
            text(
                f"INSERT INTO {db['ns']}.storage_key_epochs(name,epoch,active_key_id,required_key_ids,key_commitments) VALUES ('upload',1,'k1',ARRAY['k1'],jsonb_build_object('k1',CAST(:commitment AS text)))"
            ),
            {"commitment": key_commitment(keys.keys["k1"])},
        )
        place = uuid4()
        c.execute(text(f"INSERT INTO {db['ns']}.heritage_places(id) VALUES(:id)"), {"id": place})
        ids = {
            "a": db["project_a"],
            "account": db["ids"]["user"],
            "ma": db["members"]["user", "project_a"],
            "place": place,
        }
        site = new_asset(c, db["ns"], ids, "site")
        component = new_asset(c, db["ns"], ids, "component", parent=site)
        point = new_asset(c, db["ns"], ids, "point", parent=component)
    db.update(point=point, keys=keys, store=store)
    try:
        yield db
    finally:
        # Test-owned project + registry exact keys only. Production cleanup is tested separately.
        with db["engine"].connect() as c:
            objects = c.execute(text(f"SELECT * FROM {db['ns']}.storage_objects")).mappings().all()
        for obj in objects:
            store.delete_claimed(
                ObjectLocator(obj["project_id"], obj["id"], obj["generation"]),
                ContentExpectation(obj["sha256"], obj["byte_length"], obj["media_type"]),
                version_id=obj["object_version_id"],
            )


def payload(db, data, media="image/png"):
    return InitializeUpload.model_validate(
        {
            "context_ref": {
                "project_id": str(db["project_a"]),
                "object_id": str(db["resource_a"]),
                "object_kind": "probe",
                "version": "1",
            },
            "asset_ref": {
                "project_id": str(db["project_a"]),
                "object_id": str(db["point"][0]),
                "object_kind": "point",
                "version": "1",
            },
            "expected_sha256": hashlib.sha256(data).hexdigest(),
            "byte_length": len(data),
            "media_type": media,
            "capture_metadata": {
                "captured_at": None,
                "capture_time_source": "unknown",
                "time_certainty": "unknown",
                "privacy_reference": "SIM privacy record",
                "authorization_reference": "SIM use record",
                "retention_basis_reference": "SIM temporary engineering retention",
                "limitations": "SIM engineering image",
            },
            "reason": "SIM integration",
        }
    )


def tiny_image():
    data = io.BytesIO()
    with Image.new("RGB", (32, 24), (130, 70, 60)) as image:
        image.save(data, format="PNG")
    return data.getvalue()


def build(client, db, keys=None):
    authz = Authorization(
        client.app.state.authentication, adapters={"probe": ProbeAdapter(db["ns"])}
    )
    return UploadService(
        authz,
        schema=db["schema"],
        keys=keys or db["keys"],
        context_reader=SimContextReader(db),
        object_store=db["store"],
    )


def test_real_upload_confirm_replay_and_exact_lineage(upload_db):
    db = upload_db
    data = tiny_image()
    command = payload(db, data)
    with client_for(db) as client:
        login(client, db)
        token = client.cookies.get("citong_dev_session")
        service = build(client, db)
        initialized = service.initialize(
            token, db["project_a"], command, "initialize-one", request_id=uuid4()
        )
        again = service.initialize(
            token, db["project_a"], command, "initialize-one", request_id=uuid4()
        )
        assert (
            initialized["result"] == again["result"]
            and initialized["operation_id"] == again["operation_id"]
        )
        upload = UUID(initialized["result"]["upload_id"])
        staged = service.receive(
            token, db["project_a"], upload, 1, [data[:23], data[23:]], request_id=uuid4()
        )
        assert staged["state"] == "staged" and staged["version"] == "3"
        confirm = ConfirmUpload(
            expected_upload_version="3",
            expected_sha256=command.expected_sha256,
            byte_length=len(data),
            reason="SIM confirm",
        )
        result = service.confirm(
            token, db["project_a"], upload, confirm, "confirm-one", request_id=uuid4()
        )
        replay = service.confirm(
            token, db["project_a"], upload, confirm, "confirm-one", request_id=uuid4()
        )
        assert (
            result["result"] == replay["result"]
            and result["operation_id"] == replay["operation_id"]
        )
        assert result["result"]["observation_binding"] == "not_performed"
    with db["engine"].connect() as c:
        files = (
            c.execute(text(f"SELECT * FROM {db['ns']}.evidence_files ORDER BY creation_order"))
            .mappings()
            .all()
        )
        assert len(files) == 2 and all(r["source_kind"] == "user_provided" for r in files)
        assert files[0]["sha256"] == command.expected_sha256
        assert (
            c.execute(text(f"SELECT count(*) FROM {db['ns']}.evidence_captures")).scalar_one() == 1
        )
        assert (
            c.execute(
                text(f"SELECT count(*) FROM {db['ns']}.evidence_coordinate_spaces")
            ).scalar_one()
            == 1
        )
        assert (
            c.execute(
                text(
                    f"SELECT count(*) FROM {db['ns']}.business_audit_events WHERE outcome='committed'"
                )
            ).scalar_one()
            == 2
        )
        assert (
            c.execute(
                text(
                    f"SELECT count(*) FROM {db['ns']}.business_audit_events WHERE outcome='replayed'"
                )
            ).scalar_one()
            == 2
        )
        assert (
            c.execute(text(f"SELECT count(*) FROM {db['ns']}.observation_versions")).scalar_one()
            == 0
        )


def test_revoked_authority_beats_changed_body_and_keyring_failure(upload_db):
    db = upload_db
    command = payload(db, tiny_image())
    with client_for(db) as client:
        login(client, db)
        token = client.cookies.get("citong_dev_session")
        service = build(client, db)
        service.initialize(token, db["project_a"], command, "initialize-one", request_id=uuid4())
        with db["engine"].begin() as c:
            c.execute(
                text(
                    f"UPDATE {db['ns']}.resource_authorizations SET revoked_at=clock_timestamp() WHERE kind='assignment'"
                )
            )
        changed = command.model_copy(update={"reason": "different"})
        for keys in (db["keys"], IdempotencyKeys(2, "k2", {"k2": secrets.token_bytes(32)})):
            service = build(client, db, keys)
            with pytest.raises(AuthError) as error:
                service.initialize(
                    token, db["project_a"], changed, "initialize-one", request_id=uuid4()
                )
            assert error.value.status == 403


def test_cancel_fences_receiving_and_partial_failure_keeps_no_evidence(upload_db):
    db = upload_db
    data = tiny_image()
    command = payload(db, data)
    with client_for(db) as client:
        login(client, db)
        token = client.cookies.get("citong_dev_session")
        service = build(client, db)
        initialized = service.initialize(
            token, db["project_a"], command, "initialize-one", request_id=uuid4()
        )
        upload = UUID(initialized["result"]["upload_id"])
        with pytest.raises(StorageFault, match="UPLOAD_SIZE_MISMATCH"):
            service.receive(token, db["project_a"], upload, 1, [data[:10]], request_id=uuid4())
        status = service.status(token, db["project_a"], upload, request_id=uuid4())
        assert status["state"] == "recoverable_failure"
        lease = service.begin_receive(
            token, db["project_a"], upload, int(status["version"]), request_id=uuid4()
        )
        cancelled = service.cancel(
            token,
            db["project_a"],
            upload,
            CancelUpload(expected_upload_version=str(lease.version), reason="SIM cancel"),
            "cancel-one",
            request_id=uuid4(),
        )
        service.abandon_receive(lease)
        assert cancelled["result"]["state"] == "cancelled"
        assert (
            service.status(token, db["project_a"], upload, request_id=uuid4())["state"]
            == "cancelled"
        )
    assert not list(db["store"].spool_directory.iterdir())
    with db["engine"].connect() as c:
        assert c.execute(text(f"SELECT count(*) FROM {db['ns']}.evidence_files")).scalar_one() == 0


def test_key_rotation_keeps_existing_operation_and_wrong_material_fails_closed(upload_db):
    db = upload_db
    command = payload(db, tiny_image())
    with client_for(db) as client:
        login(client, db)
        token = client.cookies.get("citong_dev_session")
        service = build(client, db)
        first = service.initialize(
            token, db["project_a"], command, "rotation-key", request_id=uuid4()
        )
        wrong = build(client, db, IdempotencyKeys(1, "k1", {"k1": secrets.token_bytes(32)}))
        with pytest.raises(StorageFault, match="IDEMPOTENCY_KEYRING_UNAVAILABLE"):
            wrong.initialize(token, db["project_a"], command, "rotation-key", request_id=uuid4())
        new_key = secrets.token_bytes(32)
        with db["engine"].begin() as c:
            c.execute(
                text(
                    f"UPDATE {db['ns']}.storage_key_epochs SET epoch=2,active_key_id='k2',required_key_ids=ARRAY['k1','k2'],key_commitments=key_commitments||jsonb_build_object('k2',CAST(:commitment AS text))"
                ),
                {"commitment": key_commitment(new_key)},
            )
        with pytest.raises(StorageFault, match="IDEMPOTENCY_KEYRING_UNAVAILABLE"):
            service.initialize(token, db["project_a"], command, "rotation-key", request_id=uuid4())
        missing = build(client, db, IdempotencyKeys(2, "k2", {"k2": new_key}))
        with pytest.raises(StorageFault, match="IDEMPOTENCY_KEYRING_UNAVAILABLE"):
            missing.initialize(token, db["project_a"], command, "rotation-key", request_id=uuid4())
        current = build(client, db, IdempotencyKeys(2, "k2", dict(db["keys"].keys, k2=new_key)))
        replay = current.initialize(
            token, db["project_a"], command, "rotation-key", request_id=uuid4()
        )
        assert (
            replay["operation_id"] == first["operation_id"] and replay["result"] == first["result"]
        )
        with db["engine"].connect() as c:
            assert (
                c.execute(text(f"SELECT count(*) FROM {db['ns']}.upload_operations")).scalar_one()
                == 1
            )


class SimCaptureAdapter:
    """Only this test adapter supplies capture authority; production has none."""

    def __init__(self, db):
        self.db = db

    def resolve(self, connection, resource_id, *, lock):
        db = self.db
        row = (
            connection.execute(
                text(f"SELECT c.* FROM {db['ns']}.evidence_captures c WHERE c.id=:id"),
                {"id": resource_id},
            )
            .mappings()
            .one_or_none()
        )
        if not row:
            return None
        facts = ProbeAdapter(db["ns"]).resolve(connection, db["resource_a"], lock=lock)
        if row["project_id"] != facts.project_id:
            return None
        return replace(
            facts,
            ref=ResourceRef("evidence_capture", resource_id),
            version=1,
            allowed_actions=frozenset({"evidence.download"})
            if "evidence.download" in facts.allowed_actions
            else frozenset(),
        )

    def list_ids(self, connection, project_id):
        return []


def confirmed(client, db, data):
    token = client.cookies.get("citong_dev_session")
    service = build(client, db)
    command = payload(db, data)
    initialized = service.initialize(
        token, db["project_a"], command, "initialize-one", request_id=uuid4()
    )
    upload = UUID(initialized["result"]["upload_id"])
    service.receive(token, db["project_a"], upload, 1, [data], request_id=uuid4())
    result = service.confirm(
        token,
        db["project_a"],
        upload,
        ConfirmUpload(
            expected_upload_version="3",
            expected_sha256=command.expected_sha256,
            byte_length=len(data),
            reason="SIM confirm",
        ),
        "confirm-one",
        request_id=uuid4(),
    )["result"]
    return service, upload, result


def downloader(service, db):
    service.authorization.adapters["evidence_capture"] = SimCaptureAdapter(db)
    return DownloadService(
        service.authorization,
        schema=db["schema"],
        object_store=db["store"],
        keys={"g1": secrets.token_bytes(32)},
        active_key_id="g1",
    )


def test_download_exact_bytes_range_signature_and_real_expiry(upload_db):
    db = upload_db
    data = tiny_image()
    with client_for(db) as client:
        login(client, db)
        token = client.cookies.get("citong_dev_session")
        service, upload, result = confirmed(client, db, data)
        downloads = downloader(service, db)
        issued = downloads.issue(
            token,
            db["project_a"],
            UUID(result["file_id"]),
            UUID(result["capture_id"]),
            request_id=uuid4(),
        )
        grant = UUID(issued["grant_id"])
        with downloads.verified_content(
            token,
            db["project_a"],
            grant,
            issued["token"],
            request_id=uuid4(),
            range_header="bytes=3-17",
        ) as (status, headers, chunks):
            assert (
                status == 206
                and b"".join(chunks) == data[3:18]
                and headers["Cache-Control"] == "no-store"
            )
        with pytest.raises(StorageFault, match="DOWNLOAD_GRANT_INVALID"):
            downloads.check(
                token,
                db["project_a"],
                grant,
                issued["token"][:-1] + ("A" if issued["token"][-1] != "A" else "B"),
                request_id=uuid4(),
            )
        short = downloads.issue(
            token,
            db["project_a"],
            UUID(result["file_id"]),
            UUID(result["capture_id"]),
            request_id=uuid4(),
            lifetime_seconds=1,
        )
        time.sleep(1.05)
        with pytest.raises(StorageFault, match="DOWNLOAD_GRANT_EXPIRED"):
            downloads.check(
                token, db["project_a"], UUID(short["grant_id"]), short["token"], request_id=uuid4()
            )
        with pytest.raises(StorageFault, match="STORAGE_RETAINED_OBJECT"):
            service.cleanup(
                token,
                db["project_a"],
                upload,
                CancelUpload(
                    expected_upload_version=result["version"],
                    reason="SIM illegal original deletion",
                ),
                "cleanup-one",
                request_id=uuid4(),
            )


def test_known_generated_bytes_keep_provenance_and_revocation_stops_next_chunk(upload_db):
    db = upload_db
    data = (
        Path(__file__).resolve().parents[2] / "test-data/images/inspection-test-01.png"
    ).read_bytes()
    with client_for(db) as client:
        login(client, db)
        token = client.cookies.get("citong_dev_session")
        service, _, result = confirmed(client, db, data)
        downloads = downloader(service, db)
        issued = downloads.issue(
            token,
            db["project_a"],
            UUID(result["file_id"]),
            UUID(result["capture_id"]),
            request_id=uuid4(),
        )
        with downloads.verified_content(
            token, db["project_a"], UUID(issued["grant_id"]), issued["token"], request_id=uuid4()
        ) as (_, _, chunks):
            assert next(chunks) == data[:65536]
            with db["engine"].begin() as c:
                c.execute(
                    text(
                        f"UPDATE {db['ns']}.resource_authorizations SET revoked_at=clock_timestamp() WHERE kind='data_use'"
                    )
                )
            with pytest.raises(AuthError) as error:
                next(chunks)
            assert error.value.status == 403
        with db["engine"].connect() as c:
            assert (
                c.execute(
                    text(
                        f"SELECT count(*) FROM {db['ns']}.evidence_files WHERE source_kind='generated_fixture'"
                    )
                ).scalar_one()
                == 2
            )
            assert (
                c.execute(
                    text(f"SELECT captured_at FROM {db['ns']}.evidence_captures")
                ).scalar_one()
                is None
            )


def test_cleanup_claim_failure_resume_exact_keys_and_no_repeated_business_success(
    upload_db, monkeypatch
):
    db = upload_db
    data = tiny_image()
    command = payload(db, data)
    with client_for(db) as client:
        login(client, db)
        token = client.cookies.get("citong_dev_session")
        service = build(client, db)
        initial = service.initialize(
            token, db["project_a"], command, "initialize-one", request_id=uuid4()
        )
        upload = UUID(initial["result"]["upload_id"])
        service.receive(token, db["project_a"], upload, 1, [data], request_id=uuid4())
        service.cancel(
            token,
            db["project_a"],
            upload,
            CancelUpload(expected_upload_version="3", reason="SIM cancel"),
            "cancel-one",
            request_id=uuid4(),
        )
        cleanup = CancelUpload(expected_upload_version="4", reason="SIM cleanup exact owned keys")
        real_delete = db["store"].delete_claimed

        def failed_delete(*args, **kwargs):
            raise StorageFault("STORAGE_IO_UNAVAILABLE")

        monkeypatch.setattr(db["store"], "delete_claimed", failed_delete)
        with pytest.raises(StorageFault, match="STORAGE_IO_UNAVAILABLE"):
            service.cleanup(
                token, db["project_a"], upload, cleanup, "cleanup-one", request_id=uuid4()
            )
        monkeypatch.setattr(db["store"], "delete_claimed", real_delete)
        done = service.cleanup(
            token, db["project_a"], upload, cleanup, "cleanup-one", request_id=uuid4()
        )
        replay = service.cleanup(
            token, db["project_a"], upload, cleanup, "cleanup-one", request_id=uuid4()
        )
        assert done["result"] == replay["result"] and done["result"]["object_count"] == 2
        with db["engine"].connect() as c:
            assert (
                c.execute(
                    text(f"SELECT count(*) FROM {db['ns']}.storage_objects WHERE state='deleted'")
                ).scalar_one()
                == 2
            )
            assert (
                c.execute(
                    text(
                        f"SELECT count(*) FROM {db['ns']}.business_audit_events WHERE event_type='storage.cleanup.completed'"
                    )
                ).scalar_one()
                == 1
            )
            assert (
                c.execute(
                    text(
                        f"SELECT count(*) FROM {db['ns']}.business_audit_events WHERE outcome='failed'"
                    )
                ).scalar_one()
                == 1
            )
