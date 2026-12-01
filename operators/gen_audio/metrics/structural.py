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

# _ffprobe inlined from media_probe

def probe_audio(path: str | Path, *, silence_threshold: float = 0.001) -> dict[str, Any]:
    """Waveform probe: stdlib ``wave`` for PCM wav, ffmpeg for the rest."""
    import wave as wave_module
    path = Path(path)
    if not path.is_file():
        return {"delivered": False, "decode_error": "file not found"}
    if path.suffix.lower() == ".wav":
        try:
            with wave_module.open(str(path), "rb") as handle:
                channels = handle.getnchannels()
                width = handle.getsampwidth()
                rate = handle.getframerate()
                frames = handle.getnframes()
                raw = handle.readframes(frames)
        except (wave_module.Error, OSError) as exc:
            return {"delivered": False, "decode_error": f"wav decode failed: {exc}"}
        if width == 2:
            samples = struct.unpack(f"<{len(raw) // 2}h", raw)
            limit = 0x7FFF * 0.999
        elif width == 4:
            samples = struct.unpack(f"<{len(raw) // 4}i", raw)
            limit = 0x7FFFFFFF * 0.999
        else:
            return {"delivered": True, "kind_specific": "audio",
                    "duration_s": frames / rate if rate else None,
                    "sample_rate": rate, "channels": channels,
                    "clipping_ratio": None,
                    "note": f"unhandled sample width {width}"}
        peak = max((abs(s) for s in samples), default=0)
        clipped = sum(1 for s in samples if abs(s) >= limit)
        # silence windows on a coarse 50ms grid
        window = max(1, int(rate * 0.05))
        silent_windows = 0
        total_windows = 0
        for start in range(0, len(samples), window * channels):
            chunk = samples[start:start + window * channels]
            total_windows += 1
            if chunk and max((abs(s) for s in chunk), default=0) / (
                    float(1 << (8 * width - 1))) < silence_threshold:
                silent_windows += 1
        return {
            "delivered": True, "kind_specific": "audio",
            "duration_s": frames / rate if rate else None,
            "sample_rate": rate, "channels": channels,
            "clipping_ratio": clipped / len(samples) if samples else None,
            "silent_window_ratio": silent_windows / total_windows if total_windows else None,
            "peak_amplitude_normalized": (peak / float(1 << (8 * width - 1))) if peak else 0.0,
        }
    probe = _ffprobe(path)
    if probe is None:
        return {"delivered": False, "decode_error":
                "non-wav audio needs ffprobe (not found or failed)"}
    return {"delivered": True, "kind_specific": "audio",
            "duration_s": probe.get("duration_s"),
            "sample_rate": probe.get("sample_rate"),
            "channels": probe.get("channels"),
            "clipping_ratio": None,
            "note": "decoded via ffmpeg container probe; PCM-level clipping "
                    "analysis requires wav (report honesty)"}