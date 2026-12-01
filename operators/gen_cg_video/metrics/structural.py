"""Read-only asset probing; unavailable tools are reported explicitly."""
from __future__ import annotations

import json
import math
import struct
import subprocess
from pathlib import Path
from typing import Any

def _which(name: str) -> str | None:
    import shutil as _shutil
    return _shutil.which(name)


def _ffprobe(path) -> dict | None:
    exe = _which('ffprobe')
    if not exe:
        return None
    import json as _json, subprocess as _subprocess
    try:
        result = _subprocess.run(
            [exe, '-v', 'quiet', '-print_format', 'json', '-show_format', '-show_streams', str(path)],
            capture_output=True, timeout=60)
        if result.returncode != 0:
            return None
        data = _json.loads(result.stdout.decode('utf-8'))
    except (OSError, ValueError, _subprocess.TimeoutExpired):
        return None
    fmt = data.get('format') or {}
    audio = video = None
    for stream in data.get('streams') or []:
        if stream.get('codec_type') == 'audio' and audio is None:
            audio = stream
        if stream.get('codec_type') == 'video' and video is None:
            video = stream
    target = video or audio or {}
    try:
        duration_s = float(fmt.get('duration') or target.get('duration') or 0.0) or None
    except (TypeError, ValueError):
        duration_s = None
    fps = None
    if video and video.get('r_frame_rate'):
        try:
            num, den = video['r_frame_rate'].split('/')
            fps = float(num) / float(den) if float(den) else None
        except (ValueError, ZeroDivisionError):
            fps = None
    return {
        'duration_s': duration_s, 'fps': fps,
        'frame_count': (video or {}).get('nb_frames'),
        'width': (video or {}).get('width'), 'height': (video or {}).get('height'),
        'sample_rate': (audio or {}).get('sample_rate'),
        'channels': (audio or {}).get('channels'),
        'codec': target.get('codec_name'),
    }

# _ffprobe and _which inlined from media_probe

def probe_video(path: str | Path, *, extract_dir: str | Path | None = None,
                extract_frames: int = 8) -> dict[str, Any]:
    """Decode probe via ffprobe + timestamped frame extraction.

    Frames are sampled evenly across the *whole* duration (never
    first-frame-only); every extracted frame records its source timestamp
    (``frame_timestamps_ms``, aligned with ``extracted_frames`` by index) so
    event-window assertions can select the frames that actually cover their
    window instead of four arbitrary stills.
    """
    path = Path(path)
    if not path.is_file():
        return {"delivered": False, "decode_error": "file not found"}
    probe = _ffprobe(path)
    if probe is None:
        return {"delivered": False,
                "decode_error": "ffprobe unavailable or failed — video not decodable here"}
    frames: list[str] = []
    frame_timestamps_ms: list[int] = []
    if extract_dir and probe.get("duration_s"):
        out = Path(extract_dir)
        out.mkdir(parents=True, exist_ok=True)
        duration = float(probe["duration_s"])
        count = max(1, int(extract_frames))
        stamps = [duration * (i + 0.5) / count for i in range(count)]
        ffmpeg = _which("ffmpeg")
        if ffmpeg:
            for i, stamp in enumerate(stamps):
                target = out / f"frame_{i:02d}.png"
                result = subprocess.run(
                    [ffmpeg, "-y", "-ss", f"{stamp:.3f}", "-i", str(path),
                     "-frames:v", "1", str(target)],
                    capture_output=True, timeout=120)
                if result.returncode == 0 and target.is_file():
                    frames.append(str(target))
                    frame_timestamps_ms.append(int(round(stamp * 1000)))
        else:
            probe["frame_extraction"] = "ffmpeg not found — frames not extracted"
    probe["delivered"] = True
    probe["kind_specific"] = "cg_video"
    probe["extracted_frames"] = frames
    probe["frame_timestamps_ms"] = frame_timestamps_ms
    return probe