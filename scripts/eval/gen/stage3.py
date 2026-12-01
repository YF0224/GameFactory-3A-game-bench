"""Stage3 refine generation: one agent per (game, model), multi-round on one session.

Layout (run root = ``game_refine/<model dir>/<GameID>/<run_id>/``)::

    project/              working copy of the original Sol project (the agent edits only this)
    refine_tasks.json     this game's tasks only (mechanic / gamefeel / vfx / import)
    repair_status.json    written by the agent each round (completed / remaining tasks)
    repair_report.md      written by the agent (changes, playtest observations, blockers)
    delivery.json         written by us after the last round (stage3 contract)
    .generation/          job state, prompts and agent logs per round

The original Sol delivery is read-only; its digest is checked before and after
copying and again when the job finishes. Up to ``MAX_ROUNDS`` rounds share one
budget; a round counts even if it timed out. The job stops early once the agent
reports no actionable remaining task.
"""
from __future__ import annotations

import json
import hashlib
import re
import shutil
from datetime import datetime
from pathlib import Path

from . import runner
from .jobs import Job, now, locked, check_disk
from .paths import BENCH, FRAMEWORK, SETTING_OVERVIEW, model_dir, models, read_json, tree_digest, write_json, requirement_path

MAX_ROUNDS = 10
ROUND_TIMEOUT = 30 * 60
INPUTS = BENCH / 'test_data/eval_data/refinement/task'
IMPORT_DETAIL = BENCH / 'test_data/outputs/game_refine/repair_import_collect.json'
OUTPUT = BENCH / 'test_data/outputs/game_refine'
IGNORE = shutil.ignore_patterns('.git', 'Intermediate', 'DerivedDataCache', 'Library',
                                'Temp', 'obj', 'Logs', '.godot', 'node_modules', '.DS_Store')
ENGINES = {'ue5': 'ue5', 'ue': 'ue5', 'unreal': 'ue5', 'unity/tuanjie': 'unity3d', 'unity': 'unity3d',
           'tuanjie': 'unity3d', 'unity3d': 'unity3d', 'godot': 'godot', 'three_js': 'three_js'}


def games(inputs_root: Path | None = None) -> list[str]:
    root = Path(inputs_root or INPUTS)
    return sorted(p.name for p in root.iterdir() if p.is_dir() and p.name.startswith('G')) if root.is_dir() else []


def source_project(game_id: str, *, inputs_root: Path | None = None,
                   project: Path | None = None, engine: str | None = None, entry: str | None = None) -> dict:
    """Use the downloaded source declared in initgame.json or an explicit project."""
    folder = Path(inputs_root or INPUTS) / game_id
    if project is not None:
        chosen = {'project_root': str(Path(project).expanduser().resolve()),
                  'engine': engine, 'launch_entry': entry}
        origin = 'user_project'
    elif (folder / 'initgame.json').is_file():
        source = read_json(folder / 'initgame.json')
        if not isinstance(source, list) or len(source) != 1 or source[0].get('game_id') != game_id:
            raise ValueError(f'{game_id}: initgame.json must identify exactly one source game')
        chosen = source[0].get('selected_project')
        if not chosen:
            raise ValueError(f'{game_id}: initgame.json has no selected_project')
        origin = 'initgame.json'
    else:
        raise FileNotFoundError(f'{game_id}: missing source selection: {folder / "initgame.json"}')
    root = (BENCH / chosen['project_root']).resolve()
    if not root.is_dir():
        raise ValueError(f'{game_id}: original project missing at {root}')
    engine = ENGINES.get(str(chosen['engine']).lower())
    if not engine:
        raise ValueError(f'{game_id}: unknown engine {chosen["engine"]}')
    if project is not None:
        if not entry:
            raise ValueError('An explicit project requires engine and entry')
        launch = root / entry
        origin = 'user_project'
    else:
        launch = BENCH / chosen['launch_entry']
    entry = str(launch.resolve().relative_to(root))
    # Historical task indexes identify Unity by its version marker, not a scene.
    # Resolve the authored startup scene before writing a delivery for evaluation.
    if engine == 'unity3d' and entry == 'ProjectSettings/ProjectVersion.txt':
        settings = root / 'ProjectSettings/EditorBuildSettings.asset'
        enabled = re.findall(r'- enabled:\s*1\s*\n\s*path:\s*([^\n]+\.unity)\s*',
                             settings.read_text(encoding='utf-8')) if settings.is_file() else []
        scenes = [p.relative_to(root).as_posix() for p in sorted((root / 'Assets').rglob('*.unity'))]
        if enabled:
            entry = enabled[0].strip().strip('"\'')
        elif len(scenes) == 1:
            entry = scenes[0]
        else:
            raise ValueError(f'{game_id}: Unity source needs an explicit scene entry or enabled build scene')
    if not (root / entry).is_file():
        raise FileNotFoundError(f'{game_id}: entry does not exist: {root / entry}')
    return {'root': str(root), 'engine': engine, 'entry': entry, 'origin': origin, 'raw': chosen}


