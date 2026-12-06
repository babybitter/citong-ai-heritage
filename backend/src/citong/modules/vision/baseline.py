import hashlib
import io
import itertools
import json
import math
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter, ImageOps

FEATURE_VERSION = "masonry-gray-darkline-96-v1"
MODEL_FILE = Path(__file__).with_name("crack-ch-v1.json")
WEIGHTS = {
    "crack-ch-linear-v1": MODEL_FILE,
    "crack-ch-linear-wide-gray-v1": Path(__file__).with_name("crack-ch-wide-gray-v1.json"),
}
MAX_PIXELS = 24_000_000
MAX_BYTES = 20 * 1024 * 1024


def _bins(image, boundaries):
    counts = image.histogram()
    total = image.width * image.height
    return [sum(counts[a:b]) / total for a, b in itertools.pairwise(boundaries)]


def features(raw):
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError("vision_image_size")
    with Image.open(io.BytesIO(raw)) as src:
        if src.format not in {"JPEG", "PNG", "WEBP"} or src.width * src.height > MAX_PIXELS:
            raise ValueError("vision_image_format_or_dimensions")
        if min(src.size) < 8 or getattr(src, "n_frames", 1) != 1:
            raise ValueError("vision_static_image_required")
        gray = ImageOps.contain(ImageOps.exif_transpose(src).convert("L"), (96, 96))
    if min(gray.size) < 2:
        raise ValueError("vision_aspect_ratio")
    values = _bins(gray, range(0, 257, 32))
    edges = (0, 4, 12, 24, 48, 80, 128, 256)
    for size in (5, 9):
        background = gray.filter(ImageFilter.MaxFilter(size)).filter(ImageFilter.MinFilter(size))
        values.extend(_bins(ImageChops.subtract(background, gray), edges))
    for dx, dy in ((1, 0), (0, 1)):
        a = gray.crop((0, 0, gray.width - dx, gray.height - dy))
        b = gray.crop((dx, dy, gray.width, gray.height))
        values.extend(_bins(ImageChops.difference(a, b), edges))
    return values


def band_for_score(score, thresholds):
    lower, upper = thresholds
    return "candidate" if score >= upper else "not_detected" if score < lower else "recheck"


def infer(raw, *, expected_model_sha256, version="crack-ch-linear-v1"):
    encoded = WEIGHTS[version].read_bytes()
    if hashlib.sha256(encoded).hexdigest() != expected_model_sha256:
        raise ValueError("vision_weight_digest_changed")
    model = json.loads(encoded)
    if model["feature_version"] != FEATURE_VERSION or model["version"] != version:
        raise ValueError("vision_feature_version_changed")
    items = zip(features(raw), model["means"], model["scales"], model["coefficients"], strict=True)
    logit = model["intercept"] + sum((x - m) / s * w for x, m, s, w in items)
    score = 1 / (1 + math.exp(-max(-60, min(60, logit))))
    lower, upper = model["thresholds"]
    band = band_for_score(score, (lower, upper))
    return {
        "model_version": model["version"],
        "model_sha256": expected_model_sha256,
        "image_sha256": hashlib.sha256(raw).hexdigest(),
        "feature_version": FEATURE_VERSION,
        "threshold_version": model["threshold_version"],
        "thresholds": [lower, upper],
        "score": score,
        "band": band,
        "scope": "external_stone_image",
        "region": None,
        "image_region": "full_original_after_exif_orientation",
        "coordinates": None,
        "physical_measurement": None,
    }
