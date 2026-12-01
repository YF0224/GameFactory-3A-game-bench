"""Convert native directory deliveries into the same manifest evaluation path."""
from pathlib import Path
from datetime import datetime
import os

from .common import BENCH, OUTPUTS, dump, read, sha, validate_out
from ..stage2 import KINDS, run_manifest

TASKS = {'obj': ('3D_object', 'object_tasks.jsonl'), 'scene': ('3D_scene', 'scene_tasks.jsonl'),
         'cg': ('cg_video', 'cg_tasks.jsonl'), 'audio': ('audio', 'audio_tasks.jsonl')}
FILES = {'obj': ('model.glb',), 'scene': ('model.glb', 'scene.glb'),
         'cg': ('video.mp4', 'video.webm', 'video.ogv'), 'audio': ('audio.wav',)}


def task_rows(case, scope):
    import json
    sub, name = TASKS[scope]
    path = case / sub / name
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def references(case):
    refs = []
    import json
    for sub, name, role in [('3D_scene', 'scene_tasks.jsonl', 'scene'), ('tpose', 'tpose_tasks.jsonl', 'character'),
                            ('3D_object', 'object_tasks.jsonl', 'object'), ('cg_video', 'cg_tasks.jsonl', 'cg')]:
        path = case / sub / name
        if not path.exists():
            continue
        for line in path.read_text().splitlines():
            if not line.strip():
                continue
            task = json.loads(line)
            locator = task.get('image_path')
            if not locator:
                continue
            image = BENCH / locator
            if not image.is_file():
                parts = Path(locator).parts
                if case.name in parts:
                    image = case.joinpath(*parts[parts.index(case.name)+1:])
            if image.is_file():
                refs.append(dict(id=task['task_id'], role=role, path=str(image.resolve()),
                                 sha256=sha(image), source_task=task, task_source=str(path.resolve()),
                                 reference_scope='evaluation reference; generator consumption unproven'))
    return refs


def discover(case, scope, root, providers=None):
    rows, missing = [], []
    kind = KINDS[scope]
    base = root / case.name / 'assets' / kind
    for task in task_rows(case, scope):
        ident = task['task_id']
        suffix = ident.split('_', 1)[1]
        folders = [base / ident, base / (case.name + '_' + suffix)]
        # Some object task IDs contain the full game ID; match only the exact suffix.
        marker = {'obj': '_obj_', 'scene': '_scene_', 'cg': '_cg_', 'audio': '_sfx_'}[scope]
        if marker in ident:
            tail = marker.lstrip('_') + ident.rsplit(marker, 1)[1]
            folders += [base / (case.name + '_' + tail), base / (case.name[:4] + '_' + tail)]
        candidates = set()
        for folder in folders:
            if not folder.is_dir():
                continue
            for name in FILES[scope]:
                candidates.update(folder.glob(name))
                candidates.update(folder.glob('*/' + name))
        found = 0
        for path in sorted(candidates):
            provider = path.parent.name if path.parent not in folders else 'shared'
            if providers and provider not in providers:
                continue
            if not path.is_file():
                continue
            found += 1
            rows.append(dict(asset_id=ident + '__' + provider, kind=kind, path=str(path.resolve()),
                             sha256=sha(path), task=task, provider=provider))
        if not found:
            missing.append(dict(task_id=ident, status='MISSING_OR_UNSUPPORTED_NATIVE_ARTIFACT',
                                searched=[str(p) for p in dict.fromkeys(folders)]))
    ids = [r['asset_id'] for r in rows]
    if len(ids) != len(set(ids)):
        raise ValueError('Ambiguous multiple deliveries for the same task/provider; use an explicit manifest')
    return rows, missing


def run_discovered(*, scope, games=None, providers=None, assets_root=None, output=None,
                   list_only=False, phase='full', metric_python=None, playwright_root=None, browser=None):
    root = Path(assets_root or os.environ.get('A3GAME_ASSET_INPUT_ROOT', BENCH / 'test_data/eval_data/asset')).resolve()
    requested = games.split(',') if games else []
    selected = {}
    for source in (BENCH / 'test_data/eval_data/init_game', BENCH / 'test_data/test_samples'):
        for case in sorted(source.glob('*')):
            if case.is_dir() and (not requested or any(case.name == g or case.name.split('_')[0] == g for g in requested)):
                selected.setdefault(case.name, case)
    unmatched = [g for g in requested if not any(n == g or n.split('_')[0] == g for n in selected)]
    if unmatched:
        raise ValueError('Unknown games: ' + ', '.join(unmatched))
    if not selected:
        raise ValueError('No source cases selected')
    batches = []
    for case in selected.values():
        rows, missing = discover(case, scope, root, providers.split(',') if providers else None)
        batches.append((case, rows, missing))
    if list_only:
        for case, rows, missing in batches:
            print(case.name, 'delivered=', len(rows), 'missing/unsupported=', len(missing))
            for row in rows:
                print(row['asset_id'], row['path'])
        return 0 if any(rows for _, rows, _ in batches) else 2
    out = validate_out(output or OUTPUTS / ('stage2_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f')))
    outcomes = []
    for case, rows, missing in batches:
        folder = out / case.name
        dump(folder / 'discovery.json', dict(case_dir=str(case), assets_root=str(root), missing=missing, assets=rows))
        if not rows:
            outcomes.append(dict(game=case.name, exit_code=2, reason='No supported native assets found'))
            continue
        all_refs = references(case)
        manifest = dict(case_dir=str(case.resolve()), assets=rows,
                        game_references=[r for r in all_refs if r['role'] in ('scene', 'character')],
                        playwright_root=str(playwright_root or os.environ.get('A3GAME_PLAYWRIGHT_ROOT') or os.environ.get('PLAYWRIGHT_ROOT', BENCH / '.tools/playwright-root')),
                        browser=browser or os.environ.get('A3GAME_PLAYWRIGHT_BROWSER_EXECUTABLE'))
        refs = {r['id']: r for r in all_refs}
        for row in rows:
            if row['task']['task_id'] in refs:
                row['input_references'] = [refs[row['task']['task_id']]]
        path = folder / 'input_manifest.json'
        if path.exists() and read(path) != manifest:
            raise ValueError('Discovered input changed; use a new output directory')
        dump(path, manifest)
        code = run_manifest(path, output=folder / 'metrics', phase=phase, metric_python=metric_python)
        outcomes.append(dict(game=case.name, exit_code=code, delivered=len(rows), missing=len(missing)))
    dump(out / 'summary.json', dict(protocol='stage2-directory-to-manifest.v1', results=outcomes,
                                   incomplete_discovery=any(missing for _, _, missing in batches)))
    print('Stage2 results:', out / 'summary.json')
    return 2 if any(r['exit_code'] for r in outcomes) or any(missing for _, _, missing in batches) else 0