def task_document(game_id: str, *, inputs_root: Path | None = None, asset_root: Path | None = None) -> dict:
    folder = Path(inputs_root or INPUTS) / game_id
    details = {}
    if IMPORT_DETAIL.is_file():
        for line in IMPORT_DETAIL.read_text(encoding='utf-8').splitlines():
            if line.strip():
                row = json.loads(line)
                details[row.get('import_id')] = row
    repairs = read_json(folder / 'mechanic_gamefeel.json') + read_json(folder / 'vfx.json')
    imports = []
    for t in read_json(folder / 'import.json'):
        d = details.get(t['import_id'], {})
        asset = BENCH / t['asset_path'] if t.get('asset_path') else None
        if asset_root is not None:
            # Native asset layout shared with Stage 2: <root>/<game>/assets/<kind>/<task>.
            task_id = t.get('task_id')
            if not isinstance(task_id, str) or not task_id or Path(task_id).name != task_id or task_id in ('.', '..'):
                raise ValueError(f'Invalid asset task_id for {t.get("import_id")}')
            kind = str(t['asset_kind'])
            if Path(kind).name != kind or kind in ('', '.', '..'):
                raise ValueError('Invalid asset kind')
            asset = Path(asset_root).expanduser().resolve() / game_id / 'assets' / kind / task_id
        imports.append({'import_id': t['import_id'], 'asset_kind': t['asset_kind'], 'requirement': t,
                        'asset_path': str(asset) if asset else None,
                        'payload_status': 'READY' if asset and asset.exists() else 'MISSING_PAYLOAD',
                        'acceptance': {k: d.get(k) for k in ('import_goal', 'acceptance_criteria',
                                                             'runtime_evidence_required', 'trigger_contract',
                                                             'motion_contract', 'dependencies', 'replacement_guide')}})
    ids = ([r.get('selection_id') or r.get('gamefeel_id') for r in repairs] + [i['import_id'] for i in imports])
    if any(not isinstance(i, str) or not i for i in ids) or len(ids) != len(set(ids)):
        raise ValueError(f'{game_id}: task IDs must be nonempty and unique')
    requirement = requirement_path(game_id)
    return {'schema': 'stage3.refine-tasks.v2', 'game_id': game_id, 'task_ids': ids,
            'repairs': repairs, 'imports': imports,
            'original_requirements_text': requirement.read_text(encoding='utf-8')}


PROMPTS = Path(__file__).resolve().parents[1] / 'prompts'


def _render_prompt(filename: str, **values) -> str:
    """Render a generation template without formatting inserted values again."""
    return (PROMPTS / filename).read_text(encoding='utf-8').format_map(values)


def _ue_note(engine: str) -> str:
    if engine != 'ue5':
        return ''
    return _render_prompt('stage3_refine_engine_ue5.md')



