"""Auto-repair: Unity import fails with a non-zero exit code but no diagnosed compile error.

This typically happens when the import exits due to a transient lock file, a missing
Library/ cache that Unity cannot rebuild on the first attempt, or an incomplete package
resolution step. The fix: delete the Library/ cache directory from the runtime copy so
Unity rebuilds it cleanly on the next record attempt.

No recorded take can enter this path: record.py raises the error before the native/
directory is created with any gameplay frames.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from pipeline.eval.whitebox.core.paths import read_json, write_json

DESCRIPTION = (
    'Unity import exited non-zero without a CS compiler error; '
    'wipe Library/ cache in the runtime copy so the next attempt rebuilds it.'
)
ENGINES = ['unity3d']
ERROR_PATTERNS = [
    'Unity import failed without a diagnosed compile error',
    'Unity metadata initialization already attempted',
    'Unity metadata initialization already claimed',
    'UPM server killed',
]


def apply(out: Path, *, manifest: dict, error: str, **kwargs) -> dict:
    """Repair Unity import / metadata initialization failures.

    - 'Unity import failed without a diagnosed compile error': wipe Library/ cache.
    - 'Unity metadata initialization already attempted': clear the failed receipt so
      the next attempt re-runs the metadata step from scratch.

    Returns {"ok": True} when the fix was applied and a retry is safe.
    Returns {"ok": False, "reason": ...} when preconditions are not met.
    """
    out = Path(out)

    if manifest.get('engine') != 'unity3d':
        return {'ok': False, 'reason': 'not a unity3d delivery'}

    runtime = out / 'runtime'

    # --- Case 1: failed unity_input_metadata receipt (or dir still exists from prior repair) ---
    if ('Unity metadata initialization already attempted' in error
            or 'Unity metadata initialization already claimed' in error):
        receipt_dir = runtime / 'unity_input_metadata'
        if not receipt_dir.is_dir():
            return {'ok': False, 'reason': 'unity_input_metadata/ directory not found'}
        receipt_path = receipt_dir / 'receipt.json'
        receipt = read_json(receipt_path) if receipt_path.is_file() else {}
        # Only clear if the previous attempt failed (not if it succeeded)
        if receipt.get('status') == 'metadata_ready':
            return {'ok': False, 'reason': 'metadata was already successfully initialized; not clearing'}
        try:
            shutil.rmtree(str(receipt_dir))
        except Exception as exc:  # noqa: BLE001
            return {'ok': False, 'reason': f'failed to remove unity_input_metadata/: {exc}'}
        # Do NOT recreate the directory: record.py's guard keys on receipt_dir.exists(),
        # and an existing dir without a valid receipt.json re-raises the same error.
        # Leave the receipt trace in runtime/ instead.
        write_json(runtime / 'unity_input_metadata_recovery.json', {
            'action': 'cleared_failed_metadata_receipt',
            'prior_status': receipt.get('status', 'unknown'),
            'trigger_error': error[:300],
            'module': __name__,
        })
        return {
            'ok': True,
            'action': 'cleared failed unity_input_metadata receipt for retry',
            'detail': str(receipt_dir),
        }

    # --- Case 2: Unity import failed without compile error — wipe Library/ ---
    project = (runtime / 'project').resolve()
    if not project.is_dir():
        return {'ok': False, 'reason': 'runtime/project does not exist'}

    library = project / 'Library'
    if not library.is_dir():
        return {'ok': False, 'reason': 'Library/ not present; nothing to clear'}

    import_result_path = runtime / 'import_result.json'
    if import_result_path.is_file():
        result = read_json(import_result_path)
        if result.get('product_errors'):
            return {'ok': False, 'reason': 'product (compiler) errors present; not a cache issue'}
        if result.get('timeout'):
            return {'ok': False, 'reason': 'import timed out; clearing cache unlikely to help'}

    # Guard: no take/1/record/native with gameplay frames must exist
    native = out / 'takes' / '1' / 'record' / 'native'
    if native.is_dir():
        allowed = {'_scenario.json', 'capture_schedule.json', 'editor_cleanup.json',
                   'editor_failure.json', 'endpoint_settle_guards.json'}
        present = {p.name for p in native.iterdir() if p.is_file()}
        gameplay_dirs = [p for p in native.iterdir() if p.is_dir()]
        if gameplay_dirs or (present - allowed):
            return {'ok': False, 'reason': 'native/ already contains gameplay content'}

    try:
        shutil.rmtree(str(library))
    except Exception as exc:  # noqa: BLE001
        return {'ok': False, 'reason': f'failed to remove Library/: {exc}'}

    if import_result_path.is_file():
        import_result_path.unlink(missing_ok=True)

    receipt_dir = runtime / 'unity_import_cache_recovery'
    receipt_dir.mkdir(parents=True, exist_ok=True)
    write_json(receipt_dir / 'receipt.json', {
        'action': 'cleared_library_cache',
        'library_path': str(library),
        'trigger_error': error[:300],
        'module': __name__,
    })

    return {
        'ok': True,
        'action': 'cleared Library/ cache for clean reimport',
        'detail': str(library),
    }

    # Only for Unity
    if manifest.get('engine') != 'unity3d':
        return {'ok': False, 'reason': 'not a unity3d delivery'}

    runtime = out / 'runtime'
    project = (runtime / 'project').resolve()
    if not project.is_dir():
        return {'ok': False, 'reason': 'runtime/project does not exist'}

    library = project / 'Library'
    if not library.is_dir():
        return {'ok': False, 'reason': 'Library/ not present; nothing to clear'}

    # Import must have written a result that confirms: non-zero exit, no product errors
    import_result_path = runtime / 'import_result.json'
    if import_result_path.is_file():
        result = read_json(import_result_path)
        if result.get('product_errors'):
            return {'ok': False, 'reason': 'product (compiler) errors present; not a cache issue'}
        if result.get('timeout'):
            return {'ok': False, 'reason': 'import timed out; clearing cache unlikely to help'}

    # Guard: no take/1/record/native with gameplay frames must exist (would mean a recording
    # is already in progress and clearing Library would corrupt it)
    native = out / 'takes' / '1' / 'record' / 'native'
    if native.is_dir():
        # Only safe if native is empty or contains only control files
        allowed = {'_scenario.json', 'capture_schedule.json', 'editor_cleanup.json',
                   'editor_failure.json', 'endpoint_settle_guards.json'}
        present = {p.name for p in native.iterdir() if p.is_file()}
        gameplay_dirs = [p for p in native.iterdir() if p.is_dir()]
        if gameplay_dirs or (present - allowed):
            return {'ok': False, 'reason': 'native/ already contains gameplay content'}

    # Clear Library/
    try:
        shutil.rmtree(str(library))
    except Exception as exc:  # noqa: BLE001
        return {'ok': False, 'reason': f'failed to remove Library/: {exc}'}

    # Remove stale import_result.json so the next import runs cleanly
    if import_result_path.is_file():
        import_result_path.unlink(missing_ok=True)

    # Write a receipt
    receipt_dir = runtime / 'unity_import_cache_recovery'
    receipt_dir.mkdir(parents=True, exist_ok=True)
    write_json(receipt_dir / 'receipt.json', {
        'action': 'cleared_library_cache',
        'library_path': str(library),
        'trigger_error': error[:300],
        'module': __name__,
    })

    return {
        'ok': True,
        'action': 'cleared Library/ cache for clean reimport',
        'detail': str(library),
    }
