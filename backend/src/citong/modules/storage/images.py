"""Bounded subprocess image decoding; no image is trusted by its extension."""

import hashlib
import json
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

from citong.modules.storage.core import ContentExpectation, ReceivedBytes, StorageFault

_DECODER_SLOTS = threading.BoundedSemaphore(1)


@dataclass(frozen=True)
class ImageLimits:
    max_pixels: int = 8_000_000
    max_dimension: int = 16000
    metadata_bytes: int = 65536
    estimated_working_bytes: int = 256 * 1024 * 1024
    process_memory_bytes: int = 384 * 1024 * 1024
    timeout_seconds: int = 15
    output_bytes: int = 20 * 1024 * 1024

    def __post_init__(self):
        ceilings = (
            8_000_000,
            16000,
            65536,
            256 * 1024 * 1024,
            512 * 1024 * 1024,
            30,
            20 * 1024 * 1024,
        )
        if any(
            type(value) is not int or not 0 < value <= upper
            for value, upper in zip(asdict(self).values(), ceilings)
        ):
            raise StorageFault("IMAGE_LIMITS_INVALID")
        if self.process_memory_bytes < 64 * 1024 * 1024:
            raise StorageFault("IMAGE_LIMITS_INVALID")


def _run(received, expectation, limits, *, output=None, thumbnail_edge=None):
    # One hard-bounded child per API process; total deployment worker count still
    # needs an explicit capacity budget. Busy work is rejected, never queued here.
    if not _DECODER_SLOTS.acquire(blocking=False):
        raise StorageFault("IMAGE_DECODER_BUSY")
    try:
        return _run_child(
            received, expectation, limits, output=output, thumbnail_edge=thumbnail_edge
        )
    finally:
        _DECODER_SLOTS.release()


def _run_child(received, expectation, limits, *, output=None, thumbnail_edge=None):
    payload = {
        "input": str(received.path.resolve()),
        "expected": asdict(expectation),
        "limits": asdict(limits),
        "output": str(output.resolve()) if output else None,
        "thumbnail_edge": thumbnail_edge,
    }
    if thumbnail_edge is not None and (
        type(thumbnail_edge) is not int or not 1 <= thumbnail_edge <= 4096
    ):
        raise StorageFault("IMAGE_THUMBNAIL_LIMIT_INVALID")
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "citong.modules.storage.image_worker"],
            input=json.dumps(payload),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf8",
            timeout=limits.timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise StorageFault("IMAGE_DECODE_TIMEOUT") from None
    except OSError:
        raise StorageFault("IMAGE_DECODER_UNAVAILABLE") from None
    if proc.returncode != 0 or len(proc.stdout) > 8192:
        raise StorageFault("IMAGE_DECODER_RESOURCE_FAILURE")
    try:
        result = json.loads(proc.stdout)
    except (ValueError, TypeError):
        raise StorageFault("IMAGE_DECODER_UNAVAILABLE") from None
    if result.get("status") != "ok":
        code = result.get("code")
        allowed = {
            "IMAGE_DECODE_INVALID",
            "IMAGE_MEDIA_TYPE_MISMATCH",
            "IMAGE_MULTIFRAME_REJECTED",
            "IMAGE_PIXEL_BUDGET_EXCEEDED",
            "IMAGE_METADATA_BUDGET_EXCEEDED",
            "IMAGE_WORKING_BUDGET_EXCEEDED",
            "IMAGE_MEMORY_LIMIT_UNAVAILABLE",
            "IMAGE_MEMORY_LIMIT_INVALID",
            "IMAGE_MEMORY_METRIC_UNAVAILABLE",
            "IMAGE_OUTPUT_BUDGET_EXCEEDED",
            "IMAGE_DECODER_RESOURCE_FAILURE",
            "UPLOAD_HASH_MISMATCH",
            "UPLOAD_SIZE_MISMATCH",
            "IMAGE_ORIENTATION_INVALID",
        }
        raise StorageFault(code if code in allowed else "IMAGE_DECODE_INVALID")
    if (result.get("sha256"), result.get("byte_length")) != (
        expectation.sha256,
        expectation.byte_length,
    ):
        raise StorageFault("IMAGE_DECODER_BINDING_MISMATCH")
    return result


def inspect_image(received, expectation, *, limits=ImageLimits()):
    return _run(received, expectation, limits)


@contextmanager
def derive_png(
    received, expectation, *, spool_directory: Path, thumbnail_edge=None, limits=ImageLimits()
):
    """Yield a distinct metadata-stripped normalized PNG; original never rewritten."""
    with tempfile.NamedTemporaryFile(
        prefix="citong-derived-", suffix=".png", dir=spool_directory, delete=False
    ) as target:
        output = Path(target.name)
    try:
        result = _run(received, expectation, limits, output=output, thumbnail_edge=thumbnail_edge)
        data = output.read_bytes()
        if not 0 < len(data) <= limits.output_bytes:
            raise StorageFault("IMAGE_OUTPUT_BUDGET_EXCEEDED")
        derived = ReceivedBytes(output, hashlib.sha256(data).hexdigest(), len(data))
        yield derived, ContentExpectation(derived.sha256, derived.byte_length, "image/png"), result
    finally:
        output.unlink(missing_ok=True)