def _status_contract(game_id: str, ids: list, n: int) -> str:
    example = {'game_id': game_id, 'round': n, 'completed_task_ids': [],
               'remaining_tasks': [{'task_id': 'actual_unfinished_task_id', 'actionable': True,
                                    'reason': 'Specific remaining change or external blocker'}]}
    return _render_prompt('stage3_refine_status.md',
                          MAX_ROUNDS=MAX_ROUNDS,
                          STATUS_EXAMPLE=json.dumps(example, ensure_ascii=False),
                          TASK_IDS=json.dumps(ids, ensure_ascii=False),
                          ROUND_MINUTES=ROUND_TIMEOUT // 60)


def first_prompt(game_id: str, workspace: Path, engine: str, ids: list) -> str:
    return _render_prompt('stage3_refine_first.md',
                          GAME_ID=game_id,
                          WORKSPACE=workspace,
                          ENGINE_NOTE=_ue_note(engine),
                          SETTING_OVERVIEW=SETTING_OVERVIEW,
                          MAX_ROUNDS=MAX_ROUNDS,
                          FRAMEWORK_ROOT=FRAMEWORK,
                          STATUS_CONTRACT=_status_contract(game_id, ids, 1))


def next_prompt(game_id: str, engine: str, ids: list, n: int) -> str:
    return _render_prompt('stage3_refine_next.md',
                          GAME_ID=game_id,
                          ROUND=n,
                          MAX_ROUNDS=MAX_ROUNDS,
                          SETTING_OVERVIEW=SETTING_OVERVIEW,
                          ENGINE_NOTE=_ue_note(engine),
                          STATUS_CONTRACT=_status_contract(game_id, ids, n))


def finished(workspace: Path, ids: list, *, round_number: int | None = None, game_id: str | None = None) -> bool:
    """Stop once the agent reports no actionable remaining task (malformed status -> keep going)."""
    path = workspace / 'repair_status.json'
    try:
        status = read_json(path)
        if game_id is not None and status.get('game_id') != game_id:
            return False
        if round_number is not None and status.get('round') != round_number:
            return False
        remaining = status.get('remaining_tasks') or []
        seen = list(status.get('completed_task_ids') or []) + [r['task_id'] for r in remaining]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return (all(isinstance(i, str) for i in seen) and sorted(seen) == sorted(ids)
            and all(type(r.get('actionable')) is bool and isinstance(r.get('reason'), str)
                    and bool(r['reason'].strip()) for r in remaining)
            and not any(r['actionable'] for r in remaining))


def prepare_job(model: str, game_id: str, run_id: str | None = None, *, inputs_root: Path | None = None,
                asset_root: Path | None = None, output_root: Path | None = None, project: Path | None = None,
                engine: str | None = None, entry: str | None = None, max_rounds: int = MAX_ROUNDS,
                session_policy: str = 'resume') -> tuple[Job, dict]:
    if type(max_rounds) is not int or not 1 <= max_rounds <= MAX_ROUNDS:
        raise ValueError('max_rounds must be 1..10')
    if session_policy not in ('resume', 'fresh'):
        raise ValueError('session_policy must be resume or fresh')
    source = source_project(game_id, inputs_root=inputs_root, project=project, engine=engine, entry=entry)
    run_id = run_id or f'{model}_refine_{datetime.now():%Y%m%d_%H%M%S}'
    for value in (game_id, run_id, model_dir(model)):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', value):
            raise ValueError(f'Invalid job identifier: {value}')
    root = Path(output_root or OUTPUT).expanduser().resolve() / model_dir(model) / game_id / run_id
    if (root == Path(source['root']) or root.is_relative_to(Path(source['root']))
            or Path(source['root']).is_relative_to(root)):
        raise ValueError('Generation output must be outside the original project')
    doc = task_document(game_id, inputs_root=inputs_root, asset_root=asset_root)
    doc_hash = hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    config_hash = provider_hash(model)
    job = Job(stage='stage3', model=model, game_id=game_id, run_id=run_id, run_root=str(root),
              max_rounds=max_rounds, notes={})
    with locked(job):
        existing = Job.load(root)
        if existing:
            if (existing.notes.get('task_sha256') != doc_hash or existing.max_rounds != max_rounds
                    or existing.notes.get('provider_sha256') != config_hash
                    or existing.notes.get('session_policy', 'resume') != session_policy
                    or any(existing.notes['source'][k] != source[k] for k in ('root', 'engine', 'entry'))):
                raise ValueError('Generation inputs/configuration changed; use a new run ID')
            verify_job(existing)
            return existing, source
        before = tree_digest(Path(source['root']), IGNORE)
        check_disk(root)
        # Keep a preparation receipt so an interrupted copy cannot become a valid job.
        receipt = job.control / 'preparing.json'
        if (root / 'project').exists():
            if not receipt.is_file() or read_json(receipt) != {'source': source, 'digest': before}:
                raise ValueError('Unowned/inconsistent partial project; choose another run ID')
            shutil.rmtree(root / 'project')
        write_json(receipt, {'source': source, 'digest': before})
        shutil.copytree(source['root'], root / 'project', ignore=IGNORE, symlinks=True)
        if (tree_digest(Path(source['root']), IGNORE) != before
                or tree_digest(root / 'project', IGNORE) != before):
            raise RuntimeError(f'{game_id}: original or candidate changed while copying')
        if any(p.is_symlink() for p in (root / 'project').rglob('*')):
            raise ValueError('Source project contains symlinks; materialize them before generation')
        write_json(root / 'refine_tasks.json', doc)
        job.notes = {'source': {**source, 'digest': before}, 'task_ids': doc['task_ids'],
                     'task_sha256': doc_hash, 'provider_sha256': config_hash,
                     'session_policy': session_policy, 'prepared_at': now()}
        job.save()
        receipt.unlink()
        return job, source


def verify_job(job: Job) -> None:
    source = job.notes['source']
    if tree_digest(Path(source['root']), IGNORE) != source['digest']:
        raise RuntimeError(f'{job.game_id}: original project changed during refine')
    doc = read_json(job.root / 'refine_tasks.json')
    digest = hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    if digest != job.notes['task_sha256']:
        raise ValueError('Frozen refinement tasks changed')
    if provider_hash(job.model) != job.notes['provider_sha256']:
        raise ValueError('Frozen generation provider configuration changed')
    if not (job.root / 'project' / source['entry']).is_file():
        raise FileNotFoundError('Candidate no longer contains the original entry')


def provider_hash(model: str) -> str:
    config = models()[model]
    notes = {p: hashlib.sha256((BENCH / p).read_bytes()).hexdigest() for p in config.get('notes', [])}
    return hashlib.sha256(json.dumps({'config': config, 'notes': notes}, sort_keys=True).encode()).hexdigest()


def write_delivery(job: Job) -> None:
    verify_job(job)
    source = job.notes['source']
    if tree_digest(Path(source['root']), IGNORE) != source['digest']:
        raise RuntimeError(f'{job.game_id}: original Sol project changed during refine')
    write_json(job.root / 'delivery.json', {
        'schema': 'bench.delivery.v1', 'stage': 'stage3', 'model': job.model, 'game_id': job.game_id,
        'run_id': job.run_id, 'engine': source['engine'], 'project_root': 'project', 'entry': source['entry'],
        'created_at': now(), 'generator': {'kind': 'bench_script', 'agent': job.model, 'framework_used': True},
        'source': {'path': source['root'], 'sha256_manifest': source['digest'], 'selected_by': source['origin']},
        'rounds_used': len(job.rounds), 'session_id': job.session_id})


def run_job(job: Job, agent, env: dict, dry_run: bool = False, resume_failed: bool = False) -> Job:
    ws, ids, engine = job.root, job.notes['task_ids'], job.notes['source']['engine']
    def initial():
        prompt = first_prompt(job.game_id, ws, engine, ids)
        if job.notes.get('session_policy') == 'fresh':
            prompt = prompt.replace('Subsequent rounds continue in the same session', 'Subsequent rounds use a new session and read handoff files')
        return f'At most {job.max_rounds} rounds in total, including used rounds; never reset the budget.\n' + prompt
    def followup(n):
        prompt = next_prompt(job.game_id, engine, ids, n)
        if job.notes.get('session_policy') == 'fresh':
            prompt = initial() + '\n\n' + prompt.replace(
                'continue this session', 'use a new session this round; first read prior reports and status and resume the existing project')
            prompt = prompt.replace('Subsequent rounds continue in the same session', 'Subsequent rounds use a new session and read handoff files')
        return prompt
    return runner.run(job, agent,
                      first_prompt=initial,
                      next_prompt=followup,
                      finished=lambda n: finished(ws, ids, round_number=n, game_id=job.game_id), cwd=ws, env=env,
                      round_timeout=ROUND_TIMEOUT, on_done=lambda: write_delivery(job), dry_run=dry_run,
                      before_round=lambda: verify_job(job), resume_failed=resume_failed,
                      session_policy=job.notes.get('session_policy', 'resume'))
