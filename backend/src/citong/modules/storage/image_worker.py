"""Isolated decoder subprocess. Only bounded fixed metadata returns to parent."""

import hashlib
import json
import sys
import warnings
from pathlib import Path

from citong.modules.storage.jpeg_boundary import JpegBoundaryError, inspect_jpeg_boundary
from citong.modules.storage.process_limits import apply_memory_limit, memory_metrics


class ImageRejection(ValueError):
    pass


def reject(code):
    raise ImageRejection(code)


def metadata_size(info):
    size = 0
    for key, value in info.items():
        size += len(str(key).encode("utf8"))
        if isinstance(value, bytes):
            size += len(value)
        elif isinstance(value, str):
            size += len(value.encode("utf8"))
        elif isinstance(value, (int, float, bool)) or value is None:
            size += 32
        else:
            size += len(repr(value).encode("utf8"))
    return size


def check_envelope(path, media_type, size, budget):
    """Reject appended payloads and oversized container metadata before Pillow."""
    with path.open("rb") as stream:
        if media_type == "image/png":
            if stream.read(8) != b"\x89PNG\r\n\x1a\n":
                reject("IMAGE_MEDIA_TYPE_MISMATCH")
            metadata = 0
            while stream.tell() < size:
                header = stream.read(8)
                if len(header) != 8:
                    reject("IMAGE_DECODE_INVALID")
                length, kind = int.from_bytes(header[:4], "big"), header[4:]
                if length + 4 > size - stream.tell():
                    reject("IMAGE_DECODE_INVALID")
                if kind not in {b"IHDR", b"IDAT", b"IEND"}:
                    metadata += length
                    if metadata > budget:
                        reject("IMAGE_METADATA_BUDGET_EXCEEDED")
                stream.seek(length + 4, 1)
                if kind == b"IEND":
                    if length != 0 or stream.tell() != size:
                        reject("IMAGE_DECODE_INVALID")
                    return
            reject("IMAGE_DECODE_INVALID")
        elif media_type == "image/webp":
            header = stream.read(12)
            if len(header) != 12 or header[:4] != b"RIFF" or header[8:] != b"WEBP":
                reject("IMAGE_MEDIA_TYPE_MISMATCH")
            if int.from_bytes(header[4:8], "little") + 8 != size:
                reject("IMAGE_DECODE_INVALID")
            metadata = 0
            while stream.tell() < size:
                header = stream.read(8)
                if len(header) != 8:
                    reject("IMAGE_DECODE_INVALID")
                length = int.from_bytes(header[4:], "little")
                if length + length % 2 > size - stream.tell():
                    reject("IMAGE_DECODE_INVALID")
                if header[:4] in {b"EXIF", b"ICCP", b"XMP "}:
                    metadata += length
                    if metadata > budget:
                        reject("IMAGE_METADATA_BUDGET_EXCEEDED")
                stream.seek(length + length % 2, 1)
        else:
            try:
                inspect_jpeg_boundary(stream, size, budget)
            except JpegBoundaryError as exc:
                reject(str(exc))


class BoundedOutput:
    def __init__(self, file, budget):
        self.file, self.budget = file, budget

    def write(self, data):
        if self.file.tell() + len(data) > self.budget:
            reject("IMAGE_OUTPUT_BUDGET_EXCEEDED")
        return self.file.write(data)

    def flush(self):
        return self.file.flush()


