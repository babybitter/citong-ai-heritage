import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

UNKNOWN_TIME = {"captured_at": None, "capture_time_source": "unknown", "time_certainty": "unknown"}
UNKNOWN_QUALITY = {"sharpness": "unknown", "exposure": "unknown", "scale": "unknown", "note": None}


def empty_exif_time(status="not_inspected"):
    return {"status": status, "local_time": None, "captured_at": None}


def extract_exif_time(exif):
    try:
        directory = exif.get_ifd(34665) if 34665 in exif else {}
        value = directory.get(36867, exif.get(36867))
        offset = directory.get(36881, exif.get(36881))
    except (KeyError, TypeError, ValueError, OSError, SyntaxError):
        return empty_exif_time("unreadable")
    if value is None:
        return empty_exif_time("missing")
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}:\d{2}:\d{2} \d{2}:\d{2}:\d{2}", value
    ):
        return empty_exif_time("invalid")
    try:
        local = datetime.strptime(value, "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return empty_exif_time("invalid")
    result = {"status": "offset_missing", "local_time": local.isoformat(), "captured_at": None}
    if offset is None or offset == "":
        return result
    if not isinstance(offset, str) or not re.fullmatch(r"[+-]\d{2}:\d{2}", offset):
        return empty_exif_time("invalid")
    hours, minutes = int(offset[1:3]), int(offset[4:6])
    if hours > 23 or minutes > 59:
        return empty_exif_time("invalid")
    delta = timedelta(hours=hours, minutes=minutes) * (1 if offset[0] == "+" else -1)
    try:
        captured = local.replace(tzinfo=timezone(delta)).astimezone(UTC)
    except (ValueError, OverflowError):
        return empty_exif_time("invalid")
    return {**result, "status": "available", "captured_at": captured.isoformat()}


def capture_context_with_time(context, claim, info):
    if context.source_kind == "generated_fixture":
        return replace(context, **UNKNOWN_TIME)
    if context.captured_at is not None or context.source_kind != "user_provided":
        return context
    if claim.get("capture_time_source") == "manual" and claim.get("captured_at"):
        captured = datetime.fromisoformat(claim["captured_at"])
        return replace(
            context,
            captured_at=captured.astimezone(UTC),
            capture_time_source="manual",
            time_certainty=claim["time_certainty"],
        )
    extracted = info.get("exif_time", empty_exif_time())
    if extracted["status"] == "available":
        return replace(
            context,
            captured_at=datetime.fromisoformat(extracted["captured_at"]),
            capture_time_source="exif",
            time_certainty="estimated",
        )
    return context


def time_metadata(context):
    return {
        "captured_at": context.captured_at.isoformat() if context.captured_at else None,
        "capture_time_source": context.capture_time_source,
        "time_certainty": context.time_certainty,
    }


def quality_hints(quality, capture_time, exif_time, source_kind):
    hints = []
    sharpness = {"unknown": "SHARPNESS_NOT_REVIEWED", "blurred": "BLUR_REPORTED"}
    exposure = {
        "unknown": "EXPOSURE_NOT_REVIEWED",
        "overexposed": "OVEREXPOSURE_REPORTED",
        "underexposed": "UNDEREXPOSURE_REPORTED",
    }
    scale = {
        "unknown": "SCALE_NOT_REVIEWED",
        "absent": "SCALE_ABSENT",
        "present": "SCALE_UNCALIBRATED",
    }
    for value, catalog in (
        (quality["sharpness"], sharpness),
        (quality["exposure"], exposure),
        (quality["scale"], scale),
    ):
        if value in catalog:
            hints.append(catalog[value])
    if capture_time["captured_at"] is None:
        hints.append("CAPTURE_TIME_UNKNOWN")
    if exif_time["status"] == "offset_missing":
        hints.append("EXIF_TIMEZONE_MISSING")
    elif exif_time["status"] in {"unreadable", "invalid"}:
        hints.append("EXIF_TIME_UNREADABLE")
    if source_kind == "generated_fixture":
        hints.append("GENERATED_FIXTURE_NOT_FIELD_CAPTURE")
    return hints


def image_metadata(obj):
    info = obj["receipt"]["info"]
    dimensions = info if obj["representation"] == "original" else info["derived"]
    return {
        "file_id": str(obj["file_id"]) if obj["file_id"] else None,
        "sha256": obj["sha256"],
        "byte_length": obj["byte_length"],
        "media_type": obj["media_type"],
        "width": dimensions["width"],
        "height": dimensions["height"],
        "exif_orientation": dimensions["exif_orientation"],
    }
