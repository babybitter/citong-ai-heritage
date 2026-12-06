import hashlib
import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from citong.modules.video.models import ExtractedFrameArtifact, VideoFault, VideoLimits

_PTS_TIME_RE = re.compile(r"pts_time:([0-9]+(?:\.[0-9]+)?)")
_WINDOWS_FFMPEG_DIR = Path("D:/ffmpeg-8.0.1-essentials_build/bin")


@dataclass(frozen=True)
class VideoProbeInfo:
    format_name: str
    codec_name: str
    width: int
    height: int
    duration_seconds: float
    r_frame_rate: str
    avg_frame_rate: str
    is_vfr: bool


def resolve_tool_binary(explicit: str | None, tool_name: str) -> str:
    if explicit:
        p = Path(explicit)
        if p.is_file():
            return str(p)
    found = shutil.which(tool_name)
    if found:
        return found
    win_candidate = _WINDOWS_FFMPEG_DIR / f"{tool_name}.exe"
    if win_candidate.is_file():
        return str(win_candidate)
    raise VideoFault("VIDEO_TOOLCHAIN_UNAVAILABLE", 503)


def _parse_rate(value: str) -> float | None:
    if not value or "/" not in value:
        return None
    num, den = value.split("/", 1)
    try:
        n, d = float(num), float(den)
    except ValueError:
        return None
    if d <= 0:
        return None
    return n / d


def probe_video(ffprobe_bin: str, video_path: Path, limits: VideoLimits) -> VideoProbeInfo:
    if not video_path.is_file():
        raise VideoFault("VIDEO_SOURCE_MISSING", 404)
    size = video_path.stat().st_size
    if size <= 0 or size > limits.max_bytes:
        raise VideoFault(
            "VIDEO_SIZE_EXCEEDED" if size > limits.max_bytes else "VIDEO_CORRUPT_OR_UNSUPPORTED",
            413 if size > limits.max_bytes else 422,
        )
    proc = subprocess.run(
        [
            ffprobe_bin,
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=limits.ffmpeg_timeout_seconds,
        check=False,
    )
    if proc.returncode != 0:
        raise VideoFault("VIDEO_CORRUPT_OR_UNSUPPORTED", 422)
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise VideoFault("VIDEO_CORRUPT_OR_UNSUPPORTED", 422) from None
    streams = [s for s in data.get("streams", []) if s.get("codec_type") == "video"]
    if not streams:
        raise VideoFault("VIDEO_CORRUPT_OR_UNSUPPORTED", 422)
    v = streams[0]
    width = int(v.get("width") or 0)
    height = int(v.get("height") or 0)
    if width <= 0 or height <= 0:
        raise VideoFault("VIDEO_CORRUPT_OR_UNSUPPORTED", 422)
    fmt = data.get("format", {}) or {}
    try:
        duration = float(v.get("duration") or fmt.get("duration") or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0.0:
        raise VideoFault("VIDEO_CORRUPT_OR_UNSUPPORTED", 422)
    if duration > limits.max_duration_seconds:
        raise VideoFault("VIDEO_DURATION_EXCEEDED", 422)
    r_fps_raw = str(v.get("r_frame_rate") or "0/1")
    avg_fps_raw = str(v.get("avg_frame_rate") or "0/1")
    r_fps = _parse_rate(r_fps_raw)
    avg_fps = _parse_rate(avg_fps_raw)
    is_vfr = (
        r_fps is not None and avg_fps is not None and abs(r_fps - avg_fps) > max(0.05, r_fps * 0.05)
    )
    return VideoProbeInfo(
        format_name=str(fmt.get("format_name") or "unknown"),
        codec_name=str(v.get("codec_name") or "unknown"),
        width=width,
        height=height,
        duration_seconds=duration,
        r_frame_rate=r_fps_raw,
        avg_frame_rate=avg_fps_raw,
        is_vfr=is_vfr,
    )


def extract_frames_at_interval(
    ffmpeg_bin: str,
    ffprobe_bin: str,
    video_path: Path,
    *,
    work_dir: Path,
    interval_seconds: float,
    max_frames: int,
    limits: VideoLimits,
) -> tuple[VideoProbeInfo, list[ExtractedFrameArtifact]]:
    if interval_seconds < limits.min_interval_seconds:
        raise VideoFault("VIDEO_INTERVAL_INVALID", 422)
    bounded_frames = min(int(max_frames), limits.max_frames)
    if bounded_frames < 1:
        raise VideoFault("VIDEO_FRAME_BUDGET_EXCEEDED", 422)
    probe = probe_video(ffprobe_bin, video_path, limits)
    work_dir.mkdir(parents=True, exist_ok=True)
    out_pattern = work_dir / "frame-%05d.png"
    vf = f"select='isnan(prev_selected_t)+gte(t-prev_selected_t,{interval_seconds:.6f})',showinfo"
    proc = subprocess.run(
        [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "info",
            "-y",
            "-i",
            str(video_path),
            "-vf",
            vf,
            "-fps_mode",
            "vfr",
            "-frames:v",
            str(bounded_frames),
            str(out_pattern),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=limits.ffmpeg_timeout_seconds,
        check=False,
    )
    if proc.returncode != 0:
        raise VideoFault("VIDEO_CORRUPT_OR_UNSUPPORTED", 422)

    pts_list = [float(match.group(1)) for match in _PTS_TIME_RE.finditer(proc.stderr or "")]
    files = sorted(work_dir.glob("frame-*.png"))
    if not files:
        raise VideoFault("VIDEO_CORRUPT_OR_UNSUPPORTED", 422)
    if len(files) > limits.max_frames:
        raise VideoFault("VIDEO_FRAME_BUDGET_EXCEEDED", 422)

    artifacts: list[ExtractedFrameArtifact] = []
    for idx, frame_file in enumerate(files):
        raw = frame_file.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        with Image.open(frame_file) as img:
            width, height = img.size
        pts_sec = pts_list[idx] if idx < len(pts_list) else float(idx) * interval_seconds
        artifacts.append(
            ExtractedFrameArtifact(
                frame_index=idx + 1,
                timestamp_ms=round(pts_sec * 1000.0),
                pts_seconds=round(pts_sec, 6),
                media_type="image/png",
                width=width,
                height=height,
                byte_length=len(raw),
                sha256=sha,
                temp_path=frame_file,
                source_is_vfr=probe.is_vfr,
            )
        )
    return probe, artifacts
