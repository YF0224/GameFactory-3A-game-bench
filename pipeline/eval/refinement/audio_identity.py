"""Audio identity verification via Chromaprint fingerprint matching.

Checks whether a reference audio asset was actually played in a recorded take,
using the trigger timestamps from audio_events.jsonl.

Requirements:
    brew install chromaprint   # provides fpcalc CLI, no GPU needed

Algorithm:
    1. Read audio_events.jsonl to find trigger timestamps for the asset clip.
    2. For each trigger, cut a window from the recorded master submix audio.wav
       starting 0.3s before the trigger, length = reference duration.
    3. Compute Chromaprint fingerprints for both reference and window.
    4. Compare fingerprints via 32-bit XOR popcount (bit-level Hamming distance).
    5. If ANY trigger window matches (similarity > MATCH_THRESHOLD), return True.

The 70% threshold (30% bit error rate) is calibrated for engine master submix
recordings: the same audio file played through a game engine has 10-20% bit
error vs the original due to engine mixing, reverb, and other audio effects.
Completely different audio typically has 45-70% bit error.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

MATCH_THRESHOLD = 0.70   # similarity must exceed this to count as a match
MIN_DURATION_S = 1.5     # fpcalc needs at least ~1.2s to generate a fingerprint
WINDOW_BUFFER_S = 0.3    # seconds before trigger to include in window


def _fpcalc_available() -> bool:
    return shutil.which('fpcalc') is not None


def _fpcalc(path: Path) -> dict | None:
    """Run fpcalc -raw -json on a wav file. Returns None on failure."""
    try:
        r = subprocess.run(['fpcalc', '-raw', '-json', str(path)],
                           capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return None
        return json.loads(r.stdout)
    except Exception:
        return None


def _wav_duration(path: Path) -> float:
    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate()


def _cut_wav(src: Path, offset_s: float, duration_s: float) -> Path | None:
    """Cut a window from src wav and write to a temp file. Returns temp path."""
    try:
        with wave.open(str(src)) as w:
            sr = w.getframerate()
            w.setpos(int(offset_s * sr))
            frames = w.readframes(int(duration_s * sr))
            params = w.getparams()
        tmp = tempfile.NamedTemporaryFile(suffix='.wav', delete=False)
        with wave.open(tmp.name, 'wb') as w:
            w.setparams(params)
            w.writeframes(frames)
        return Path(tmp.name)
    except Exception:
        return None


def _fingerprint_similarity(fp_a: list[int], fp_b: list[int]) -> float:
    """Compute similarity (1 - bit error rate) between two raw fingerprints."""
    n = min(len(fp_a), len(fp_b))
    if n == 0:
        return 0.0
    total_bits = n * 32
    diff_bits = sum(bin(x ^ y).count('1') for x, y in zip(fp_a[:n], fp_b[:n]))
    return 1.0 - diff_bits / total_bits


def check_audio_identity(
    ref_wav: Path,
    recorded_wav: Path,
    audio_events_jsonl: Path,
    clip_name: str,
) -> dict:
    """Check if clip_name was actually played in the recording.

    Args:
        ref_wav: Reference audio asset file (the original .wav to match against).
        recorded_wav: Master submix recording from the take (audio.wav).
        audio_events_jsonl: audio_events.jsonl from the take record directory.
        clip_name: Clip name to look up in audio_events (e.g. 'G015_sfx_012').

    Returns:
        dict with keys:
            matched: bool — True if any trigger window matches the reference
            similarity_scores: list of float — similarity for each trigger window
            best_similarity: float — highest similarity found
            trigger_count: int — number of start events found for this clip
            fpcalc_available: bool
            error: str | None — error message if check could not be completed
    """
    result = {
        'matched': False,
        'similarity_scores': [],
        'best_similarity': 0.0,
        'trigger_count': 0,
        'fpcalc_available': False,
        'error': None,
    }

    if not _fpcalc_available():
        result['error'] = 'fpcalc not found; install with: brew install chromaprint'
        return result
    result['fpcalc_available'] = True

    if not ref_wav.is_file():
        result['error'] = f'reference wav not found: {ref_wav}'
        return result
    if not recorded_wav.is_file():
        result['error'] = f'recorded wav not found: {recorded_wav}'
        return result

    # Check reference duration — fpcalc needs MIN_DURATION_S
    try:
        dur_ref = _wav_duration(ref_wav)
    except Exception as e:
        result['error'] = f'could not read reference wav: {e}'
        return result

    if dur_ref < MIN_DURATION_S:
        result['error'] = (f'reference audio too short ({dur_ref:.2f}s < {MIN_DURATION_S}s) '
                           f'for Chromaprint fingerprinting')
        return result

    # Fingerprint the reference
    fp_ref_data = _fpcalc(ref_wav)
    if fp_ref_data is None:
        result['error'] = 'fpcalc failed on reference wav'
        return result
    fp_ref = fp_ref_data.get('fingerprint', [])
    if not fp_ref:
        result['error'] = 'empty fingerprint for reference wav'
        return result

    # Load trigger events
    if not audio_events_jsonl.is_file():
        result['error'] = f'audio_events.jsonl not found: {audio_events_jsonl}'
        return result

    triggers = []
    try:
        for line in audio_events_jsonl.read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            ev = json.loads(line)
            clip = ev.get('clip', '')
            # Match by exact name or by stem (strip path and extension)
            if (ev.get('event') == 'start' and
                    (clip == clip_name or
                     Path(clip).stem == clip_name or
                     clip_name in clip)):
                triggers.append(ev['t_ms'])
    except Exception as e:
        result['error'] = f'could not parse audio_events.jsonl: {e}'
        return result

    result['trigger_count'] = len(triggers)
    if not triggers:
        result['error'] = f'no start events found for clip "{clip_name}"'
        return result

    # Compare each trigger window against the reference
    tmp_files = []
    try:
        for t_ms in triggers:
            offset_s = max(0.0, t_ms / 1000 - WINDOW_BUFFER_S)
            window_s = dur_ref  # exactly one ref length

            tmp = _cut_wav(recorded_wav, offset_s, window_s)
            if tmp is None:
                result['similarity_scores'].append(0.0)
                continue
            tmp_files.append(tmp)

            fp_win_data = _fpcalc(tmp)
            if fp_win_data is None:
                result['similarity_scores'].append(0.0)
                continue
            fp_win = fp_win_data.get('fingerprint', [])
            if not fp_win:
                result['similarity_scores'].append(0.0)
                continue

            sim = _fingerprint_similarity(fp_ref, fp_win)
            result['similarity_scores'].append(sim)

    finally:
        for f in tmp_files:
            try:
                f.unlink()
            except Exception:
                pass

    if result['similarity_scores']:
        result['best_similarity'] = max(result['similarity_scores'])
        result['matched'] = result['best_similarity'] > MATCH_THRESHOLD

    return result
