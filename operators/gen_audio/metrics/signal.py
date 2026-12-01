"""
operators/gen_audio/metrics/signal.py

Offline audio signal measurements (A6-AU04, A6-AU05's machine parts).

Everything is computable from the delivered waveform alone: format validity,
clipping, peak, silence, DC offset, LUFS (ITU-R BS.1770-4 integrated), loop
seam continuity and requested-vs-actual duration/sample-rate. Values are raw
quantities with units — LUFS and dBFS are *not* normalized to scores, and no
frozen threshold means the verdict stays UNKNOWN.
"""
from __future__ import annotations

import math
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

#: Calibration defaults (recorded in evidence; NOT frozen benchmark thresholds).
CLIP_THRESHOLD = 0.999
SILENCE_THRESHOLD = 10 ** (-60 / 20)  # −60 dBFS
LUFS_BLOCK_SECONDS = 0.400
LUFS_ABSOLUTE_GATE_LUFS = -70.0
LUFS_RELATIVE_GATE_DROP_LU = 10.0  # blocks 10 LU below the ungated mean stay
SEAM_WINDOW_SECONDS = 0.05


@dataclass
class AudioData:
    """A decoded WAV plus its parse status."""

    path: Path
    sample_rate: int
    channels: int
    sample_width: int
    duration_sec: float
    samples: np.ndarray            # (channels, n) float32 in [-1, 1]
    format_valid: bool
    error: str = ""

    @property
    def mono(self) -> np.ndarray:
        if self.channels == 1:
            return self.samples[0]
        return self.samples.mean(axis=0)


def load_wave(path: str | Path) -> AudioData:
    """
    Decode a WAV with the stdlib reader.

    An unreadable file produces ``format_valid=False`` plus the reason — the
    caller reports a FAIL/UNKNOWN, never zeros.
    """
    path = Path(path)
    if not path.is_file():
        return AudioData(
            path=path, sample_rate=0, channels=0, sample_width=0, duration_sec=0.0,
            samples=np.zeros((0, 0), dtype=np.float32), format_valid=False,
            error=f"file not found: {path}",
        )
    try:
        with wave.open(str(path), "rb") as wav:
            channels = wav.getnchannels()
            width = wav.getsampwidth()
            rate = wav.getframerate()
            frames = wav.getnframes()
            raw = wav.readframes(frames)
    except (wave.Error, EOFError, OSError) as exc:
        return AudioData(
            path=path, sample_rate=0, channels=0, sample_width=0, duration_sec=0.0,
            samples=np.zeros((0, 0), dtype=np.float32), format_valid=False,
            error=f"{type(exc).__name__}: {exc}",
        )
    if width == 2:
        pcm = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 1:
        pcm = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif width == 4:
        pcm = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        return AudioData(
            path=path, sample_rate=rate, channels=channels, sample_width=width,
            duration_sec=0.0, samples=np.zeros((0, 0), dtype=np.float32),
            format_valid=False, error=f"unsupported sample width {width}",
        )
    if channels <= 0 or pcm.size % channels:
        return AudioData(
            path=path, sample_rate=rate, channels=channels, sample_width=width,
            duration_sec=0.0, samples=np.zeros((0, 0), dtype=np.float32),
            format_valid=False, error="frame count not a multiple of channels",
        )
    samples = pcm.reshape(-1, channels).T
    duration = frames / rate if rate else 0.0
    return AudioData(
        path=path, sample_rate=rate, channels=channels, sample_width=width,
        duration_sec=duration, samples=samples, format_valid=True,
    )


# ── A6-AU04 signal quality ───────────────────────────────────────────────────


