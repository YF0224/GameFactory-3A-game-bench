"""
operators/gen_cg_video/metrics/probe.py

Machine-side video probes (A5 layer): container/decode facts via ffprobe,
evenly-sampled frame extraction via ffmpeg (with per-frame decode failure
detection), an adjacent-frame difference flicker *proxy* (raw only — never the
temporal-consistency judge) and a palette histogram distance *proxy* (raw only
— never the style-match judge).

Human judges own the real verdicts per the frozen clip protocol; the proxies
are diagnostic quantities stored raw next to them.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: Calibration defaults (recorded in evidence; NOT frozen benchmark thresholds).
SAMPLED_FRAME_COUNT = 8
PROBE_TIMEOUT_SECONDS = 30
FLICKER_PROXY_FRAME_SIZE = (128, 128)
HISTOGRAM_BINS = 16


class ProbeUnavailable(RuntimeError):
    """ffmpeg/ffprobe missing — decode facts cannot be produced."""


@dataclass
class VideoProbe:
    """Container/decode facts for one clip."""

    path: Path
    probe_ok: bool
    format_name: str | None = None
    codec: str | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    duration_sec: float | None = None
    frame_count: int | None = None
    error: str = ""


def ffprobe_video(path: str | Path) -> VideoProbe:
    """Probe a clip with ffprobe; missing/unreadable files stay factual."""
    path = Path(path)
    if not path.is_file():
        return VideoProbe(path=path, probe_ok=False, error=f"file not found: {path}")
    if shutil.which("ffprobe") is None:
        raise ProbeUnavailable("ffprobe is not on PATH")
    try:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error", "-print_format", "json",
                "-show_format", "-show_streams", str(path),
            ],
            capture_output=True, text=True, timeout=PROBE_TIMEOUT_SECONDS,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return VideoProbe(path=path, probe_ok=False, error=f"{type(exc).__name__}: {exc}")
    if result.returncode != 0:
        return VideoProbe(
            path=path, probe_ok=False,
            error=f"ffprobe failed: {(result.stderr or 'unknown').strip()[:300]}",
        )
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return VideoProbe(path=path, probe_ok=False, error=f"ffprobe json invalid: {exc}")

    video_streams = [
        stream for stream in payload.get("streams", [])
        if stream.get("codec_type") == "video"
    ]
    if not video_streams:
        return VideoProbe(path=path, probe_ok=False, error="no video stream found")
    stream = video_streams[0]
    fps = None
    rate = stream.get("avg_frame_rate") or stream.get("r_frame_rate")
    if rate and "/" in str(rate):
        numerator, _, denominator = str(rate).partition("/")
        try:
            if float(denominator):
                fps = round(float(numerator) / float(denominator), 4)
        except ValueError:
            fps = None
    duration = None
    for source in (stream.get("duration"), (payload.get("format") or {}).get("duration")):
        try:
            if source is not None:
                duration = round(float(source), 6)
                break
        except ValueError:
            continue
    frame_count = None
    if stream.get("nb_frames"):
        try:
            frame_count = int(stream["nb_frames"])
        except ValueError:
            frame_count = None
    if frame_count is None and duration and fps:
        frame_count = int(duration * fps)
    return VideoProbe(
        path=path,
        probe_ok=True,
        format_name=(payload.get("format") or {}).get("format_name"),
        codec=stream.get("codec_name"),
        width=stream.get("width"),
        height=stream.get("height"),
        fps=fps,
        duration_sec=duration,
        frame_count=frame_count,
    )


def sample_frames(
    probe: VideoProbe,
    evidence_dir: Path,
    count: int = SAMPLED_FRAME_COUNT,
) -> dict[str, Any]:
    """
    Extract ``count`` evenly spaced frames into ``evidence_dir`` and detect
    per-frame decode failures. Returns the sampled-frame manifest entry
    (paths + indices + decode statuses) for the evidence record.
    """
    evidence_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {
        "requested_frame_count": count,
        "sampled_frames": [],
        "decode_failures": [],
        "decoder": "ffmpeg",
    }
    if not probe.probe_ok or not probe.duration_sec:
        manifest["error"] = probe.error or "no duration to sample over"
        return manifest
    if shutil.which("ffmpeg") is None:
        raise ProbeUnavailable("ffmpeg is not on PATH")
    duration = probe.duration_sec
    timestamps = sorted(
        {round(min(duration, max(0.0, duration * (i + 0.5) / count)), 3) for i in range(count)}
    )
    for index, timestamp in enumerate(timestamps):
        target = evidence_dir / f"frame_{index:03d}_{timestamp:.3f}s.png"
        try:
            result = subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-ss", str(timestamp), "-i", str(probe.path),
                    "-frames:v", "1", "-y", str(target),
                ],
                capture_output=True, text=True, timeout=PROBE_TIMEOUT_SECONDS,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            manifest["decode_failures"].append(
                {"frame_index": index, "timestamp_sec": timestamp,
                 "error": f"{type(exc).__name__}: {exc}"}
            )
            continue
        ok = result.returncode == 0 and target.is_file() and target.stat().st_size > 0
        if ok:
            manifest["sampled_frames"].append(
                {"frame_index": index, "timestamp_sec": timestamp, "path": str(target)}
            )
        else:
            target.unlink(missing_ok=True)
            manifest["decode_failures"].append(
                {"frame_index": index, "timestamp_sec": timestamp,
                 "error": (result.stderr or "no frame produced").strip()[:200]}
            )
    return manifest


def flicker_proxy(sampled_frames: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Adjacent-sample-frame mean absolute difference (raw proxy). Consecutive
    sampled frames are seconds apart, so this only flags gross instability —
    it is explicitly NOT the temporal-consistency judge.
    """
    import numpy as np

    if len(sampled_frames) < 2:
        return {"mean_abs_diff": None, "max_abs_diff": None, "value": None,
                "note": "needs ≥2 sampled frames"}
    arrays = []
    for entry in sampled_frames:
        rgb = _load_frame_rgb(entry["path"], FLICKER_PROXY_FRAME_SIZE)
        if rgb is not None:
            arrays.append(rgb)
    if len(arrays) < 2:
        return {"mean_abs_diff": None, "max_abs_diff": None, "value": None,
                "note": "not enough decodable frames for the proxy"}
    diffs = [float(np.abs(a - b).mean()) for a, b in zip(arrays, arrays[1:])]
    return {
        "mean_abs_diff": round(sum(diffs) / len(diffs), 6),
        "max_abs_diff": round(max(diffs), 6),
        "per_pair_diffs": [round(d, 6) for d in diffs],
        "frame_size": list(FLICKER_PROXY_FRAME_SIZE),
        "value": round(sum(diffs) / len(diffs), 6),
        "note": "diagnostic proxy only; temporal consistency is judged by the frozen manual protocol",
    }


