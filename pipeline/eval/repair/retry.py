"""Bounded recovery at persisted evaluation steps; product verdicts are values."""
from __future__ import annotations

import importlib
import functools
import inspect
import json
import os
import sys
import time
import traceback
from pathlib import Path

_REPO = Path(__file__).resolve().parents[3]
_TOOL_ROOTS = (_REPO / 'pipeline/eval', _REPO / 'engine_adapters', _REPO / 'scripts/eval')


def _receipt(out, entry):
    # A full disk / broken output path must not hide the original exception.
    try:
        Path(out).mkdir(parents=True, exist_ok=True)
        with (Path(out) / 'step_recovery.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(entry, ensure_ascii=False, default=str) + '\n')
    except Exception as exc:
        print(f'Cannot save repair receipt: {exc}', file=sys.stderr)


def _workdir(exc):
    selected = _TOOL_ROOTS[0]
    for frame in traceback.extract_tb(exc.__traceback__):
        path = Path(frame.filename).resolve()
        for root in _TOOL_ROOTS:
            if path.is_relative_to(root) and not path.is_relative_to(_REPO / 'pipeline/eval/repair'):
                selected = root
    return selected


def _reload_changed(result):
    """Load accepted Python fixes before retrying module-based operations."""
    changed = {Path(p).resolve() for p in result.get('reload_files', [])}
    if not changed:
        return
    importlib.invalidate_caches()
    for module in list(sys.modules.values()):
        filename = getattr(module, '__file__', None)
        if not filename or Path(filename).resolve() not in changed:
            continue
        cached = getattr(module, '__cached__', None)
        if cached:
            Path(cached).unlink(missing_ok=True)
        if module.__name__ != '__main__':
            importlib.reload(module)


def repair_step(out, manifest, step, operation, *, repair=None):
    """Repair once and retry only this step. Never catches user cancellation.

    The callback is the existing static-repair / reviewed-agent-repair dispatcher.
    Error receipts preserve both failures; exhaustion propagates the real exception.
    """
    if repair is None:
        from pipeline.eval.whitebox.core.pipeline import _try_repair
        repair = _try_repair
    try:
        return operation()
    except Exception as original:
        if getattr(original, '_eval_repair_attempted', False):
            raise
        original._eval_repair_attempted = True
        entry = {'step': step, 'time': time.time(), 'error': f'{type(original).__name__}: {original}',
                 'traceback': traceback.format_exc(), 'state': 'failed'}
        _receipt(out, entry)
        if os.environ.get('A3GAME_AUTO_REPAIR', '1') == '0':
            raise
        from pipeline.eval.repair import launch_repair
        from pipeline.eval.whitebox.core.llm import HarnessError
        project_failure = isinstance(original, HarnessError) and launch_repair.repairable(str(original))
        context = {**(manifest or {}), '_repair_workdir': None if project_failure else str(_workdir(original))}
        failure = f'{type(original).__name__}: {original}\nSTEP: {step}\n{entry["traceback"]}'
        try:
            result = repair(Path(out), failure, context)
        except Exception as repair_error:
            _receipt(out, {**entry, 'state': 'repair_error', 'repair_error': repr(repair_error)})
            raise original from repair_error
        if not isinstance(result, dict) or not result.get('ok'):
            _receipt(out, {**entry, 'state': 'unrepaired', 'repair': result})
            raise
        try:
            _reload_changed(result)
            value = operation()
        except Exception as retry_error:
            retry_error._eval_repair_attempted = True
            _receipt(out, {**entry, 'state': 'retry_failed', 'retry_error': repr(retry_error),
                           'retry_traceback': traceback.format_exc()})
            raise retry_error from original
        _receipt(out, {**entry, 'state': 'recovered', 'repair': result})
        return value


def repair_run(function):
    """Catch orchestration bugs outside individual persisted operation boundaries."""
    signature = inspect.signature(function)

    @functools.wraps(function)
    def wrapped(*args, **kwargs):
        bound = signature.bind(*args, **kwargs)
        out = Path(bound.arguments['out'])
        manifest = {}
        try:
            manifest = json.loads((out / 'manifest.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            pass
        return repair_step(out, manifest, function.__qualname__,
                           lambda: function(*args, **kwargs))
    return wrapped
