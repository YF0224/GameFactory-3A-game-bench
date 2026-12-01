#!/usr/bin/env python3
"""One-click generation queue: one agent session per (game, model).

    python scripts/eval/generate.py --stage 1 --models sol,glm --games 1-20 --engines godot,three_js
    python scripts/eval/generate.py --stage 3 --models glm --games 8 --parallel 2
    python scripts/eval/generate.py --stage 3 --models sol --games 8 --dry-run      # prepare + prompt only
    python scripts/eval/generate.py --stage 3 --models kimi --games 8 --manual       # prompts for a human-driven agent
    python scripts/eval/generate.py --stage 3 --models kimi --games 8 --run-id <run> --finalize --rounds 4

Stage 1: single round, frozen prompts/stage1_whitebox.md, output under
         test_data/outputs/initial_game_gen/<model dir>/<GameID>/<run_id>/.
Stage 3: up to 10 rounds resuming the SAME agent session, output under
         test_data/outputs/game_refine/<model dir>/<GameID>/<run_id>/.
Jobs run --parallel at a time (default 1). Re-running with --run-id continues an
existing job (next round of the same session); finished jobs are skipped.

Manual mode (no CLI): --manual prepares the job and writes every round's prompt
to <run>/.generation/manual/; after the rounds are done by hand in one agent
conversation, --finalize writes delivery.json (see README.md).
"""
from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

if __package__:
    from ._common import parse_models, select_cases
    from .gen import agents, stage1, stage3
else:
    from _common import parse_models, select_cases
    from gen import agents, stage1, stage3


def build_jobs(args):
    models = parse_models(args.models)
    if args.stage == '1':
        cases = select_cases(args.games, args.engines)
        return [(m, g, lambda m=m, g=g: (stage1.prepare_job(m, g, args.run_id), stage1)) for m in models for g in cases]
    queue = stage3_queue()
    selected = queue.specs(args, models)
    queue.freeze_queue(args, selected)
    return [(m, g, lambda m=m, g=g, cfg=cfg: (stage3.prepare_job(m, g, **cfg)[0], stage3))
            for m, g, cfg in selected]


def stage3_queue():
    if __package__:
        from .gen import stage3_queue as queue
    else:
        from gen import stage3_queue as queue
    return queue


def manual(job, module):
    """Write every round's prompt for a human-driven agent conversation; no agent call."""
    folder = job.control / 'manual'
    folder.mkdir(parents=True, exist_ok=True)
    if module is stage1:
        (folder / 'round_01_prompt.md').write_text(
            stage1.render(job.model, job.game_id, job.run_id, job.root), encoding='utf-8')
    else:
        ids, engine = job.notes['task_ids'], job.notes['source']['engine']
        (folder / 'round_01_prompt.md').write_text(
            stage3.first_prompt(job.game_id, job.root, engine, ids), encoding='utf-8')
        for n in range(2, job.max_rounds + 1):
            (folder / f'round_{n:02d}_prompt.md').write_text(
                stage3.next_prompt(job.game_id, engine, ids, n), encoding='utf-8')
    job.notes['manual'] = True
    job.status = 'manual'
    job.save()
    return f'MANUAL {job.model} {job.game_id} {job.run_id}: prompts in {folder}'


def finalize(job, module, rounds):
    """Close a manually driven job: verify the original and write delivery.json."""
    if module is stage1:
        from pipeline.eval.whitebox.core.delivery import validate
        problems = validate(job.root)
        if problems:
            return f'FAILED {job.model} {job.game_id} {job.run_id}: delivery.json {problems}'
    else:
        if not rounds or not 1 <= rounds <= job.max_rounds:
            return f'FAILED {job.model} {job.game_id}: --rounds must be 1..{job.max_rounds}'
        job.rounds = [{'round': n, 'manual': True} for n in range(1, rounds + 1)]
        job.session_id = job.session_id or 'manual'
        stage3.write_delivery(job)
    job.status = 'done'
    job.save()
    return f'DONE {job.model} {job.game_id} {job.run_id} (manual, finalized)'