def palette_histogram_distance(
    frames_a: list[dict[str, Any]], frames_b: list[dict[str, Any]]
) -> dict[str, Any]:
    """
    Histogram distance between two frame sets (raw proxy for style-match
    diagnostics). Never judges FAIL — the frozen rubric does.
    """
    import numpy as np

    hist_a = _mean_histogram(frames_a)
    hist_b = _mean_histogram(frames_b)
    if hist_a is None or hist_b is None:
        return {"distance": None, "value": None,
                "note": "needs decodable frames on both sides"}
    distance = float(0.5 * np.abs(hist_a - hist_b).sum())
    return {
        "distance": round(distance, 6),
        "bins": HISTOGRAM_BINS,
        "value": round(distance, 6),
        "note": "diagnostic proxy; style/consistency verdicts come from the frozen rubric",
    }


def _load_frame_rgb(path: str | Path, size: tuple[int, int]):
    try:
        from PIL import Image

        import numpy as np

        with Image.open(path) as image:
            rgb = image.convert("RGB").resize(size)
            return np.asarray(rgb, dtype=np.float64)
    except Exception:  # noqa: BLE001 — decode failures are recorded, not raised
        return None


def _mean_histogram(frames: list[dict[str, Any]]):
    import numpy as np

    histograms = []
    for entry in frames:
        rgb = _load_frame_rgb(entry["path"], FLICKER_PROXY_FRAME_SIZE)
        if rgb is None:
            continue
        frame_hist = None
        for channel in range(3):
            counts, _ = np.histogram(
                rgb[..., channel], bins=HISTOGRAM_BINS, range=(0, 255)
            )
            counts = counts.astype(np.float64) / max(1.0, counts.sum())
            frame_hist = counts if frame_hist is None else frame_hist + counts
        if frame_hist is not None:
            histograms.append(frame_hist / 3.0)
    if not histograms:
        return None
    return np.mean(histograms, axis=0)


__all__ = [
    "ProbeUnavailable",
    "VideoProbe",
    "ffprobe_video",
    "sample_frames",
    "flicker_proxy",
    "palette_histogram_distance",
    "SAMPLED_FRAME_COUNT",
]
