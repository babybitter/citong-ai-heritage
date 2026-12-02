"""Actual bounded spool/isolated decoder tests; no professional or field claims."""

import hashlib
import io
import json
import struct
import subprocess
import sys
import threading
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from PIL import Image, PngImagePlugin

from citong.modules.storage.core import ContentExpectation, StorageFault, receive_chunks
from citong.modules.storage.images import ImageLimits, derive_png, inspect_image


def expectation(data, media_type="image/png"):
    return ContentExpectation(hashlib.sha256(data).hexdigest(), len(data), media_type)


def picture(format="PNG", size=(12, 8), **save_options):
    data = io.BytesIO()
    with Image.new("RGB", size, (20, 40, 60)) as image:
        image.save(data, format=format, **save_options)
    return data.getvalue()


def test_spool_counts_actual_bytes_and_removes_exact_owned_file(tmp_path):
    data = picture()
    untouched = tmp_path / "unrelated.txt"
    untouched.write_text("keep")
    with receive_chunks(
        [data[:7], b"", data[7:]], expectation(data), spool_directory=tmp_path
    ) as received:
        assert received.path.read_bytes() == data
        assert received.sha256 == hashlib.sha256(data).hexdigest()
        owned = received.path
    assert not owned.exists() and untouched.read_text() == "keep"


@pytest.mark.parametrize("failure", ["extra", "short", "wrong_hash", "invalid_chunk", "disconnect"])
def test_failed_receive_never_leaves_a_spool_or_trusts_client_length(tmp_path, failure):
    data = picture()
    expected = expectation(data)
    chunks = [data]
    if failure == "extra":
        chunks += [b"x"]
    elif failure == "short":
        chunks = [data[:-1]]
    elif failure == "wrong_hash":
        expected = replace(expected, sha256="0" * 64)
    elif failure == "invalid_chunk":
        chunks = ["not bytes"]
    else:

        def interrupted():
            yield data[:4]
            raise ConnectionError("controlled disconnect")

        chunks = interrupted()
    with (
        pytest.raises((StorageFault, ConnectionError)),
        receive_chunks(chunks, expected, spool_directory=tmp_path),
    ):
        pytest.fail("invalid upload yielded trusted bytes")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "format,mime", [("PNG", "image/png"), ("JPEG", "image/jpeg"), ("WEBP", "image/webp")]
)
def test_full_decode_valid_static_formats_has_actual_hard_limit_and_metrics(tmp_path, format, mime):
    data = picture(format)
    expected = expectation(data, mime)
    with receive_chunks([data], expected, spool_directory=tmp_path) as received:
        result = inspect_image(received, expected)
    assert (result["width"], result["height"], result["exif_orientation"]) == (12, 8, 1)
    assert result["decoder_version"] == "13.0.0"
    assert result["hard_memory_limit"] in {"windows_job_process_commit", "posix_rlimit_as"}
    assert result["memory"]["peak_working_set_bytes"] > 0


@pytest.mark.parametrize(
    "format,mime", [("PNG", "image/png"), ("JPEG", "image/jpeg"), ("WEBP", "image/webp")]
)
@pytest.mark.parametrize("change", ["truncated", "appended"])
def test_corrupt_container_or_appended_payload_rejected(tmp_path, format, mime, change):
    data = picture(format)
    data = data[:-11] if change == "truncated" else data + b"<script>not-image</script>"
    expected = expectation(data, mime)
    with (
        receive_chunks([data], expected, spool_directory=tmp_path) as received,
        pytest.raises(StorageFault, match="IMAGE_"),
    ):
        inspect_image(received, expected)


def test_extension_and_declared_mime_do_not_override_actual_format(tmp_path):
    data = picture("JPEG")
    expected = expectation(data, "image/png")
    with (
        receive_chunks([data], expected, spool_directory=tmp_path) as received,
        pytest.raises(StorageFault, match="IMAGE_MEDIA_TYPE_MISMATCH"),
    ):
        inspect_image(received, expected)


@pytest.mark.parametrize("compressed", [False, True])
def test_metadata_budget_including_compressed_text(tmp_path, compressed):
    info = PngImagePlugin.PngInfo()
    info.add_text("description", "x" * 200000, zip=compressed)
    data = picture(pnginfo=info)
    expected = expectation(data)
    with (
        receive_chunks([data], expected, spool_directory=tmp_path) as received,
        pytest.raises(StorageFault, match="IMAGE_(METADATA_BUDGET_EXCEEDED|DECODE_INVALID)"),
    ):
        inspect_image(received, expected)


def test_animated_image_is_not_silently_reduced_to_first_frame(tmp_path):
    output = io.BytesIO()
    with Image.new("RGB", (3, 2), "red") as a, Image.new("RGB", (3, 2), "blue") as b:
        a.save(output, format="PNG", save_all=True, append_images=[b], duration=100, loop=0)
    data = output.getvalue()
    expected = expectation(data)
    with (
        receive_chunks([data], expected, spool_directory=tmp_path) as received,
        pytest.raises(StorageFault, match="IMAGE_MULTIFRAME_REJECTED"),
    ):
        inspect_image(received, expected)


