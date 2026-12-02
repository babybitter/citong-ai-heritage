"""Real loopback TCP, bounded slow-reader buffering and interrupted upload.

Explicit test-only server installs the isolated-schema SIM context in Python.
No production setting, HTTP parameter or environment flag enables this reader.
"""

import io
import random
import socket
import time
from contextlib import contextmanager
from threading import Event, Thread
from uuid import UUID, uuid4

import pytest
import uvicorn
from PIL import Image
from sqlalchemy import text
from test_authentication import auth_db as auth_db  # noqa: PLC0414
from test_authentication import login
from test_authorization import permissions_db as permissions_db  # noqa: PLC0414
from test_storage_http import storage_client
from test_storage_s3 import store as store  # noqa: PLC0414
from test_storage_upload_service import confirmed, downloader, payload
from test_storage_upload_service import upload_db as upload_db  # noqa: PLC0414

from citong.modules.identity.authentication import AuthError
from citong.modules.storage.core import StorageFault

pytestmark = pytest.mark.database


@contextmanager
def tcp_server(app):
    # The outer TestClient owns lifespan. Serve the same real app on a kernel
    # socket; do not replace ASGI send/receive or buffer the HTTP response.
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 8192)
    listener.bind(("127.0.0.1", 0))
    listener.listen(8)
    port = listener.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            lifespan="off",
            access_log=False,
            log_level="critical",
            proxy_headers=False,
            timeout_graceful_shutdown=3,
        )
    )
    worker = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started and time.monotonic() < deadline:
            assert worker.is_alive()
            time.sleep(0.01)
        assert server.started
        yield port
    finally:
        server.should_exit = True
        worker.join(timeout=5)
        listener.close()
        assert not worker.is_alive(), "owned loopback server did not exit"


def large_picture():
    stream = io.BytesIO()
    image = Image.frombytes("RGB", (2048, 1536), random.Random(40).randbytes(2048 * 1536 * 3))
    image.save(stream, format="PNG", compress_level=0)
    return stream.getvalue()


@pytest.mark.parametrize("boundary", ["revocation", "expiry"])
def test_real_slow_tcp_authority_loss_stops_future_chunks_but_cannot_recall_buffered_bytes(
    upload_db, monkeypatch, record_property, boundary
):
    db = upload_db
    data = large_picture()
    denied = Event()
    successful_checks = []
    with storage_client(db) as client:
        login(client, db)
        token = client.cookies.get("citong_dev_session")
        service, _, result = confirmed(client, db, data)
        downloads = downloader(service, db)
        client.app.state.storage_downloads = downloads
        granted = downloads.issue(
            token,
            db["project_a"],
            UUID(result["file_id"]),
            UUID(result["capture_id"]),
            request_id=uuid4(),
            lifetime_seconds=2 if boundary == "expiry" else 60,
        )
        real_check = downloads.check

        def observing_check(*args, **kwargs):
            try:
                result = real_check(*args, **kwargs)
            except AuthError:
                denied.set()
                raise
            except StorageFault as error:
                if error.code == "DOWNLOAD_GRANT_EXPIRED":
                    denied.set()
                raise
            successful_checks.append(time.monotonic())
            return result

        monkeypatch.setattr(downloads, "check", observing_check)
        with tcp_server(client.app) as port, socket.socket() as connection:
            connection.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 16384)
            connection.settimeout(4)
            connection.connect(("127.0.0.1", port))
            request = f"GET {granted['content_path']} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nCookie: citong_dev_session={token}\r\nX-Download-Token: {granted['token']}\r\nConnection: close\r\n\r\n"
            connection.sendall(request.encode("ascii"))
            prefix = b""
            while b"\r\n\r\n" not in prefix:
                prefix += connection.recv(4096)
            head, received = prefix.split(b"\r\n\r\n", 1)
            assert head.startswith(b"HTTP/1.1 200")
            if not received:
                received = connection.recv(1)
            assert received, "must observe actual body bytes before revocation"
            before_revoke = len(received)
            if boundary == "revocation":
                with db["engine"].begin() as c:
                    c.execute(
                        text(
                            f"UPDATE {db['ns']}.resource_authorizations SET revoked_at=clock_timestamp() WHERE kind='data_use'"
                        )
                    )
            else:
                # Real elapsed expiry, no forged clock/expires flag. While the
                # receiver stalls, prior send buffers may already contain bytes.
                time.sleep(2.05)
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                chunk = connection.recv(16384)
                if not chunk:
                    break
                received += chunk
                time.sleep(0.01)
            else:
                pytest.fail("slow consumer did not observe bounded stream closure")
            assert denied.is_set(), "real stream must recheck current authority/expiry"
            assert 0 < len(received) < len(data)
            assert received == data[: len(received)]
            assert len(received) > before_revoke, (
                "some already-buffered bytes must remain observable"
            )
            record_property("declared_bytes", len(data))
            record_property("delivered_bytes", len(received))
            record_property("bytes_received_after_revocation", len(received) - before_revoke)
            record_property("successful_current_authorization_checks", len(successful_checks))
            record_property(
                "boundary",
                "Already yielded ASGI/TCP bytes cannot be recalled; subsequent 64 KiB chunks stop on current-authority denial.",
            )
    assert list(db["store"].spool_directory.iterdir()) == []


def test_real_tcp_upload_disconnect_releases_owned_spool_and_receive_lease(upload_db):
    db = upload_db
    data = large_picture()
    with storage_client(db) as client:
        csrf = login(client, db)
        token = client.cookies.get("citong_dev_session")
        service = client.app.state.storage_uploads
        initialized = service.initialize(
            token, db["project_a"], payload(db, data), "tcp-disconnect", request_id=uuid4()
        )
        upload = UUID(initialized["result"]["upload_id"])
        with tcp_server(client.app) as port:
            with socket.create_connection(("127.0.0.1", port), timeout=5) as connection:
                request = f"PUT /api/projects/{db['project_a']}/uploads/{upload}/content HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nCookie: citong_dev_session={token}\r\nOrigin: {db['settings'].auth_public_origin}\r\nX-CSRF-Token: {csrf}\r\nX-Upload-Version: 1\r\nContent-Type: application/octet-stream\r\nContent-Length: {len(data)}\r\nConnection: close\r\n\r\n"
                connection.sendall(request.encode("ascii") + data[:4096])
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    state = service.status(token, db["project_a"], upload, request_id=uuid4())
                    if state["state"] == "receiving":
                        break
                    time.sleep(0.02)
                assert state["state"] == "receiving"
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                state = service.status(token, db["project_a"], upload, request_id=uuid4())
                if state["state"] == "recoverable_failure":
                    break
                time.sleep(0.02)
            assert state["state"] == "recoverable_failure" and state["version"] == "3"
            with db["engine"].connect() as c:
                assert (
                    c.execute(text(f"SELECT lease_id FROM {db['ns']}.upload_intents")).scalar_one()
                    is None
                )
                assert (
                    c.execute(text(f"SELECT count(*) FROM {db['ns']}.evidence_files")).scalar_one()
                    == 0
                )
    assert list(db["store"].spool_directory.iterdir()) == []
