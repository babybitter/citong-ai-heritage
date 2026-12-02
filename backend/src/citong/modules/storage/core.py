"""Owned temporary bytes and immutable-key S3 IO; no database locks or permissions.

The future authorized service owns intent/operation/fencing and audit. Successful
IO here does not create evidence or authorize a capture, download or cleanup.
"""

import hashlib
import re
import tempfile
from collections.abc import Iterable
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError

CHUNK_BYTES = 65536
SHA256 = re.compile(r"[a-f0-9]{64}\Z")


class StorageFault(ValueError):
    """Fixed code only; never serialize vendor errors, keys or sensitive filenames."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class ContentExpectation:
    sha256: str
    byte_length: int
    media_type: str
    max_bytes: int = 20 * 1024 * 1024

    def __post_init__(self):
        if (
            not isinstance(self.sha256, str)
            or not SHA256.fullmatch(self.sha256)
            or type(self.byte_length) is not int
            or type(self.max_bytes) is not int
            or not 0 < self.byte_length <= self.max_bytes <= 20 * 1024 * 1024
            or self.media_type not in {"image/png", "image/jpeg", "image/webp"}
        ):
            raise StorageFault("UPLOAD_EXPECTATION_INVALID")


@dataclass(frozen=True)
class ReceivedBytes:
    path: Path
    sha256: str
    byte_length: int


@dataclass(frozen=True)
class ObjectLocator:
    """Server-generated IDs only; clients cannot choose a storage path."""

    project_id: UUID
    object_id: UUID
    generation: int

    def __post_init__(self):
        if (
            not isinstance(self.project_id, UUID)
            or not isinstance(self.object_id, UUID)
            or type(self.generation) is not int
            or not 0 < self.generation <= 9223372036854775807
        ):
            raise StorageFault("STORAGE_LOCATOR_INVALID")

    @property
    def key(self):
        return f"evidence/{self.project_id.hex}/{self.object_id.hex}/{self.generation}"

    def metadata(self, expectation):
        return {
            "project": self.project_id.hex,
            "object": self.object_id.hex,
            "generation": str(self.generation),
            "sha256": expectation.sha256,
        }


@contextmanager
def receive_chunks(
    chunks: Iterable[bytes], expectation: ContentExpectation, *, spool_directory: Path
):
    """Count actual bytes, hash, and always unlink the one owned spool file."""
    if not spool_directory.is_dir():
        raise StorageFault("STORAGE_SPOOL_UNAVAILABLE")
    owned = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w+b", prefix="citong-owned-", suffix=".bin", dir=spool_directory, delete=False
        ) as spool:
            owned = Path(spool.name)
            digest, size = hashlib.sha256(), 0
            for chunk in chunks:
                if not isinstance(chunk, bytes):
                    raise StorageFault("UPLOAD_CHUNK_INVALID")
                size += len(chunk)
                if size > expectation.byte_length or size > expectation.max_bytes:
                    raise StorageFault("UPLOAD_SIZE_EXCEEDED")
                digest.update(chunk)
                spool.write(chunk)
            if size != expectation.byte_length:
                raise StorageFault("UPLOAD_SIZE_MISMATCH")
            if digest.hexdigest() != expectation.sha256:
                raise StorageFault("UPLOAD_HASH_MISMATCH")
        yield ReceivedBytes(owned, digest.hexdigest(), size)
    finally:
        if owned is not None:
            # Exact NamedTemporaryFile result, never a server listing or user path.
            owned.unlink(missing_ok=True)


def file_chunks(stream: BinaryIO):
    while data := stream.read(CHUNK_BYTES):
        yield data


def _vendor_fault(exc):
    if isinstance(exc, ClientError):
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if status in (404,):
            return StorageFault("STORAGE_OBJECT_MISSING")
        if status in (409, 412):
            return StorageFault("STORAGE_OBJECT_ALREADY_EXISTS")
    return StorageFault("STORAGE_IO_UNAVAILABLE")


class ObjectStore:
    """Internal IO only. The service must establish a current fenced authority."""

    def __init__(self, client, bucket: str, spool_directory: Path):
        if not bucket or not spool_directory.is_dir():
            raise StorageFault("STORAGE_CONFIGURATION_INVALID")
        self.client, self.bucket, self.spool_directory = client, bucket, spool_directory

    def put_new(self, locator: ObjectLocator, received: ReceivedBytes, expectation):
        if (received.sha256, received.byte_length) != (
            expectation.sha256,
            expectation.byte_length,
        ):
            raise StorageFault("STORAGE_INPUT_MISMATCH")
        try:
            with received.path.open("rb") as stream:
                response = self.client.put_object(
                    Bucket=self.bucket,
                    Key=locator.key,
                    Body=stream,
                    ContentLength=expectation.byte_length,
                    ContentType=expectation.media_type,
                    Metadata=locator.metadata(expectation),
                    IfNoneMatch="*",
                )
        except (ClientError, BotoCoreError, OSError) as exc:
            # Ambiguous failures require exact-key reconciliation, not blind overwrite.
            raise _vendor_fault(exc) from None
        return response.get("VersionId")

    @contextmanager
    def read_verified(self, locator, expectation, *, version_id=None):
        options = {"VersionId": version_id} if version_id else {}
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=locator.key, **options)
        except (ClientError, BotoCoreError) as exc:
            raise _vendor_fault(exc) from None
        with closing(response["Body"]) as body:
            if (
                response.get("Metadata") != locator.metadata(expectation)
                or response.get("ContentLength") != expectation.byte_length
                or response.get("ContentType") != expectation.media_type
            ):
                raise StorageFault("STORAGE_OBJECT_BINDING_MISMATCH")
            try:
                with receive_chunks(
                    file_chunks(body), expectation, spool_directory=self.spool_directory
                ) as verified:
                    yield verified
            except (ClientError, BotoCoreError, OSError):
                raise StorageFault("STORAGE_IO_UNAVAILABLE") from None

    def delete_claimed(self, locator, expectation, *, version_id=None):
        """Only after caller's persisted cleanup claim excludes registration/holds.

        This method cannot establish a database fence by itself. Immutable keys
        must only be written with put_new, so an owned key is never repurposed.
        """
        options = {"VersionId": version_id} if version_id else {}
        try:
            metadata = self.client.head_object(Bucket=self.bucket, Key=locator.key, **options)
            if metadata.get("Metadata") != locator.metadata(expectation):
                raise StorageFault("STORAGE_CLEANUP_BINDING_MISMATCH")
            self.client.delete_object(Bucket=self.bucket, Key=locator.key, **options)
            try:
                self.client.head_object(Bucket=self.bucket, Key=locator.key, **options)
            except ClientError as exc:
                if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 404:
                    return
                raise
            raise StorageFault("STORAGE_CLEANUP_UNCONFIRMED")
        except ClientError as exc:
            if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 404:
                return
            raise _vendor_fault(exc) from None
        except BotoCoreError:
            raise StorageFault("STORAGE_IO_UNAVAILABLE") from None