def png_chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def test_80_megapixel_small_compressed_header_rejected_before_pixel_decode(tmp_path):
    data = b"\x89PNG\r\n\x1a\n" + png_chunk(
        b"IHDR", struct.pack(">IIBBBBB", 10000, 8000, 8, 2, 0, 0, 0)
    )
    data += png_chunk(b"IDAT", zlib.compress(b"\0")) + png_chunk(b"IEND", b"")
    expected = expectation(data)
    with (
        receive_chunks([data], expected, spool_directory=tmp_path) as received,
        pytest.raises(StorageFault, match="IMAGE_PIXEL_BUDGET_EXCEEDED"),
    ):
        inspect_image(received, expected)


def test_pixel_working_budget_is_independent_of_compressed_file_size(tmp_path):
    data = picture(size=(1000, 1000))
    expected = expectation(data)
    with (
        receive_chunks([data], expected, spool_directory=tmp_path) as received,
        pytest.raises(StorageFault, match="IMAGE_WORKING_BUDGET_EXCEEDED"),
    ):
        inspect_image(
            received, expected, limits=ImageLimits(estimated_working_bytes=8 * 1024 * 1024)
        )


@pytest.mark.parametrize(
    "orientation,corners",
    [
        (1, "RGBY"),
        (2, "GRYB"),
        (3, "YBGR"),
        (4, "BYRG"),
        (5, "RBGY"),
        (6, "BRYG"),
        (7, "YGBR"),
        (8, "GYRB"),
    ],
)
def test_exif_normalized_pixels_dimensions_and_original_bytes(tmp_path, orientation, corners):
    palette = {"R": (255, 0, 0), "G": (0, 255, 0), "B": (0, 0, 255), "Y": (255, 255, 0)}
    output = io.BytesIO()
    with Image.new("RGB", (12, 8)) as image:
        for box, color in zip([(0, 0, 6, 4), (6, 0, 12, 4), (0, 4, 6, 8), (6, 4, 12, 8)], "RGBY"):
            image.paste(palette[color], box)
        exif = Image.Exif()
        exif[274] = orientation
        exif[270] = "private test metadata, must not leak into derivative"
        image.save(output, format="JPEG", quality=100, subsampling=0, exif=exif)
    original = output.getvalue()
    expected = expectation(original, "image/jpeg")
    with (
        receive_chunks([original], expected, spool_directory=tmp_path) as received,
        derive_png(received, expected, spool_directory=tmp_path) as (derived, target, result),
    ):
        assert received.path.read_bytes() == original
        assert derived.path != received.path
        with Image.open(derived.path) as normalized:
            assert normalized.size == ((8, 12) if orientation >= 5 else (12, 8))
            assert normalized.getexif().get(274, 1) == 1 and not normalized.info
            locations = [
                (0, 0),
                (normalized.width - 1, 0),
                (0, normalized.height - 1),
                (normalized.width - 1, normalized.height - 1),
            ]
            for point, color in zip(locations, corners):
                actual = normalized.getpixel(point)
                assert max(abs(a - b) for a, b in zip(actual, palette[color])) <= 4
        assert target.sha256 == hashlib.sha256(derived.path.read_bytes()).hexdigest()
        assert result["derived"]["metadata_stripped"] is True
    assert list(tmp_path.iterdir()) == []


def test_output_budget_failure_cleans_only_derivative_and_preserves_original(tmp_path):
    data = picture()
    expected = expectation(data)
    with receive_chunks([data], expected, spool_directory=tmp_path) as received:
        with (
            pytest.raises(StorageFault, match="IMAGE_OUTPUT_BUDGET_EXCEEDED"),
            derive_png(
                received, expected, spool_directory=tmp_path, limits=ImageLimits(output_bytes=20)
            ),
        ):
            pytest.fail("oversize output yielded")
        assert received.path.read_bytes() == data and list(tmp_path.iterdir()) == [received.path]


def test_hard_process_memory_limit_really_denies_allocation():
    code = """
import json
from citong.modules.storage.process_limits import apply_memory_limit, memory_metrics
kind=apply_memory_limit(96*1024*1024)
try:
    excessive=bytearray(256*1024*1024)
except MemoryError:
    print(json.dumps({'denied':True,'kind':kind,'memory':memory_metrics()}))
else:
    raise SystemExit('hard limit not enforced')
"""
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=10, check=False
    )
    assert result.returncode == 0
    assert json.loads(result.stdout)["denied"] is True


def test_parallel_decoder_requests_are_bounded_without_an_unlimited_queue(tmp_path):
    data = picture(size=(1200, 800))
    expected = expectation(data)
    barrier = threading.Barrier(2)
    with receive_chunks([data], expected, spool_directory=tmp_path) as received:

        def attempt():
            barrier.wait(timeout=5)
            try:
                inspect_image(received, expected)
                return "decoded"
            except StorageFault as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: attempt(), range(2)))
    assert sorted(results) == ["IMAGE_DECODER_BUSY", "decoded"]