def signal_quality(audio: AudioData) -> dict[str, Any]:
    """
    Raw signal facts: clipping, peak, DC, silence, LUFS, dynamic range.
    All thresholds here are calibration defaults, not benchmark verdicts.
    """
    if not audio.format_valid or not audio.samples.size:
        return {
            "raw": {"format_valid": False, "value": None},
            "errors": [audio.error or "audio not decodable"],
        }
    mono = audio.mono
    peak = float(np.abs(audio.samples).max()) if mono.size else 0.0
    clipped = np.abs(audio.samples) >= CLIP_THRESHOLD
    silence = np.all(np.abs(audio.samples) < SILENCE_THRESHOLD,axis=0)
    lufs = integrated_lufs(audio)
    return {
        "raw": {
            "format_valid": True,
            "sample_rate": audio.sample_rate,
            "channels": audio.channels,
            "sample_width_bytes": audio.sample_width,
            "sample_count": int(mono.size),
            "duration_sec": round(audio.duration_sec, 6),
            "peak_linear": peak,
            "peak_dbfs": (round(20 * math.log10(peak), 4) if peak > 0 else None),
            "clipping_sample_count": int(clipped.sum()),
            "clipping_sample_ratio": float(clipped.mean()),
            "clip_threshold_linear": CLIP_THRESHOLD,
            "clipping_denominator": "all channel samples; no stereo cancellation",
            "channel_clipping_sample_ratio": clipped.mean(axis=1).tolist(),
            "dc_offset": float(mono.mean()),
            "silent_sample_ratio": float(silence.mean()),
            "silence_threshold_dbfs": -60.0,
            "leading_silence_sec": _edge_silence(np.max(np.abs(audio.samples),axis=0), audio.sample_rate, leading=True),
            "trailing_silence_sec": _edge_silence(np.max(np.abs(audio.samples),axis=0), audio.sample_rate, leading=False),
            "integrated_lufs": lufs,
            "loudness_algorithm": "ITU-R BS.1770-4 (400ms blocks, −70/−10 LU gating)",
            "value": lufs,
            "note": "raw quantities with units; deliberate silence/high dynamics are not judged by one threshold",
        },
        "errors": [],
    }


def _edge_silence(mono: np.ndarray, rate: int, *, leading: bool) -> float:
    if not mono.size or not rate:
        return 0.0
    quiet = np.abs(mono) < SILENCE_THRESHOLD
    if leading:
        count = 0
        for flag in quiet:
            if not flag:
                break
            count += 1
    else:
        count = 0
        for flag in quiet[::-1]:
            if not flag:
                break
            count += 1
    return round(count / rate, 6)


def integrated_lufs(audio: AudioData) -> float | None:
    """
    ITU-R BS.1770-4 integrated loudness (LUFS) with the standard gates.

    K-weighting is the two-stage biquad from the spec; block powers use the
    channel weights (1.0 front, 1.41.. for surround not applicable to mono/
    stereo game audio here — front channels only).
    """
    mono = audio.mono
    if not mono.size or not audio.sample_rate:
        return None
    try:
        from scipy.signal import lfilter
    except ImportError:  # pragma: no cover — scipy is a repo dependency
        return None

    # Stage 1: high shelf (+4 dB @ ~1681 Hz), stage 2: high-pass (~38 Hz).
    f_s = audio.sample_rate
    # Coefficients per BS.1770-4 prefilter/high-pass (for any fs via bilinear
    # transform of the analog prototypes).
    db = 3.999843853973347
    f0 = 1681.974450955533
    q = 0.7071752369554196
    k = math.tan(math.pi * f0 / f_s)
    vh = 10 ** (db / 20)
    vb = vh ** 0.5
    a0_shelf = 1 + k / q + k * k
    b_shelf = np.array([
        (vh + vb * k / q + k * k) / a0_shelf,
        2 * (k * k - vh) / a0_shelf,
        (vh - vb * k / q + k * k) / a0_shelf,
    ])
    a_shelf = np.array([1.0, 2 * (k * k - 1) / a0_shelf, (1 - k / q + k * k) / a0_shelf])

    f0_hp = 38.13547087602444
    q_hp = 0.5003270373238773
    k_hp = math.tan(math.pi * f0_hp / f_s)
    a0_hp = 1 + k_hp / q_hp + k_hp * k_hp
    b_hp = np.array([1.0, -2.0, 1.0]) / a0_hp  # high-pass numerator (zeros at DC)
    a_hp = np.array([
        1.0,
        2 * (k_hp * k_hp - 1) / a0_hp,
        (1 - k_hp / q_hp + k_hp * k_hp) / a0_hp,
    ])

    weights = np.full(audio.channels, 1.0)  # front channels only in game audio
    weighted = np.zeros_like(audio.samples, dtype=np.float64)
    for channel in range(audio.channels):
        shelf = lfilter(b_shelf, a_shelf, audio.samples[channel])
        weighted[channel] = lfilter(b_hp, a_hp, shelf)
    block = max(1, int(LUFS_BLOCK_SECONDS * f_s))
    if weighted.shape[1] < block:
        # Shorter than one block: use the single window as one block.
        block = weighted.shape[1]
    hop = block // 4  # 75% overlap per spec
    powers = []
    index = 0
    while index + block <= weighted.shape[1]:
        window = weighted[:, index : index + block]
        power = float(
            sum(
                weights[c] * np.square(window[c]).mean() for c in range(audio.channels)
            )
        )
        powers.append(power)
        index += hop if hop else block
    if not powers:
        return None
    powers_np = np.asarray(powers)

    def block_loudness(power: np.ndarray) -> np.ndarray:
        with np.errstate(divide="ignore", invalid="ignore"):
            return -0.691 + 10.0 * np.log10(np.maximum(power, 1e-20))

    loudness = block_loudness(powers_np)
    absolute = loudness > LUFS_ABSOLUTE_GATE_LUFS
    if not absolute.any():
        return None
    relative_threshold = (
        block_loudness(np.asarray([powers_np[absolute].mean()]))[0]
        - LUFS_RELATIVE_GATE_DROP_LU
    )
    gated = absolute & (loudness > relative_threshold)
    if not gated.any():
        return None
    mean_power = float(powers_np[gated].mean())
    return round(-0.691 + 10.0 * math.log10(mean_power), 4)


