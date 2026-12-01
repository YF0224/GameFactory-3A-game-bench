"""Stage 3 CG playback evidence and audio import identity binding."""
from __future__ import annotations
import json
import os
from pathlib import Path
from ..whitebox.core.paths import read_json, write_json
from ..whitebox.evidence import asset_views
from ..whitebox.plan import plan

def _load_cg_events(take_dir: Path) -> list:
    """Load cg_start/cg_end events from event_trace.jsonl or state_trace.jsonl."""
    events = []
    event_trace = take_dir / 'event_trace.jsonl'
    if event_trace.exists():
        for line in event_trace.read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            e = json.loads(line)
            name = e.get('event', '')
            if name in ('cg_start', 'cg_end'):
                events.append({
                    'event': name, 't_ms': e['t_ms'],
                    'key': e.get('payload', {}).get('id', ''),
                    'skipped': e.get('payload', {}).get('skipped', False),
                    'duration': e.get('payload', {}).get('duration', 0.0),
                })
    state_trace = take_dir / 'state_trace.jsonl'
    if state_trace.exists() and not events:
        seen = set()
        for line in state_trace.read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            s = json.loads(line)
            for ev in s.get('values', {}).get('events', []):
                name = ev.get('event_name', '')
                if name not in ('cg_start', 'cg_end'):
                    continue
                key = ev.get('payload', {}).get('key', '')
                dedup = (name, key)
                if dedup in seen:
                    continue
                seen.add(dedup)
                events.append({
                    'event': name, 't_ms': s['t_ms'], 'key': key,
                    'skipped': ev.get('payload', {}).get('skipped', False),
                    'duration': ev.get('payload', {}).get('duration', 0.0),
                })
    return events


def _load_take_frames(take_dir: Path) -> list:
    """Load frame_index.jsonl, normalizing path/file key."""
    frame_index = take_dir / 'frame_index.jsonl'
    if not frame_index.exists():
        return []
    frames = []
    for line in frame_index.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        f = json.loads(line)
        if 'path' not in f and 'file' in f:
            f['path'] = f['file']
        frames.append(f)
    return frames


def score_cg_take(take_dir: Path, asset_id: str = '') -> dict:
    """Score CG video coverage for a stage3 take directory.

    10%  = no cg_start event (source wired only)
    50%  = cg_start event found, frames missing or incomplete
    100% = cg_start + first frame near event + last frame covers end
           (skipped CG: only first frame required)
    """
    frames = _load_take_frames(take_dir)
    cg_events = _load_cg_events(take_dir)
    cg_starts = [e for e in cg_events if e['event'] == 'cg_start']
    cg_ends   = [e for e in cg_events if e['event'] == 'cg_end']

    if not cg_starts:
        return {'credit': 0.10, 'reason': 'no cg_start event found',
                'evidence': {'take_dir': str(take_dir), 'asset_id': asset_id}}

    best_credit, best_reason, best_evidence = 0.0, '', {}
    for start_ev in cg_starts:
        t_start = start_ev['t_ms']
        end_ev = next((e for e in cg_ends if e['t_ms'] >= t_start), None)
        if end_ev is None:
            if best_credit < 0.50:
                best_credit, best_reason = 0.50, f'cg_start t={t_start}ms but no matching cg_end'
            continue
        t_end = end_ev['t_ms']
        skipped = end_ev.get('skipped', False)
        window = [f for f in frames if t_start - 500 <= f['t_ms'] <= t_end + 500]
        ev = {'take_dir': str(take_dir), 'asset_id': asset_id,
              't_start': t_start, 't_end': t_end, 'skipped': skipped, 'window_frames': window}
        if not window:
            if best_credit < 0.50:
                best_credit, best_reason, best_evidence = 0.50, f'cg_start t={t_start}ms but no frames in window', ev
            continue
        first_f = min(window, key=lambda f: f['t_ms'])
        last_f  = max(window, key=lambda f: f['t_ms'])
        first_ok = abs(first_f['t_ms'] - t_start) <= 2000
        first_exists = (take_dir / first_f['path']).exists()
        last_exists  = (take_dir / last_f['path']).exists()
        ev.update(first_frame=first_f, last_frame=last_f,
                  first_frame_exists=first_exists, last_frame_exists=last_exists)
        if skipped:
            credit = 1.00 if first_ok and first_exists else 0.50
            reason = (f'skipped CG key={start_ev["key"]!r}, first frame {first_f["path"]} t={first_f["t_ms"]}ms'
                      if credit == 1.00 else f'skipped CG, first frame not ok (first_ok={first_ok}, exists={first_exists})')
        else:
            last_ok = last_f['t_ms'] >= t_end - 1000
            if first_ok and last_ok and first_exists and last_exists:
                credit = 1.00
                reason = (f'full CG t={t_start}-{t_end}ms, frames {first_f["path"]} '
                          f'({first_f["t_ms"]}ms) → {last_f["path"]} ({last_f["t_ms"]}ms), '
                          f'{len(window)} frames')
            elif first_ok:
                credit = 0.50
                reason = f'first frame ok but last frame t={last_f["t_ms"]}ms < cg_end t={t_end}ms'
            else:
                credit = 0.50
                reason = f'first frame t={first_f["t_ms"]}ms not within 2s of cg_start t={t_start}ms'
        if credit > best_credit:
            best_credit, best_reason, best_evidence = credit, reason, ev
    return {'credit': best_credit, 'reason': best_reason, 'evidence': best_evidence}


