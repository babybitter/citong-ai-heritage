"""PQA-01 regressions with actual baseline/progressive/restart JPEG decoding."""

import io
import random
import struct

import pytest
from PIL import Image
from test_storage_core import expectation

from citong.modules.storage.core import StorageFault, receive_chunks
from citong.modules.storage.images import inspect_image
from citong.modules.storage.jpeg_boundary import JpegBoundaryError, inspect_jpeg_boundary


def jpeg(*, progressive=False, restart=False):
    data = random.Random(123).randbytes(64 * 64 * 3)
    output = io.BytesIO()
    with Image.frombytes("RGB", (64, 64), data) as image:
        image.save(
            output,
            format="JPEG",
            quality=90,
            progressive=progressive,
            restart_marker_blocks=1 if restart else 0,
        )
    return output.getvalue()


def segment(marker, payload):
    return b"\xff" + bytes([marker]) + struct.pack(">H", len(payload) + 2) + payload


@pytest.mark.parametrize("progressive", [False, True])
@pytest.mark.parametrize("restart", [False, True])
def test_valid_baseline_progressive_stuffing_and_restarts_fully_decode(
    tmp_path, progressive, restart
):
    data = jpeg(progressive=progressive, restart=restart)
    framed = inspect_jpeg_boundary(io.BytesIO(data), len(data), 65536)
    assert framed["scans"] > 1 if progressive else framed["scans"] == 1
    assert framed["stuffed_bytes"] > 0
    if restart:
        assert framed["restart_markers"] > 0
    expected = expectation(data, "image/jpeg")
    with receive_chunks([data], expected, spool_directory=tmp_path) as received:
        result = inspect_image(received, expected)
    assert (result["width"], result["height"]) == (64, 64)


@pytest.mark.parametrize("progressive", [False, True])
def test_real_eoi_followed_by_payload_and_extra_eoi_rejected(tmp_path, progressive):
    data = jpeg(progressive=progressive) + b"not an image payload\xff\xd9"
    expected = expectation(data, "image/jpeg")
    with (
        receive_chunks([data], expected, spool_directory=tmp_path) as received,
        pytest.raises(StorageFault, match="IMAGE_DECODE_INVALID"),
    ):
        inspect_image(received, expected)


def test_app_payload_eoi_and_fill_bytes_are_not_mistaken_for_image_boundary(tmp_path):
    original = jpeg(progressive=True)
    # The length-delimited APP payload contains EOI, SOS and stuffed-looking bytes.
    data = (
        original[:2]
        + segment(0xE3, b"owned test\xff\xd9\xff\xda\xff\x00")
        + b"\xff\xff"
        + original[2:-2]
        + b"\xff\xff"
        + original[-2:]
    )
    framed = inspect_jpeg_boundary(io.BytesIO(data), len(data), 65536)
    assert framed["marker_fill_bytes"] == 4 and framed["scans"] > 1
    expected = expectation(data, "image/jpeg")
    with receive_chunks([data], expected, spool_directory=tmp_path) as received:
        assert inspect_image(received, expected)["width"] == 64


@pytest.mark.parametrize("between_scans", [False, True])
def test_metadata_after_sos_is_accumulated_across_all_markers(tmp_path, between_scans):
    data = jpeg(progressive=between_scans)
    # Controlled encoder output has no embedded APP payload containing SOS.
    insertion = (
        data.index(b"\xff\xda", data.index(b"\xff\xda") + 2) if between_scans else len(data) - 2
    )
    additional = segment(0xFE, b"x" * 40000) + segment(0xE3, b"y" * 30000)
    data = data[:insertion] + additional + data[insertion:]
    expected = expectation(data, "image/jpeg")
    with (
        receive_chunks([data], expected, spool_directory=tmp_path) as received,
        pytest.raises(StorageFault, match="IMAGE_METADATA_BUDGET_EXCEEDED"),
    ):
        inspect_image(received, expected)


def test_small_metadata_between_progressive_scans_is_legal_and_decodes(tmp_path):
    data = jpeg(progressive=True)
    insertion = data.index(b"\xff\xda", data.index(b"\xff\xda") + 2)
    data = data[:insertion] + segment(0xFE, b"scan comment") + data[insertion:]
    expected = expectation(data, "image/jpeg")
    with receive_chunks([data], expected, spool_directory=tmp_path) as received:
        assert inspect_image(received, expected)["width"] == 64


@pytest.mark.parametrize("suffix", [b"\xff", b"\xff\x00", b"plain text"])
def test_missing_eoi_and_incomplete_marker_never_accepted(suffix):
    data = jpeg()[:-2] + suffix
    with pytest.raises(JpegBoundaryError, match="IMAGE_DECODE_INVALID"):
        inspect_jpeg_boundary(io.BytesIO(data), len(data), 65536)