def run_one(model, game, make, args):
    if args.finalize:
        module = stage1 if args.stage == '1' else stage3
        job, module = make()
        if job is None or job.status != 'manual':
            return f'FAILED {model} {game} {args.run_id}: no manual job to finalize'
        return finalize(job, module, args.rounds)
    job, module = make()
    if job.status == 'done':
        return f'SKIP {model} {game} {job.run_id}: already done'
    if args.manual:
        if job.rounds:
            return f'FAILED {model} {game} {job.run_id}: existing attempts cannot be converted to a manual budget'
        return manual(job, module)
    if job.status == 'manual':
        return f'SKIP {model} {game} {job.run_id}: manual job, finish it with --finalize'
    if job.status == 'failed' and not args.resume_failed:
        return f'FAILED {model} {game} {job.run_id}: {job.notes.get("error", "use --resume-failed to continue")}'
    # Preparation and prompt inspection do not require an installed provider CLI.
    agent, env = (None, {}) if args.dry_run else agents.for_model(model)
    if module is stage3:
        job = module.run_job(job, agent, env, dry_run=args.dry_run, resume_failed=args.resume_failed)
    else:
        job = module.run_job(job, agent, env, dry_run=args.dry_run)
    detail = job.notes.get('error', '')
    return f'{job.status.upper()} {model} {game} {job.run_id} rounds={len(job.rounds)} {detail}'.rstrip()


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--stage', choices=('1', '3'), required=True)
    p.add_argument('--models', help='comma list (default: all in config/models.json)')
    p.add_argument('--games', help="'1-20' or 'G001,G008' (default: all)")
    p.add_argument('--engines', help='stage 1 filter, e.g. godot,three_js,unity3d,ue5')
    p.add_argument('--parallel', type=int, default=1, help='agent sessions running at once (default 1)')
    p.add_argument('--run-id', help='continue / name a specific run (single model+game recommended)')
    p.add_argument('--dry-run', action='store_true', help='prepare job and write the round-1 prompt only')
    p.add_argument('--manual', action='store_true', help='prepare job and write all round prompts for manual use')
    p.add_argument('--finalize', action='store_true', help='finish a manual job (needs --run-id)')
    p.add_argument('--rounds', type=int, help='stage 3 --finalize: rounds actually used')
    p.add_argument('--manifest', type=Path, help='stage 3 generation batch manifest (bench.stage3-generation.v1)')
    p.add_argument('--inputs-root', type=Path, help='stage 3 per-game task directories')
    p.add_argument('--asset-root', type=Path, help='native asset root: <root>/<game>/assets/<kind>/<task>')
    p.add_argument('--output-root', type=Path, help='stage 3 output root')
    p.add_argument('--source-project', type=Path, help='stage 3 original project for one selected game')
    p.add_argument('--engine', help='engine of --source-project')
    p.add_argument('--entry', help='entry relative to --source-project')
    p.add_argument('--max-rounds', type=int, choices=range(1, 11), help='stage 3 cumulative attempt limit, at most 10')
    p.add_argument('--session-policy', choices=('resume', 'fresh'), help='stage 3: resume one session or start a new session each round')
    p.add_argument('--resume-failed', action='store_true', help='continue a failed stage 3 job without resetting its attempts')
    p.add_argument('--list', action='store_true', help='list selected jobs without copying projects or calling agents')
    args = p.parse_args(argv)
    if sum((args.dry_run, args.manual, args.finalize)) > 1:
        p.error('--dry-run, --manual and --finalize are mutually exclusive')
    if args.finalize and not args.run_id:
        p.error('--finalize needs --run-id of the manual job')
    if args.parallel < 1:
        p.error('--parallel must be positive')
    if args.stage != '3' and (args.manifest or args.inputs_root or args.asset_root or args.output_root
                             or args.source_project or args.engine or args.entry or args.max_rounds
                             or args.session_policy or args.resume_failed):
        p.error('refinement input, batch and recovery options require --stage 3')
    if args.source_project and not (args.engine and args.entry):
        p.error('--source-project requires --engine and --entry')
    if args.list:
        if args.stage == '3':
            selected = stage3_queue().specs(args, parse_models(args.models))
            print(json.dumps(stage3_queue().describe(selected), ensure_ascii=False, indent=2))
        else:
            print(json.dumps([{'model': m, 'game_id': g} for m, g, _ in build_jobs(args)], indent=2))
        return 0

    jobs = build_jobs(args)
    if not jobs:
        print('no jobs selected', file=sys.stderr)
        return 2
    if args.run_id and len(jobs) > 1 and not args.manifest:
        p.error('--run-id names one job; select a single model and game')
    print(f'queue: {len(jobs)} job(s), parallel={args.parallel}', flush=True)
    failed = 0
    if args.stage == '3':
        # Preserve the old matrix's serial model lanes. A provider failure stops
        # further games on that lane instead of spending the rest of the queue.
        lanes = {}
        for item in jobs:
            lanes.setdefault(item[0], []).append(item)

        def run_lane(items):
            for m, g, make in items:
                try:
                    line = run_one(m, g, make, args)
                    print(line, flush=True)
                    if line.startswith('FAILED'):
                        return 1
                except Exception as exc:
                    print(f'ERROR {m} {g}: {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
                    traceback.print_exc()
                    return 1
            return 0

        with ThreadPoolExecutor(max_workers=args.parallel) as pool:
            futures = [pool.submit(run_lane, items) for items in lanes.values()]
            failed = sum(f.result() for f in as_completed(futures))
        return 1 if failed else 0
    with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
        futures = {pool.submit(run_one, m, g, make, args): (m, g) for m, g, make in jobs}
        for f in as_completed(futures):
            m, g = futures[f]
            try:
                line = f.result()
                failed += line.startswith('FAILED')
                print(line, flush=True)
            except Exception as exc:
                failed += 1
                print(f'ERROR {m} {g}: {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
                traceback.print_exc()
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
