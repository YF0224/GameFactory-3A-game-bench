"""Stage 3 batch selection and frozen queue identity, using the shared generation jobs.

No model or engine is started here. The CLI drives selected jobs through stage3.run_job.
Paths in a manifest are relative to the manifest, not to an old benchmark checkout.
"""
from __future__ import annotations

import copy
import re
from pathlib import Path

from . import stage3
from .jobs import Job, locked
from .paths import models, read_json, write_json

SCHEMA = 'bench.stage3-generation.v1'


def select_games(available, selection):
    if not selection or selection == 'all':
        return sorted(available)
    wanted = set()
    for part in selection.split(','):
        part = part.strip()
        if re.fullmatch(r'\d+-\d+', part):
            lo, hi = map(int, part.split('-'))
            wanted.update(f'G{n:03d}' for n in range(lo, hi + 1))
        else:
            wanted.add(f'G{int(part):03d}' if part.isdigit() else part.upper()[:4])
    selected = sorted(g for g in available if g in wanted or g[:4] in wanted)
    missing = wanted - {g[:4] for g in selected} - set(selected)
    if missing:
        raise ValueError('No refinement inputs for: ' + ', '.join(sorted(missing)))
    return selected


def load_manifest(path):
    path = Path(path).expanduser().resolve()
    data = read_json(path)
    if data.get('schema') != SCHEMA:
        raise ValueError(f'Expected {SCHEMA}; historical batch receipts are not generation manifests')
    data = copy.deepcopy(data)
    configured = models()
    selected = data.get('models')
    if (not isinstance(selected, list) or not selected or len(selected) != len(set(selected))
            or any(m not in configured for m in selected)):
        raise ValueError('Manifest models must be unique aliases from config/models.json')
    games = data.get('games')
    if not isinstance(games, list) or not games:
        raise ValueError('Manifest needs games')
    seen = set()
    for game in games:
        gid = game.get('game_id', '')
        if not re.fullmatch(r'G\d{3}_[A-Za-z0-9_.-]+', gid) or gid in seen:
            raise ValueError('Manifest game IDs must be valid and unique')
        seen.add(gid)
        if game.get('project') and not (game.get('engine') and game.get('entry')):
            raise ValueError(f'{gid}: an explicit project needs engine and entry')
        for field in ('project',):
            if game.get(field):
                game[field] = str((path.parent / Path(game[field]).expanduser()).resolve())
    for field in ('inputs_root', 'asset_root', 'output_root'):
        if data.get(field):
            data[field] = str((path.parent / Path(data[field]).expanduser()).resolve())
    if not isinstance(data.get('run_id'), str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', data['run_id']):
        raise ValueError('Manifest needs a stable run_id to resume the same jobs')
    if type(data.get('max_rounds', 10)) is not int or not 1 <= data.get('max_rounds', 10) <= 10:
        raise ValueError('Manifest max_rounds must be 1..10')
    if data.get('session_policy', 'resume') not in ('resume', 'fresh'):
        raise ValueError('Manifest session_policy must be resume or fresh')
    return data


def specs(args, selected_models):
    """Return (model, game, preparation kwargs) without creating directories."""
    if args.manifest:
        data = load_manifest(args.manifest)
        selected_models = selected_models if args.models else data['models']
        if set(selected_models) - set(data['models']):
            raise ValueError('Requested models are outside the generation manifest')
        common = {key: data[key] for key in ('inputs_root', 'asset_root', 'output_root', 'max_rounds',
                                           'session_policy') if key in data}
        by_game = {g['game_id']: g for g in data['games']}
        games = select_games(by_game, args.games)
        run_id = args.run_id or data['run_id']
    else:
        common = {}
        by_game = {g: {} for g in stage3.games(args.inputs_root)}
        games = select_games(by_game, args.games)
        run_id = args.run_id
    for key in ('inputs_root', 'asset_root', 'output_root', 'max_rounds', 'session_policy'):
        value = getattr(args, key, None)
        if value is not None:
            common[key] = value
    out = []
    for model in selected_models:
        for gid in games:
            config = dict(common, run_id=run_id)
            config.update({k: by_game[gid][k] for k in ('project', 'engine', 'entry') if k in by_game[gid]})
            if args.source_project:
                if len(games) != 1:
                    raise ValueError('--source-project requires exactly one game')
                config.update(project=args.source_project, engine=args.engine, entry=args.entry)
            out.append((model, gid, config))
    return out


def freeze_queue(args, selected_specs):
    """Bind the effective selection before dispatch; input hashes are frozen by each job."""
    if not args.manifest or args.list or not selected_specs:
        return
    data = load_manifest(args.manifest)
    root = Path(selected_specs[0][2].get('output_root', stage3.OUTPUT))
    run_id = selected_specs[0][2]['run_id']
    control = root / '.queues' / run_id
    owner = Job('stage3_queue', '', '', run_id, str(control), 0)
    # Full manifest identity stays fixed even when resuming only a subset.
    binding = {'manifest': data, 'overrides': {
        k: str(getattr(args, k)) if isinstance(getattr(args, k), Path) else getattr(args, k)
        for k in ('inputs_root', 'asset_root', 'output_root', 'max_rounds', 'session_policy',
                  'run_id', 'source_project', 'engine', 'entry')}}
    with locked(owner):
        path = control / 'queue.json'
        if path.is_file() and read_json(path) != binding:
            raise ValueError('Queue configuration changed; use a new run_id')
        if not path.is_file():
            write_json(path, binding)


def describe(selected_specs):
    return [{'model': m, 'game_id': g, **{k: str(v) if isinstance(v, Path) else v for k, v in cfg.items()}}
            for m, g, cfg in selected_specs]