# ── A6-AU05 machine parts: timing + loop seam ────────────────────────────────


def temporal_alignment(audio: AudioData, requested_duration: Any, requested_rate: Any) -> dict[str, Any]:
    """
    Requested-vs-actual duration and sample rate. The duration error is a raw
    quantity; without a frozen tolerance the verdict stays UNKNOWN.
    """
    if not audio.format_valid:
        return {"raw": {"value": None}, "errors": [audio.error or "audio not decodable"]}
    raw: dict[str, Any] = {
        "duration_sec": round(audio.duration_sec, 6),
        "sample_rate": audio.sample_rate,
        "requested_duration_sec": requested_duration,
        "requested_sample_rate": requested_rate,
    }
    checks: list[dict[str, Any]] = []
    if isinstance(requested_duration, (int, float)) and requested_duration > 0:
        rel_err = abs(audio.duration_sec - float(requested_duration)) / float(requested_duration)
        raw["duration_rel_err"] = round(rel_err, 6)
        checks.append(
            {
                "check": "duration_within_tolerance",
                "actual": round(audio.duration_sec, 6),
                "requested": float(requested_duration),
                "rel_err": round(rel_err, 6),
                "within": None,  # tolerance unfrozen (DRAFT_FOR_CALIBRATION)
            }
        )
    if isinstance(requested_rate, int) and requested_rate:
        checks.append(
            {
                "check": "sample_rate_matches_request",
                "actual": audio.sample_rate,
                "requested": int(requested_rate),
                "within": bool(audio.sample_rate == int(requested_rate)),
            }
        )
    raw["checks"] = checks
    factual = [c for c in checks if c["within"] is not None]
    raw["value"] = (
        sum(1 for c in factual if c["within"]) / len(factual) if factual else None
    )
    return {"raw": raw, "errors": []}


def loop_seam(audio: AudioData, loop_declared: bool) -> dict[str, Any]:
    """
    Loop-boundary continuity for clips the task declared loopable:
    boundary sample jump and edge-window L1 difference are reported raw.
    """
    if not loop_declared:
        return {
            "raw": {
                "loop_declared": False,
                "boundary_jump": None,
                "edge_window_l1": None,
                "value": None,
            },
            "errors": [
                "loop not declared by the frozen task spec; loopability not measured"
            ],
        }
    if not audio.format_valid or audio.mono.size < 4:
        return {
            "raw": {"loop_declared": True, "boundary_jump": None, "edge_window_l1": None, "value": None},
            "errors": [audio.error or "audio too short to measure a loop seam"],
        }
    mono = audio.mono
    boundary_jump = float(abs(mono[0] - mono[-1]))
    window = max(1, int(SEAM_WINDOW_SECONDS * audio.sample_rate))
    head = mono[:window]
    tail = mono[-window:]
    edge_l1 = float(np.abs(head - tail).mean()) if len(head) == len(tail) else None
    return {
        "raw": {
            "loop_declared": True,
            "seam_window_seconds": SEAM_WINDOW_SECONDS,
            "boundary_jump": boundary_jump,
            "edge_window_l1": edge_l1,
            "value": edge_l1,
            "note": "raw seam quantities; a frozen tolerance is required to judge looping",
        },
        "errors": [],
    }