def decode(payload):
    limits, expected = payload["limits"], payload["expected"]
    applied = apply_memory_limit(limits["process_memory_bytes"])
    from PIL import Image, ImageFile, ImageOps, PngImagePlugin, __version__

    Image.MAX_IMAGE_PIXELS = limits["max_pixels"]
    ImageFile.LOAD_TRUNCATED_IMAGES = False
    PngImagePlugin.MAX_TEXT_CHUNK = limits["metadata_bytes"]
    PngImagePlugin.MAX_TEXT_MEMORY = limits["metadata_bytes"]
    warnings.simplefilter("error")
    path = Path(payload["input"])
    size, sha = 0, hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(65536):
            size += len(chunk)
            if size > expected["byte_length"]:
                reject("UPLOAD_SIZE_MISMATCH")
            sha.update(chunk)
    if size != expected["byte_length"]:
        reject("UPLOAD_SIZE_MISMATCH")
    if sha.hexdigest() != expected["sha256"]:
        reject("UPLOAD_HASH_MISMATCH")
    check_envelope(path, expected["media_type"], size, limits["metadata_bytes"])
    types = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}

    def check_header(image):
        if types.get(image.format) != expected["media_type"]:
            reject("IMAGE_MEDIA_TYPE_MISMATCH")
        width, height = image.size
        if max(width, height) > limits["max_dimension"] or width * height > limits["max_pixels"]:
            reject("IMAGE_PIXEL_BUDGET_EXCEEDED")
        if width * height * 32 + size * 2 > limits["estimated_working_bytes"]:
            reject("IMAGE_WORKING_BUDGET_EXCEEDED")
        if getattr(image, "n_frames", 1) != 1 or getattr(image, "is_animated", False):
            reject("IMAGE_MULTIFRAME_REJECTED")
        metadata = metadata_size(image.info)
        if metadata > limits["metadata_bytes"]:
            reject("IMAGE_METADATA_BUDGET_EXCEEDED")
        return metadata

    # verify alone does not decode JPEG pixel data; reopen and fully load below.
    with Image.open(path, formats=list(types)) as checking:
        check_header(checking)
        checking.verify()
    with Image.open(path, formats=list(types)) as image:
        metadata = check_header(image)
        orientation = image.getexif().get(274, 1)
        if type(orientation) is not int or orientation not in range(1, 9):
            reject("IMAGE_ORIENTATION_INVALID")
        image.load()
        if metadata_size(image.info) > limits["metadata_bytes"]:
            reject("IMAGE_METADATA_BUDGET_EXCEEDED")
        result = {
            "status": "ok",
            "sha256": sha.hexdigest(),
            "byte_length": size,
            "width": image.width,
            "height": image.height,
            "exif_orientation": orientation,
            "media_type": types[image.format],
            "metadata_bytes": metadata,
            "decoder": "Pillow",
            "decoder_version": __version__,
            "hard_memory_limit": applied,
            "hard_memory_bytes": limits["process_memory_bytes"],
            "decoded_pixel_budget": limits["max_pixels"],
        }
        if payload["output"]:
            with ImageOps.exif_transpose(image) as upright:
                if payload["thumbnail_edge"]:
                    edge = payload["thumbnail_edge"]
                    upright.thumbnail((edge, edge), resample=Image.Resampling.LANCZOS)
                mode = "RGBA" if "A" in upright.getbands() else "RGB"
                with upright.convert(mode) as converted, Image.new(mode, upright.size) as clean:
                    clean.paste(converted)
                    with Path(payload["output"]).open("wb") as output:
                        clean.save(BoundedOutput(output, limits["output_bytes"]), format="PNG")
                    result["derived"] = {
                        "width": clean.width,
                        "height": clean.height,
                        "exif_orientation": 1,
                        "media_type": "image/png",
                        "metadata_stripped": True,
                    }
    result["memory"] = memory_metrics()
    return result


def main():
    try:
        payload = json.loads(sys.stdin.read(8192))
        result = decode(payload)
    except ImageRejection as exc:
        result = {"status": "rejected", "code": str(exc)}
    except MemoryError:
        result = {"status": "rejected", "code": "IMAGE_DECODER_RESOURCE_FAILURE"}
    except RuntimeError as exc:
        code = str(exc)
        result = {
            "status": "rejected",
            "code": code if code.startswith("IMAGE_MEMORY_") else "IMAGE_DECODE_INVALID",
        }
    except Exception as exc:  # noqa: BLE001 - isolated decoder boundary returns fixed codes only.
        code = (
            "IMAGE_PIXEL_BUDGET_EXCEEDED"
            if type(exc).__name__ in {"DecompressionBombError", "DecompressionBombWarning"}
            else "IMAGE_DECODE_INVALID"
        )
        result = {"status": "rejected", "code": code}
    print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    main()
