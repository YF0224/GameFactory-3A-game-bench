"""Read-only task/receipt binding for native downloads and original asset runs."""
from __future__ import annotations
import json
import hashlib
from pathlib import Path
from typing import Any

KINDS = {'3d_object': ('3D_object', 'object_tasks.jsonl', ('*.glb', '*.gltf')),
         '3d_scene': ('3D_scene', 'scene_tasks.jsonl', ('*.glb', '*.gltf')),
         'audio': ('audio', 'audio_tasks.jsonl', ('*.wav', '*.mp3', '*.flac', '*.ogg')),
         'cg_video': ('cg_video', 'cg_tasks.jsonl', ('*.mp4', '*.webm', '*.mov')),
         'tpose': ('tpose', 'tpose_tasks.jsonl', ('*.png', '*.jpg')),
         'motion': ('motion', 'motion_tasks.jsonl', ('*.bvh', '*.fbx', '*.glb'))}
EXCLUDED = {'eval', 'import', 'repair', 'node_modules', '.git', 'Library', '.godot'}


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else {}
    except (ValueError, OSError):
        return {}


def task_rows(workspace: Path, cases: list[str], kinds: list[str]) -> list[dict]:
    """Frozen priority tasks supersede their canonical asset-name aliases, not other tasks."""
    manifest = workspace/'GameFactory-3A/eval/rubric_design/asset_per_task_manifest.jsonl'
    priority = [json.loads(l) for l in manifest.read_text().splitlines() if l.strip()] if manifest.is_file() else []
    rows = []
    for game in cases:
        for kind in kinds:
            if kind not in KINDS:
                continue
            directory, filename, _ = KINDS[kind]
            path = workspace/'test_data/test_samples'/game/directory/filename
            preferred = [r for r in priority if r['game_id'] == game and r['asset_type'] == kind]
            names = set(); ids = set()
            for entry in preferred:
                rubric = read_json(workspace/entry['rubric_path'])
                task = rubric.get('task_input', {})
                names.add(task.get('asset_name')); ids.add(entry['task_id'])
                rows.append(dict(entry, task=task, task_source=rubric.get('sources', {}).get('priority_task'),
                                 canonical_task_path=str(path)))
            if path.is_file():
                for line_no, line in enumerate(path.read_text().splitlines(), 1):
                    if not line.strip(): continue
                    task = json.loads(line)
                    if task['task_id'] in ids or (task.get('asset_name') and task['asset_name'] in names): continue
                    rows.append(dict(game_id=game, asset_type=kind, task_id=task['task_id'], task=task,
                                     task_source={'path':str(path.relative_to(workspace)), 'start_line':line_no, 'end_line':line_no},
                                     canonical_task_path=str(path)))
    return rows


def run_locations(outputs: Path, game: str) -> tuple[list[dict], list[dict]]:
    """No recursive project scan and no promotion of gameplay/repair copies to assets."""
    bases = [{'path': outputs/game, 'generation_model':None, 'generation_run':'native_download'}]
    runs = []
    containers = [outputs/'initial_game_gen', outputs]
    seen = set()
    for container in containers:
        if not container.is_dir(): continue
        for model in sorted(container.iterdir()):
            if not model.is_dir() or model.name.startswith(('_', '.')) or model.name in EXCLUDED | {'repair_game_gen','initial_game_gen'}: continue
            case = model/game
            if not case.is_dir(): continue
            for run in sorted(case.iterdir()):
                if not run.is_dir() or run.is_symlink() or run.name in EXCLUDED or run.resolve() in seen: continue
                seen.add(run.resolve())
                entry = dict(path=run, generation_model=model.name, generation_run=run.name)
                bases.append(entry); runs.append(dict(path=str(run), generation_model=model.name,
                    generation_run=run.name, has_asset_directory=(run/'assets').is_dir()))
    # Traditional per-case run layout, with exact run isolation.
    case = outputs/game
    for run in sorted(case.iterdir()) if case.is_dir() else []:
        if run.is_dir() and not run.is_symlink() and run.name not in EXCLUDED | {'assets'} and (run/'assets').is_dir():
            bases.append(dict(path=run, generation_model=None, generation_run=run.name))
    return bases, runs


def candidates(base: Path, kind: str, task_id: str) -> list[dict[str, Any]]:
    if kind not in KINDS: return []
    directory = base/'assets'/kind/task_id
    if not directory.is_dir(): return []
    files = sorted({p for pattern in KINDS[kind][2] for p in directory.rglob(pattern)
                    if p.is_file() and not (set(p.relative_to(directory).parts[:-1]) & EXCLUDED)})
    rows = []
    for path in files:
        metadata_path = path.parent/'meta.json'
        if not metadata_path.is_file(): metadata_path = directory/'meta.json'
        metadata = read_json(metadata_path)
        linked = metadata.get('task_id_input', metadata.get('task_id'))
        # Remote task IDs are allowed only with an explicit task_id_input binding.
        errors = []
        if not path.resolve().is_relative_to(directory.resolve()) or path.is_symlink():errors.append('artifact_path_escape')
        artifact_hash=hashlib.sha256(path.read_bytes()).hexdigest()
        expected=metadata.get('artifact_sha256')
        if expected:
            if artifact_hash!=expected:errors.append('receipt_hash_mismatch')
        if linked is not None and str(linked) != task_id: errors.append('receipt_task_mismatch')
        if metadata.get('game_id') not in {None, base.name} and base.parent.name != metadata.get('game_id'):
            # Run bases have game as parent; native bases use game as basename.
            errors.append('receipt_game_mismatch')
        call = metadata.get('model_call') or {}
        request = metadata.get('request') or {}
        provider = metadata.get('provider') or call.get('provider')
        model = call.get('model') or metadata.get('source_model') or metadata.get('model') or request.get('model')
        rows.append(dict(artifact=str(path.resolve()),artifact_sha256=artifact_hash,artifact_bytes=path.stat().st_size,artifact_format=path.suffix.lower(),relative_run_path=str(path.relative_to(base)), metadata_path=str(metadata_path.resolve()),
            provider=provider or 'UNKNOWN', asset_model=model, variant=str(path.relative_to(directory).with_suffix('')).replace('/', '__'),
            delivered=True, provenance_status='PROVENANCE_REVIEW' if errors or not (provider or model) else 'RECORDED_RECEIPT',
            binding_errors=errors))
    return rows


def inventory(workspace: Path, outputs: Path, cases: list[str], kinds: list[str]) -> dict:
    tasks = task_rows(workspace, cases, kinds); rows = []; runs = []
    for game in cases:
        bases, generation_runs = run_locations(outputs, game); runs.extend(generation_runs)
        for task in [t for t in tasks if t['game_id'] == game]:
            found = []
            for base in bases:
                for candidate in candidates(base['path'], task['asset_type'], task['task_id']):
                    found.append(dict(task, **candidate, generation_model=base['generation_model'], generation_run=base['generation_run']))
            if not found:
                found = [dict(task, artifact=None, metadata_path=None, provider='UNKNOWN', asset_model=None,
                              variant='missing', delivered=False, generation_model=None, generation_run=None,
                              provenance_status='PROVENANCE_REVIEW', binding_errors=[])]
            rows.extend(found)
    return dict(schema_version='native-asset-inventory.v1', cases=cases, kinds=kinds,
                selection_rule='all original candidates; stable path order; no score-based selection',
                generation_runs=runs, tasks=tasks, assets=rows)