# ── A6-AU03 WER/CER ──────────────────────────────────────────────────────────


def _normalize_text(text: str) -> str:
    import unicodedata
    value=unicodedata.normalize("NFKC",str(text)).casefold()
    value="".join(c for c in value if not unicodedata.category(c).startswith("P"))
    return " ".join(value.split())


def _levenshtein_align(reference: list[str], hypothesis: list[str]) -> dict[str, int]:
    """Levenshtein counts of substitutions/deletions/insertions (with backtracking)."""
    n, m = len(reference), len(hypothesis)
    matrix = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        matrix[i][0] = i
    for j in range(m + 1):
        matrix[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            cost = 0 if reference[i - 1] == hypothesis[j - 1] else 1
            matrix[i][j] = min(
                matrix[i - 1][j] + 1,
                matrix[i][j - 1] + 1,
                matrix[i - 1][j - 1] + cost,
            )
    substitutions = deletions = insertions = 0
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and matrix[i][j] == matrix[i - 1][j - 1] + (
            0 if reference[i - 1] == hypothesis[j - 1] else 1
        ):
            if reference[i - 1] != hypothesis[j - 1]:
                substitutions += 1
            i, j = i - 1, j - 1
        elif i > 0 and matrix[i][j] == matrix[i - 1][j] + 1:
            deletions += 1
            i -= 1
        else:
            insertions += 1
            j -= 1
    return {"substitutions": substitutions, "deletions": deletions, "insertions": insertions}


def wer_cer(reference_text: str | None, hypothesis_text: str | None) -> dict[str, Any]:
    """
    WER/CER = (S+D+I)/N_ref — may exceed 1 and is never a 0–1 score; with
    N_ref = 0 no ratio is computed. A missing transcription import is reported,
    not guessed.
    """
    if reference_text is None or not str(reference_text).strip():
        return {
            "raw": {"value": None, "reference_present": False},
            "errors": ["reference script absent (task.text); WER/CER not computable"],
        }
    if hypothesis_text is None or not str(hypothesis_text).strip():
        return {
            "raw": {
                "value": None,
                "reference_present": True,
                "hypothesis_present": False,
            },
            "errors": [
                "transcription not imported (eval_inputs.transcription); "
                "import the frozen transcription protocol first"
            ],
        }
    reference = _normalize_text(reference_text)
    hypothesis = _normalize_text(hypothesis_text)
    ref_words = reference.split()
    hyp_words = hypothesis.split()
    word_counts = _levenshtein_align(ref_words, hyp_words)
    ref_chars = list(reference.replace(" ", ""))
    hyp_chars = list(hypothesis.replace(" ", ""))
    char_counts = _levenshtein_align(ref_chars, hyp_chars)
    n_ref_words = len(ref_words)
    n_ref_chars = len(ref_chars)
    return {
        "raw": {
            "value": None,  # WER/CER are raw quantities, not scores
            "reference_present": True,
            "hypothesis_present": True,
            "wer": (
                round(
                    (word_counts["substitutions"] + word_counts["deletions"] + word_counts["insertions"])
                    / n_ref_words,
                    6,
                )
                if n_ref_words
                else None
            ),
            "cer": (
                round(
                    (char_counts["substitutions"] + char_counts["deletions"] + char_counts["insertions"])
                    / n_ref_chars,
                    6,
                )
                if n_ref_chars
                else None
            ),
            "word_counts": word_counts,
            "char_counts": char_counts,
            "reference_word_count": n_ref_words,
            "reference_char_count": n_ref_chars,
            "normalization": "vnext1: Unicode NFKC + casefold + remove Unicode punctuation + collapse whitespace; CER removes spaces; WER uses whitespace tokens (Chinese CER preferred)",
            "note": "WER/CER may exceed 1; they are never averaged as 0–1 scores",
        },
        "errors": [],
    }


__all__ = [
    "AudioData",
    "load_wave",
    "signal_quality",
    "temporal_alignment",
    "loop_seam",
    "wer_cer",
]
