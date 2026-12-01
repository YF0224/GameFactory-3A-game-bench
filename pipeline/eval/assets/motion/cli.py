"""Unified Stage 2 adapter for the supplied motion evaluation protocol."""
from pathlib import Path
from . import pipeline
from .common import BENCH_ROOT, selected_tasks
from ..support.common import ASSETS, OUTPUTS, validate_out


def run(args, parser):
    if args.asset_manifest:
        parser.error('motion uses --motion-manifest (generation JSONL), not --asset-manifest')
    tasks = args.motion_tasks
    if tasks is None:
        cases = sorted((BENCH_ROOT / 'test_data/eval_data/init_game').glob('*/motion/motion_tasks.jsonl'))
        available = [task for path in cases for task in selected_tasks(path) if task.get('task_type') == 'humanoid']
    else:
        available = [t for t in selected_tasks(tasks) if t.get('task_type') == 'humanoid']
    games = args.games.split(',') if args.games else []
    selected = [t for t in available if not games or any(t['game_id'] == g or t['game_id'].split('_')[0] == g for g in games)]
    if not selected:
        parser.error('No matching humanoid motion tasks')
    if args.list:
        for task in selected:
            print(task['game_id'], task['task_id'], task.get('character', ''))
        return 0
    if not args.motion_config:
        parser.error('motion requires --motion-config; see pipeline/eval/assets/motion/runtime.example.json')
    # Local mode is read-only preflight; never silently invoke a paid judge.
    preflight = args.no_sol or args.asset_phase == 'local'
    output = args.asset_output or OUTPUTS / 'motion'
    if not preflight:
        output = validate_out(output)
    elif not Path(output).resolve().is_relative_to(OUTPUTS.resolve()):
        parser.error('motion output must be inside the asset evaluation output root')
    run_id = args.run_id if args.run_id != 'latest' else 'motion_v1'
    command = ['--config', str(args.motion_config), '--tasks', str(tasks),
               '--project-root', str(BENCH_ROOT), '--eval-root', str(output), '--run-id', run_id]
    command += ['--output-root', str(args.asset_root or ASSETS)]
    for manifest in args.motion_manifest or []:
        command += ['--manifest', str(manifest)]
    if args.models:
        for model in args.models.split(','):
            command += ['--model', model]
    if preflight:
        command += ['--preflight']
    if args.motion_require_retarget:
        command += ['--require-retarget']
    if args.motion_force:
        command += ['--force']
    # Use the current per-game catalogs when no explicit task file is supplied.
    codes = []
    for game in sorted({t['game_id'] for t in selected}):
        game_command = list(command)
        if tasks is None:
            index = game_command.index('--tasks') + 1
            game_command[index] = str(BENCH_ROOT / 'test_data/eval_data/init_game' / game / 'motion/motion_tasks.jsonl')
        codes.append(pipeline.main(game_command + ['--game-id', game]))
    return int(any(codes))
