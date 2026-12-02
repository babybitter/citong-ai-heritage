"""Opt-in real native S3, exact owned UUID keys; no DB/HTTP authorization claim."""

import hashlib
import json
import os
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import pytest

from citong.infrastructure.health import object_client
from citong.modules.storage.core import (
    ContentExpectation,
    ObjectLocator,
    ObjectStore,
    StorageFault,
    receive_chunks,
)
from citong.modules.storage.images import derive_png, inspect_image
from citong.settings import Settings


@pytest.fixture
def store(tmp_path):
    env_file = os.environ.get("CITONG_STORAGE_TEST_ENV_FILE")
    if not env_file:
        pytest.skip("explicit native-test storage environment required")
    before = {k: v for k, v in os.environ.items() if k.startswith("CITONG_")}
    try:
        for key in before:
            os.environ.pop(key)
        settings = Settings(_env_file=env_file)
    finally:
        os.environ.update(before)
    endpoint = urlsplit(settings.s3_endpoint)
    assert settings.app_env == "test" and settings.s3_bucket == "citong-test"
    assert (endpoint.scheme, endpoint.hostname, endpoint.port) == ("http", "127.0.0.1", 28333)
    with closing(object_client(settings)) as client:
        yield ObjectStore(client, settings.s3_bucket, tmp_path)


@pytest.mark.parametrize("image_number", range(1, 6))
def test_known_fixture_actual_decode_upload_readback_derive_and_cleanup(store, image_number):
    root = Path(__file__).resolve().parents[2]
    source = root / f"test-data/images/inspection-test-{image_number:02d}.png"
    data = source.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    fixture_records = json.loads(
        (root / "docs/deliverables/T037/candidate-provenance-fixtures.json").read_text(
            encoding="utf8"
        )
    )
    record = next(
        x for x in fixture_records["fixtures"] if x["id"] == f"inspection-test-{image_number:02d}"
    )
    assert record["file_sha256"] == digest and record["source_kind"] == "generated_fixture"
    assert record["captured_at"] is None
    expected = ContentExpectation(digest, len(data), "image/png")
    original = ObjectLocator(uuid4(), uuid4(), 1)
    derived_locator = ObjectLocator(original.project_id, uuid4(), 1)
    attempted = []
    try:
        with receive_chunks([data], expected, spool_directory=store.spool_directory) as received:
            inspected = inspect_image(received, expected)
            assert inspected["hard_memory_limit"]
            attempted.append((original, expected))
            store.put_new(original, received, expected)
            with store.read_verified(original, expected) as actual:
                assert actual.path.read_bytes() == data
            with pytest.raises(StorageFault, match="STORAGE_OBJECT_ALREADY_EXISTS"):
                store.put_new(original, received, expected)
            with derive_png(
                received, expected, spool_directory=store.spool_directory, thumbnail_edge=256
            ) as (derived, derived_expected, metadata):
                attempted.append((derived_locator, derived_expected))
                store.put_new(derived_locator, derived, derived_expected)
                with store.read_verified(derived_locator, derived_expected) as actual:
                    assert (
                        hashlib.sha256(actual.path.read_bytes()).hexdigest()
                        == derived_expected.sha256
                    )
                assert max(metadata["derived"]["width"], metadata["derived"]["height"]) <= 256
            with store.read_verified(original, expected) as actual:
                assert actual.sha256 == digest and actual.path.read_bytes() == data
            assert source.read_bytes() == data
    finally:
        # No DB claim in this IO-only test: only these fresh, unregistered keys exist.
        for locator, expectation in attempted:
            store.delete_claimed(locator, expectation)
    assert list(store.spool_directory.iterdir()) == []


def test_wrong_generation_metadata_does_not_read_or_delete_another_owned_object(store):
    from test_storage_core import expectation, picture

    data = picture()
    expected = expectation(data)
    locator = ObjectLocator(uuid4(), uuid4(), 1)
    try:
        with receive_chunks([data], expected, spool_directory=store.spool_directory) as received:
            store.put_new(locator, received, expected)
        false_expected = ContentExpectation("0" * 64, len(data), "image/png")
        with (
            pytest.raises(StorageFault, match="STORAGE_OBJECT_BINDING_MISMATCH"),
            store.read_verified(locator, false_expected),
        ):
            pytest.fail("wrong binding read")
        with pytest.raises(StorageFault, match="STORAGE_CLEANUP_BINDING_MISMATCH"):
            store.delete_claimed(locator, false_expected)
        with store.read_verified(locator, expected) as actual:
            assert actual.path.read_bytes() == data
    finally:
        store.delete_claimed(locator, expected)
