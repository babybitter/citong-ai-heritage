"""Real PG/S3 ASGI boundary tests; SIM registration is explicit and test-only."""

from contextlib import contextmanager

from fastapi.testclient import TestClient
from test_authentication import auth_db as auth_db  # noqa: PLC0414
from test_authentication import headers, login
from test_authorization import permissions_db as permissions_db  # noqa: PLC0414
from test_storage_s3 import store as store  # noqa: PLC0414
from test_storage_upload_service import build, downloader, payload, tiny_image
from test_storage_upload_service import upload_db as upload_db  # noqa: PLC0414

from citong.main import create_app


@contextmanager
def storage_client(db):
    app = create_app(db["settings"])
    with TestClient(app) as client:
        app.state.storage_uploads = build(client, db)
        app.state.storage_downloads = downloader(app.state.storage_uploads, db)
        yield client


def test_actual_http_upload_and_download_head_range(upload_db):
    db = upload_db
    data = tiny_image()
    base = f"/api/projects/{db['project_a']}/uploads"
    with storage_client(db) as client:
        csrf = login(client, db)
        h = dict(headers(csrf), **{"Idempotency-Key": "http-initialize"})
        initialized = client.post(base, json=payload(db, data).model_dump(mode="json"), headers=h)
        assert initialized.status_code == 201, initialized.text
        assert initialized.headers["X-Request-ID"] == initialized.json()["request_id"]
        upload = initialized.json()["result"]["upload_id"]
        received = client.put(
            base + f"/{upload}/content",
            content=data,
            headers=dict(
                headers(csrf),
                **{"X-Upload-Version": "1", "Content-Type": "application/octet-stream"},
            ),
        )
        assert received.status_code == 204 and received.content == b"", received.text
        body = {
            "expected_upload_version": "3",
            "expected_sha256": payload(db, data).expected_sha256,
            "byte_length": len(data),
            "reason": "SIM HTTP confirm",
        }
        confirmed = client.post(
            base + f"/{upload}/confirm",
            json=body,
            headers=dict(headers(csrf), **{"Idempotency-Key": "http-confirm"}),
        )
        assert confirmed.status_code == 201, confirmed.text
        result = confirmed.json()["result"]
        granted = client.post(
            f"/api/projects/{db['project_a']}/evidence/{result['file_id']}/download-grants",
            json={"capture_id": result["capture_id"]},
            headers=headers(csrf),
        )
        assert granted.status_code == 201, granted.text
        grant = granted.json()
        download_headers = {"X-Download-Token": grant["token"]}
        head = client.head(grant["content_path"], headers=download_headers)
        assert (
            head.status_code == 200
            and head.content == b""
            and head.headers["Content-Length"] == str(len(data))
        )
        full = client.get(grant["content_path"], headers=download_headers)
        assert full.status_code == 200 and full.content == data
        part = client.get(grant["content_path"], headers=dict(download_headers, Range="bytes=4-12"))
        assert part.status_code == 206 and part.content == data[4:13]
        assert part.headers["Content-Range"] == f"bytes 4-12/{len(data)}"
        invalid = client.get(
            grant["content_path"], headers=dict(download_headers, Range="bytes=0-1,4-5")
        )
        assert (
            invalid.status_code == 416
            and invalid.json()["error"]["code"] == "DOWNLOAD_RANGE_INVALID"
        )
        leaking = client.get(grant["content_path"] + "?token=untrusted", headers=download_headers)
        assert leaking.status_code == 422
    assert not list(db["store"].spool_directory.iterdir())


def test_default_unconfigured_context_and_strict_http_refusals(upload_db):
    db = upload_db
    data = tiny_image()
    base = f"/api/projects/{db['project_a']}/uploads"
    with storage_client(db) as client:
        csrf = login(client, db)
        body = payload(db, data).model_dump(mode="json")
        extra = client.post(
            base,
            json=dict(body, source_kind="field_record"),
            headers=dict(headers(csrf), **{"Idempotency-Key": "extra-field"}),
        )
        assert extra.status_code == 422 and extra.json()["error"]["fields"] == ["request"]
        wrong_origin = client.post(
            base,
            json=body,
            headers={
                "Origin": "https://untrusted.invalid",
                "X-CSRF-Token": csrf,
                "Idempotency-Key": "wrong-origin",
            },
        )
        assert wrong_origin.status_code == 403
        no_csrf = client.post(
            base,
            json=body,
            headers={"Origin": db["settings"].auth_public_origin, "Idempotency-Key": "no-csrf-key"},
        )
        assert no_csrf.status_code == 403
        duplicate = client.post(
            base,
            json=body,
            headers=[
                *headers(csrf).items(),
                ("Idempotency-Key", "first-key"),
                ("Idempotency-Key", "second-key"),
            ],
        )
        assert duplicate.status_code == 422
        client.app.state.storage_uploads = None
        unconfigured = client.post(
            base, json=body, headers=dict(headers(csrf), **{"Idempotency-Key": "not-available"})
        )
        assert (
            unconfigured.status_code == 503
            and unconfigured.json()["error"]["code"] == "AUTHORIZATION_RESOURCE_UNAVAILABLE"
        )
