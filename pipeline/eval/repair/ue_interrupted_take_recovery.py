"""Preserve a SIGTERM-interrupted UE take before one fresh recording attempt.

Partial captures never become a record_result. Completed takes, product crashes,
unknown exits and live owners remain blocked for inspection.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from pipeline.eval.whitebox.core.paths import read_json, sha256, write_json

DESCRIPTION = 'Archive an externally terminated, incomplete UE recording once; retain all raw evidence'
ENGINES = ['ue5']
ERROR_PATTERNS = ['exists from an unfinished take; inspect it before recording again']
ARCHIVE = 'native_interrupted'


def _plain(runtime: Path) -> None:
    for path in (runtime, *runtime.parents, runtime / 'native', runtime / '.postprocess.lock'):
        if path.is_symlink():
            raise ValueError('Linked run paths cannot be recovered')


def inspect(out: Path, take: int) -> dict:
    """Read-only eligibility check; absence of process access fails closed."""
    from engine_adapters.ue5.playtest.isolation import process_table

    out = Path(out).absolute()
    runtime = out / 'takes' / str(take) / 'record'
    native = runtime / 'native'
    destination = native / 'take'
    _plain(runtime)
    if (runtime / ARCHIVE).exists():
        raise ValueError('The single interrupted-take recovery was already reserved')
    if any((runtime / name).exists() for name in (
            'record_result.json', 'adapter_result.json', 'frame_index.jsonl',
            'actions.jsonl', 'frames')):
        raise ValueError('Completed or collected evidence must be reused or inspected')
    if not native.is_dir() or {p.name for p in native.iterdir()} != {'take'}:
        raise ValueError('Not a single interrupted native take')
    paths = list(native.rglob('*'))
    if any(p.is_symlink() or not (p.is_file() or p.is_dir()) for p in paths):
        raise ValueError('Native evidence contains links or special files')
    if any((destination / name).exists() for name in (
            'cleanup.json', 'runner_exit.json', 'game_crash.json', 'record_result.json')):
        raise ValueError('Finalized native exit requires its existing validation path')
    launch = read_json(destination / 'launch.json')
    ready = read_json(destination / 'play_started.json')
    startup = read_json(destination / 'startup_readiness.json')
    project = (out / 'runtime/project').resolve()
    command = launch['command']
    uprojects = [arg for arg in command if arg.endswith('.uproject')]
    if len(uprojects) != 1 or Path(uprojects[0]).resolve().parent != project:
        raise ValueError('Launch does not belong to this evaluation project')
    if (f'-A3PlaytestOutput={destination}' not in command
            or ready.get('pid') != launch['pid'] or startup.get('pid') != launch['pid']
            or not ready.get('native_recorder')
            or ready.get('native_input_token') != launch['native_input_token']
            or ready.get('native_input_port') != launch['port']
            or startup['marker_sha256'] != sha256(destination / 'play_started.json')
            or startup['capture_schedule_sha256'] != sha256(destination / 'capture_schedule.json')):
        raise ValueError('Native launch/readiness binding differs')
    logs = '\n'.join((destination / name).read_text(errors='replace')
                     for name in ('unreal.log', 'engine.log'))
    if 'Engine exit requested (reason: Mac GracefulTerminationHandler)' not in logs:
        raise ValueError('No explicit external termination marker')
    if any(marker in logs.lower() for marker in (
            '=== critical error:', 'fatal error:', 'assertion failed:',
            'ensure condition failed:', 'signal 11', 'signal 6',
            'segmentation fault', 'sigsegv', 'sigabrt')):
        raise ValueError('Possible product failure must remain observable')
    frames = [json.loads(line) for line in (destination / 'frame_index.jsonl').read_text().splitlines()
              if line.strip()]
    duration = startup['recording_ms']
    last = max(row['sample_at_ms'] for row in frames)
    if not 0 <= last < duration:
        raise ValueError('Not an incomplete capture window')
    identities = read_json(destination / 'process_ownership.json')['identities']
    owner = identities.get(str(launch['pid']))
    if not owner or len(owner) != 2 or owner[1] != ' '.join(command):
        raise ValueError('Missing original launch ownership')
    table = process_table()
    if any(int(pid) in table and tuple(table[int(pid)][1:]) == tuple(identity)
           for pid, identity in identities.items()):
        raise ValueError('An original recording process is still alive')
    if any(str(project) in row[2] or str(native) in row[2] for row in table.values()):
        raise ValueError('A process still references this recording or project')
    return {'reason': 'external SIGTERM interrupted the recorder before finalization',
            'take': take, 'plan_sha256': sha256(runtime.parent / 'plan.json'),
            'recording_ms': duration, 'last_sample_at_ms': last,
            'native_sha256': {str(p.relative_to(native)): sha256(p) for p in paths if p.is_file()},
            'evidence_policy': 'partial capture retained; fresh record must pass all normal validation'}


def apply(out: Path, **kwargs) -> dict:
    """Reserve one archival retry under the recorder's existing per-take lock."""
    from pipeline.eval.whitebox.record.record import _record_lock

    out = Path(out).absolute()
    if kwargs.get('manifest', {}).get('engine') != 'ue5':
        return {'ok': False, 'action': 'inspect', 'detail': 'UE recording only'}
    match = re.search(re.escape(str(out)) + r'/takes/([1-9][0-9]*)/record/native '
                      + re.escape(ERROR_PATTERNS[0]), kwargs.get('error', ''))
    if not match:
        return {'ok': False, 'action': 'inspect', 'detail': 'No bound unfinished-take path'}
    take = int(match[1])
    try:
        _plain(out / 'takes' / str(take) / 'record')
        with _record_lock(out, take):
            proof = inspect(out, take)
            runtime = out / 'takes' / str(take) / 'record'
            archive = runtime / ARCHIVE
            archive.mkdir()  # Exclusive reservation: never repeat a failed recovery.
            write_json(archive / 'recovery.json', proof)
            (runtime / 'native').rename(archive / 'native')
        return {'ok': True, 'action': 'retry_record',
                'detail': f'Original partial take preserved at {archive}; retry the accepted plan once'}
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        return {'ok': False, 'action': 'inspect', 'detail': str(exc)}
