"""Auto-repair: UE admission found the runtime/project copy in an inconsistent state.

This happens when:
- runtime/ue_admission/ was deleted while runtime/project/ was kept
- runtime/project/ already has the eval recording plugin overlaid
- Re-admission requires the working copy to match validation_source before overlay

Fix: rebuild runtime/project from the frozen input/project snapshot, then clear
all admission and launch_repair state so the pipeline re-runs admission cleanly.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from pipeline.eval.whitebox.core.paths import read_json, write_json

DESCRIPTION = (
    'Rebuild runtime/project from the frozen input/project snapshot when '
    'UE admission detects an inconsistent working copy (plugin already overlaid).'
)
ENGINES = ['ue5']
ERROR_PATTERNS = [
    'Validation copy authored files must match validation_source before overlay',
]


def apply(out: Path, *, manifest: dict, error: str, **kwargs) -> dict:
    """Rebuild runtime/project from input/project and clear admission state.

    Returns {"ok": True} when the rebuild succeeded and a retry is safe.
    Returns {"ok": False, "reason": ...} when preconditions are not met.
    """
    out = Path(out)

    if manifest.get('engine') != 'ue5':
        return {'ok': False, 'reason': 'not a ue5 delivery'}

    # Only handle the inconsistent-overlay error; other admission failures go to LLM
    if 'Validation copy authored files must match validation_source before overlay' not in error:
        return {'ok': False, 'reason': 'error pattern not matched'}

    input_project = out / 'input' / 'project'
    runtime_project = out / 'runtime' / 'project'

    if not input_project.is_dir():
        return {'ok': False, 'reason': 'input/project snapshot not found; cannot rebuild'}

    # Preserve prior work and failures rather than deleting the audit trail.
    history = out / 'runtime' / 'ue_admission_rebuild'
    history.mkdir(parents=True, exist_ok=True)
    n = 1
    while (history / f'attempt_{n:03d}').exists():
        n += 1
    archive = history / f'attempt_{n:03d}'
    archive.mkdir()
    if runtime_project.exists():
        try:
            runtime_project.rename(archive / 'project')
        except Exception as exc:  # noqa: BLE001
            return {'ok': False, 'reason': f'failed to remove runtime/project: {exc}'}

    # Rebuild from the frozen snapshot
    try:
        shutil.copytree(str(input_project), str(runtime_project))
    except Exception as exc:  # noqa: BLE001
        return {'ok': False, 'reason': f'failed to copy input/project to runtime/project: {exc}'}

    # Clear admission and launch_repair state so the pipeline re-runs them cleanly
    for stale in ('ue_admission',):
        stale_dir = out / 'runtime' / stale
        if stale_dir.exists():
            try:
                stale_dir.rename(archive / stale)
            except Exception:  # noqa: BLE001
                pass  # best-effort; admission will detect and re-run

    # Write a recovery receipt for audit trail
    receipt_dir = out / 'runtime' / 'ue_admission_rebuild'
    receipt_dir.mkdir(parents=True, exist_ok=True)
    write_json(receipt_dir / 'receipt.json', {
        'action': 'rebuilt_runtime_project_from_input_snapshot',
        'trigger_error': error[:300],
        'module': __name__,
        'input_project': str(input_project),
        'runtime_project': str(runtime_project),
    })

    return {
        'ok': True,
        'action': 'rebuilt runtime/project from input/project snapshot',
        'detail': str(runtime_project),
    }