def score_audio_take(take_dir: Path, asset_id: str, clip_name: str,
                     ref_wav: Path | None = None) -> dict:
    """Score audio import for a stage3 take directory.

    10%  = no audio_events.jsonl or no trigger for clip
    50%  = trigger event found
    100% = trigger + Chromaprint fingerprint match (requires fpcalc + ref_wav)
    """
    evidence = {'take_dir': str(take_dir), 'asset_id': asset_id, 'clip_name': clip_name}
    audio_events_path = take_dir / 'audio_events.jsonl'
    if not audio_events_path.exists():
        return {'credit': 0.10, 'reason': 'no audio_events.jsonl', 'evidence': evidence}
    all_events = [json.loads(l) for l in audio_events_path.read_text(encoding='utf-8').splitlines() if l.strip()]
    triggers = [e for e in all_events if e.get('event') == 'start' and
                (e.get('clip') == clip_name or clip_name in e.get('clip', '') or
                 Path(e.get('clip', '')).stem == clip_name)]
    evidence['triggers'] = triggers
    if not triggers:
        return {'credit': 0.10, 'reason': f'no trigger for clip {clip_name!r}', 'evidence': evidence}
    if ref_wav and ref_wav.is_file():
        try:
            from pipeline.eval.refinement.audio_identity import check_audio_identity
            rec_wav = take_dir / 'audio.wav'
            result = check_audio_identity(ref_wav, rec_wav, audio_events_path, clip_name)
            evidence.update(fingerprint_checked=True, fingerprint_matched=result['matched'],
                            best_similarity=result['best_similarity'])
            if result['matched']:
                return {'credit': 1.00,
                        'reason': f'trigger t={triggers[0]["t_ms"]}ms + fingerprint match ({result["best_similarity"]:.3f})',
                        'evidence': evidence}
            return {'credit': 0.50,
                    'reason': f'trigger found but fingerprint below threshold (best={result["best_similarity"]:.3f})',
                    'evidence': evidence}
        except Exception as exc:
            evidence['fingerprint_error'] = str(exc)
    return {'credit': 0.50, 'reason': f'trigger at t={triggers[0]["t_ms"]}ms; no fingerprint check',
            'evidence': evidence}


def _inject_audio_identity_paths(out: Path, rows: list) -> None:
    """Fill audio_ref_wav, audio_rec_wav, audio_events_jsonl into audio import rows.

    Called by score() before metric.credit() so _import_credit() can run
    Chromaprint fingerprint matching without discovering paths at score time.
    Operates in-place; silently skips rows where any path cannot be resolved.
    """
    from pipeline.eval.refinement.audio_identity import MATCH_THRESHOLD  # noqa: F401 — confirm importable
    # Find the recorded audio.wav from the latest take that has one
    rec_wav = None
    audio_events = None
    for take_dir in sorted(out.glob('takes/*/record'), key=lambda p: int(p.parent.name)
                           if p.parent.name.isdigit() else 0, reverse=True):
        candidate = take_dir / 'audio.wav'
        events = take_dir / 'audio_events.jsonl'
        if candidate.is_file() and events.is_file():
            rec_wav = candidate
            audio_events = events
            break

    if rec_wav is None or audio_events is None:
        return  # no recorded audio found, skip

    # Prefer the configured or canonical input root; retain old output layouts.
    configured = os.environ.get('A3GAME_ASSET_INPUT_ROOT')
    canonical = Path(__file__).resolve().parents[3] / 'test_data' / 'eval_data' / 'asset'
    asset_root = Path(configured) if configured else canonical
    if not asset_root.is_dir():
        if configured:
            return
        asset_root = None
    for parent in out.resolve().parents:
        if asset_root is None and parent.name == 'outputs':
            candidate = parent / 'asset'
            if candidate.is_dir():
                asset_root = candidate
                break
    if asset_root is None:
        return  # asset root not found — assets not yet migrated to this repo

    for r in rows:
        if r.get('metric') != 'import' or r.get('asset_kind') != 'audio':
            continue
        asset_id = r.get('asset_id', '')
        if not asset_id:
            continue
        # Search for audio.wav under asset_root/<any_game>/assets/audio/<asset_id>/
        ref_wav = None
        for game_dir in asset_root.glob('*'):
            candidate = game_dir / 'assets' / 'audio' / asset_id / 'audio.wav'
            if candidate.is_file():
                ref_wav = candidate
                break
        if ref_wav is None:
            continue
        r['audio_ref_wav'] = str(ref_wav)
        r['audio_rec_wav'] = str(rec_wav)
        r['audio_events_jsonl'] = str(audio_events)



def render_asset_views(out: Path, manifest: dict, rows: list[dict], peers) -> None:
    """In-engine four-view renders of imported 3D assets (after take 1: the working copy is imported).
    Failures retain their error receipt and propagate to the pipeline repair boundary."""
    if not asset_views.targets(rows):
        return
    try:
        if manifest['engine'] == 'unity3d':
            binary = read_json(plan.take_dir(out, 1) / 'record' / 'unity_editor.json')['editor']['binary']
            asset_views.render_unity(out, binary, rows, peers=peers)
            asset_views.render_source_unity(out, binary)       # original asset files: texture baseline
        else:
            write_json(out / 'asset_views' / 'asset_views.json',
                       {'version': asset_views.VERSION, 'engine': manifest['engine'], 'assets': {},
                        'skipped': 'no in-engine view renderer for this engine yet'})
    except Exception as exc:      # recorded harness gap, not a product fault
        (out / 'asset_views').mkdir(exist_ok=True)
        write_json(out / 'asset_views' / 'asset_views_error.json', {'error': f'{type(exc).__name__}: {exc}'})
        raise

