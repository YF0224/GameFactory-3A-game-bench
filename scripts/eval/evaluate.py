#!/usr/bin/env python3
"""One-click evaluation: every metric of a stage in one run per delivery.

    python scripts/eval/evaluate.py --stage 1 --models sol --games 1-20 --engines godot,three_js
    python scripts/eval/evaluate.py --stage 1 --run-dir test_data/outputs/initial_game_gen/kimi_k3/G008_dock_beacon_cs/<run_id>
    python scripts/eval/evaluate.py --stage 1 --models sol --games 1 --list
    python scripts/eval/evaluate.py --stage 3 --models glm --games 8 --run-id <run_id>

Results: test_data/outputs/eval_result/{whitebox,refine}/<suite version>__judge-<judge model>/<model dir>/<GameID>/<run_id>/score.json
Stage 1 (whitebox) scores eight metrics (+ equal-weight total); stage 3 (refinement) scores
mechanic / gamefeel / vfx / import as S_c and Cov_c per dimension, no total.
Only deliveries that pass the delivery.json contract are evaluated (validated before preparation).
--static-only stops after the source-only judge (no planning, no engine).
"""
from __future__ import annotations

import argparse
import importlib
import os
import shlex
import sys
from pathlib import Path

from _common import common, parse_models, select_cases
from pipeline.eval.repair.retry import repair_step
from pipeline.eval.whitebox.core import pipeline, prepare, suites
from pipeline.eval.whitebox.core.delivery import validate
from pipeline.eval.whitebox.core.paths import read_json
from pipeline.eval.whitebox.core.llm import HarnessError
from pipeline.eval.model_config import EVALUATION_PLANNER_MODEL, CLI_JUDGE_MODEL

STAGE_SUITE = {'1': 'whitebox', '3': 'refinement'}
# Unity OnGUI menus only receive the in-engine input driver's keys with IMGUI forwarding
# (validated in the Playable re-test on Sol G005); harmless for non-OnGUI games.
os.environ.setdefault('GAMEFACTORY_UNITY_IMGUI_FORWARD', '1')
# UE background recording (like Unity's runInBackground): focus-gated games (e.g. pause on lost
# focus) keep running while the recording window is in the background. Validated on G060 (Sol, GLM).
os.environ.setdefault('A3GAME_UE_BACKGROUND_FOCUS', '1')
DEFAULT_JUDGE = CLI_JUDGE_MODEL

# Entry file per engine, used when auto-generating delivery.json from legacy run_meta.json
_ENTRY_GLOB = {
    'godot':    ('project.godot',),
    'unity3d':  ('*.unity', 'Assets/*.unity', 'Assets/**/*.unity'),
    'ue5':      ('*.uproject',),
    'three_js': ('index.html', 'index.js', 'src/index.js', 'src/main.js', 'main.js'),
}


def ensure_delivery(run_dir: Path) -> bool:
    """Generate delivery.json from run_meta.json if it is missing.

    Supports the legacy GameFactory run layout:
      <run_dir>/run_meta.json
      <run_dir>/pipeline/<game_id>_whitebox/   <- project sources

    Returns True if delivery.json exists (either already or just created).
    """
    delivery = run_dir / 'delivery.json'
    if delivery.exists():
        return True
    meta_path = run_dir / 'run_meta.json'
    if not meta_path.exists():
        return False
    try:
        meta = read_json(meta_path)
        game_id = meta.get('game_id', '')
        run_id = meta.get('run_id', run_dir.name)

        # Stage3 sibling run: schema = stage3.original_game_sibling_run.v1
        if meta.get('schema', '').startswith('stage3.'):
            project_root_str = meta.get('project_root', '')
            if not project_root_str:
                return False
            project_root = Path(project_root_str).resolve()
            if not project_root.is_dir():
                return False
            # Detect engine from project root
            if (project_root / 'ProjectSettings' / 'ProjectVersion.txt').is_file():
                engine = 'unity3d'
            elif any(project_root.glob('*.uproject')):
                engine = 'ue5'
            elif (project_root / 'project.godot').is_file():
                engine = 'godot'
            elif (project_root / 'index.html').is_file():
                engine = 'three_js'
            else:
                engine = ''
            entry = None
            for pattern in _ENTRY_GLOB.get(engine, ()):
                matches = sorted(project_root.glob(pattern))
                if matches:
                    entry = str(matches[0].relative_to(project_root))
                    break
            if entry is None:
                return False
            model_key = None
            for part in run_dir.parts:
                if part in common.MODEL_DIRS.values():
                    model_key = {v: k for k, v in common.MODEL_DIRS.items()}[part]
                    break
            if not model_key:
                model_key = 'sol'
            from datetime import datetime, timezone
            from pipeline.eval.whitebox.core.paths import DELIVERY_SCHEMA, write_json
            # Build source field from run_meta
            source_run_root = meta.get('original_project_root') or meta.get('source_run_root', '')
            if source_run_root:
                source_path = str(Path(source_run_root).resolve())
            else:
                source_path = str(run_dir)
            # rounds_used: count repair rounds from repair_status.json if available
            rounds_used = 0
            repair_status = run_dir / 'repair_status.json'
            if repair_status.is_file():
                try:
                    rs = read_json(repair_status)
                    rounds_used = rs.get('rounds_used', rs.get('repair_rounds', 0)) or 0
                except Exception:
                    rounds_used = 0
            write_json(delivery, {
                'schema': DELIVERY_SCHEMA,
                'stage': 'stage3',
                'model': model_key,
                'game_id': game_id,
                'run_id': run_id,
                'engine': engine,
                'project_root': str(project_root),
                'entry': entry,
                'created_at': datetime.now(timezone.utc).isoformat(),
                'source': {'path': source_path},
                'rounds_used': rounds_used,
                'generator': {'kind': 'stage3_sibling_shim', 'agent': model_key,
                              'original_schema': meta.get('schema')},
            })
            return True

        engine = meta.get('engine', '') or meta.get('stages', {}).get('whitebox', {}).get('engine', '')
        model_key = None
        # derive model key from path: .../initial_game_gen/<model_dir>/...
        for part in run_dir.parts:
            if part in common.MODEL_DIRS.values():
                model_key = {v: k for k, v in common.MODEL_DIRS.items()}[part]
                break
        if not model_key:
            model_key = 'sol'  # fallback slot

        # Locate project root: search the entire run_dir tree for a directory that
        # looks like a complete engine project. Prefer directories with definitive
        # project markers (ProjectSettings/, project.godot, *.uproject) and pick
        # the shallowest, then alphabetically first match.
        def _project_score(p: Path) -> tuple:
            """Lower is better: (depth, strong_markers_absent, name)."""
            depth = len(p.relative_to(run_dir).parts)
            # Strong markers: definitive single-file proof this is a project root
            strong = (
                (p / 'ProjectSettings' / 'ProjectVersion.txt').is_file()  # Unity
                or (p / 'project.godot').is_file()                        # Godot
                or any(p.glob('*.uproject'))                              # UE5
                or ((p / 'index.html').is_file() and (p / 'package.json').is_file())  # Three.js
            )
            return (depth, 0 if strong else 1, p.name)

        SKIP_DIRS = {'.git', '.godot', 'Library', 'Temp', 'obj', 'Logs',
                     'node_modules', 'dist', 'Intermediate', 'Saved',
                     'DerivedDataCache', 'Binaries', '__pycache__', 'eval', 'eval_result',
                     'model_calls', 'takes'}

        candidates = []
        for dirpath in run_dir.rglob('*'):
            if not dirpath.is_dir():
                continue
            if any(part in SKIP_DIRS for part in dirpath.relative_to(run_dir).parts):
                continue
            # Must have at least one strong project marker
            if (
                (dirpath / 'ProjectSettings' / 'ProjectVersion.txt').is_file()
                or (dirpath / 'project.godot').is_file()
                or any(dirpath.glob('*.uproject'))
                or ((dirpath / 'index.html').is_file() and (dirpath / 'package.json').is_file())
                or (dirpath / 'index.html').is_file()
                or (dirpath / 'index.js').is_file()
            ):
                candidates.append(dirpath)

        project_root = min(candidates, key=_project_score) if candidates else None
        if project_root is None:
            return False

        # Find entry file
        entry = None
        for pattern in _ENTRY_GLOB.get(engine, ()):
            matches = sorted(project_root.glob(pattern))
            if matches:
                entry = str(matches[0].relative_to(project_root))
                break
        if entry is None:
            return False

        from datetime import datetime, timezone
        from pipeline.eval.whitebox.core.paths import DELIVERY_SCHEMA, write_json
        write_json(delivery, {
            'schema': DELIVERY_SCHEMA,
            'stage': 'stage1',
            'model': model_key,
            'game_id': game_id,
            'run_id': run_id,
            'engine': engine,
            'project_root': str(project_root),
            'entry': entry,
            'created_at': datetime.now(timezone.utc).isoformat(),
            'generator': {'kind': 'legacy_shim', 'agent': model_key, 'framework_used': True,
                          'original_location': str(project_root)},
        })
        return True
    except Exception:  # noqa: BLE001
        return False


def ensure_standards(game_id: str, suite: str, judge: str) -> bool:
    """Reuse approved standards, or draft and automatically approve missing ones."""
    from pipeline.eval.whitebox.core import standards, suites
    try:
        criteria = suites.get(suite).build(game_id)
        folder = standards.bench_dir(suite, criteria['version'], game_id)
        if not (folder / 'approved.json').is_file():
            requirement = common.EVAL_DATA / game_id / 'general_requirement.txt'
            if not requirement.is_file():
                requirement = common.SAMPLES / game_id / 'general_requirement.txt'
            result = standards.draft(game_id, criteria['criteria'], suite=suite,
                                     criteria_version=criteria['version'], requirement=requirement,
                                     model=judge)
            if result['failed']:
                print(f"  standards draft failed for {game_id}: {result['failed']}")
                return False
            standards.approve(folder, reviewer='auto')
            print(f'  standards auto-approved for {game_id}')
        standards.load(suite, criteria['version'], game_id, criteria['criteria'])
        return True
    except Exception as exc:
        print(f'  standards unavailable for {game_id}: {exc}')
        return False


def deliveries(stage, models, cases, run_id):
    root = common.STAGE_OUTPUT_ROOTS[stage]
    for m in models:
        for case in cases:
            game = root / common.model_dir(m) / case
            run = game / run_id
            if run.exists():
                yield m, case, run.resolve()


def runtime_dependency_errors(engines) -> list[str]:
    """Check imports before spending model calls on a native evaluation."""
    packages = [('requests', 'requests'), ('PIL', 'Pillow'), ('numpy', 'numpy')]
    if 'unity3d' in engines:
        packages.append(('yaml', 'PyYAML'))
    errors = []
    for module, package in packages:
        try:
            importlib.import_module(module)
        except ImportError as exc:
            errors.append(f'{package}: {exc}')
    return errors


def _run_stage2(args, p) -> int:
    """Stage 2 asset evaluation dispatcher.

    Supported scopes:
      obj    — 3D object quality (geometry, style, input consistency)
      scene  — 3D scene quality
      cg     — Native CG video evidence (not runtime import verification)
      audio  — Native audio evidence (not runtime import verification)
      motion — Separate motion runner with external judge/retarget runtime

    Directory scopes and --asset-manifest use the same native-asset metric runner.

    Examples:
      python scripts/eval/evaluate.py --stage 2 --scope obj --games G001 --no-sol
      python scripts/eval/evaluate.py --stage 2 --scope cg --games G001
      python scripts/eval/evaluate.py --stage 2 --scope audio --games G001
    """
    if args.scope == 'motion':
        from pipeline.eval.assets.motion.cli import run
        return run(args, p)

    if args.asset_manifest:
        from pipeline.eval.assets.stage2 import run_manifest
        return run_manifest(args.asset_manifest, scope=args.scope,
                            output=args.asset_output, list_only=args.list,
                            phase='local' if args.no_sol else args.asset_phase, metric_python=args.asset_metric_python)

    if not args.scope:
        p.error('--stage 2 requires --scope: obj, scene, cg, audio, or motion')

    if args.scope in ('obj', 'scene', 'cg', 'audio'):
        from pipeline.eval.assets.support.discovery import run_discovered
        return run_discovered(scope=args.scope, games=args.games, providers=args.providers,
                              assets_root=args.asset_root, output=args.asset_output,
                              list_only=args.list, phase='local' if args.no_sol else args.asset_phase,
                              metric_python=args.asset_metric_python,
                              playwright_root=args.asset_playwright_root, browser=args.asset_browser)

    p.error(f'Unknown scope: {args.scope}')


def _update_score_reports(stage_root, stage):
    """A reporting failure must not restart paid evaluation or erase saved scores."""
    from scripts.eval.reports.scores import update
    if not Path(stage_root).is_dir():
        return True
    try:
        update(stage_root, stage)
    except Exception as exc:
        print(f'REPORT_ERROR stage {stage}: {type(exc).__name__}: {exc}', file=sys.stderr)
        return False
    return True


def _main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--stage', choices=('1', '2', '3', 'assets'), required=True,
                   help='1=whitebox, 2=asset eval, 3=refinement')
    p.add_argument('--scope', choices=('obj', 'scene', 'cg', 'audio', 'motion'),
                   help='stage 2 only: asset type to evaluate')
    p.add_argument('--models')
    p.add_argument('--games')
    p.add_argument('--engines')
    p.add_argument('--providers', help='stage 2: comma-separated providers e.g. meshy,tripo')
    p.add_argument('--asset-root', type=Path, help='stage 2: native asset root containing <game>/assets/<kind>')
    p.add_argument('--motion-config', type=Path, help='motion: external judge/retarget runtime JSON')
    p.add_argument('--motion-tasks', type=Path, help='motion: source task JSONL')
    p.add_argument('--motion-manifest', type=Path, action='append', help='motion: generation manifest JSONL (repeatable)')
    p.add_argument('--motion-require-retarget', action='store_true', help='motion: require fixed skeleton and retarget evidence')
    p.add_argument('--motion-force', action='store_true', help='motion: explicitly repeat evaluation instead of using valid cached results')
    p.add_argument('--asset-playwright-root', type=Path, help='stage 2: Playwright installation root')
    p.add_argument('--asset-browser', help='stage 2: Chromium executable')
    p.add_argument('--asset-manifest', type=Path,
                   help='stage 2: evaluate exactly these native assets with Qwen (diagnostic scores)')
    p.add_argument('--asset-output', type=Path, help='stage 2 manifest: fresh result directory')
    p.add_argument('--asset-phase', choices=('full', 'local', 'smoke'), default='full',
                   help='stage 2 manifest: full existing metrics (default), local metrics, or API smoke only')
    p.add_argument('--asset-metric-python', type=Path,
                   help='Python environment containing torch/pyiqa/trimesh for local asset metrics')
    p.add_argument('--no-sol', action='store_true', help='stage 2: local metrics only; skip all paid model judgments')
    p.add_argument('--run-id', default='latest', help="run directory name (default: 'latest')")
    p.add_argument('--run-dir', type=Path, nargs='+', help='evaluate exactly these delivery directories')
    p.add_argument('--planner', default=EVALUATION_PLANNER_MODEL)
    p.add_argument('--judge', default=DEFAULT_JUDGE,
                   help='judge (and frozen-standard) model; claude-* runs via Claude Code, gpt-* via Codex')
    p.add_argument('--static-only', action='store_true', help='stage 1: source-only static rows, no engine')
    p.add_argument('--plan-only', action='store_true',
                   help='also make (and validate) the take-1 plan, but record nothing; judge on source only')
    p.add_argument('--source-only', action='store_true',
                   help='judge every criterion on source evidence only (no plan / engine; 10%% tier at most)')
    p.add_argument('--metrics', help='stage 3 selected dimensions: mechanic,gamefeel')
    p.add_argument('--reuse-root', type=Path, help='historical eval root for source-bound plan reuse')
    p.add_argument('--replay-plans', action='store_true', help='record historical plans only; no planner calls')
    p.add_argument('--list', action='store_true', help='only list what would be evaluated')
    args = p.parse_args(argv)

    if args.stage in ('2', 'assets'):
        code = _run_stage2(args, p)
        preflight = args.scope == 'motion' and (args.no_sol or args.asset_phase == 'local')
        if not args.list and not preflight:
            from pipeline.eval.assets.support.common import OUTPUTS
            if not _update_score_reports(OUTPUTS, '2'):
                return code or 1
        return code
    stage, suite = ('whitebox' if args.stage == '1' else 'refinement'), STAGE_SUITE[args.stage]

    if args.run_dir:
        names = {v: k for k, v in common.MODEL_DIRS.items()}
        runs = [r.resolve() for r in args.run_dir]
        # Support both:
        # 1. Standard layout: <model_dir>/<GameID>/<run_id>  -> parents[1] is model_dir
        # 2. Direct game dir: <GameID>  -> fall back to 'sol' as default model slot
        todo = []
        for r in runs:
            model_candidate = names.get(r.parents[1].name, r.parents[1].name)
            if (r / 'delivery.json').is_file():
                try:
                    declared_model = read_json(r / 'delivery.json').get('model')
                except (OSError, ValueError, AttributeError):
                    declared_model = None  # Let delivery validation report the problem.
                if isinstance(declared_model, str) and declared_model in common.MODEL_DIRS:
                    model_candidate = declared_model
            if model_candidate not in common.MODEL_DIRS:
                model_candidate = 'sol'
            todo.append((model_candidate, r.parent.name, r))
    else:
        todo = list(deliveries(stage, parse_models(args.models, allow_anonymous=True), select_cases(args.games, args.engines), args.run_id))
    # One eval tree per (suite version, judge model): verdicts and frozen standards never mix judges.
    root = common.EVAL_ROOTS[stage] / f'{suites.get(suite).eval_version}__judge-{args.judge}'
    models = {'planner': args.planner, 'judge': args.judge}
    ready = []
    for model, case, run in todo:
        if not (run / 'delivery.json').exists():
            ensure_delivery(run)  # generate from run_meta.json for legacy layouts
        problems = validate(run)
        if not problems:
            case = read_json(run / 'delivery.json')['game_id']
        out = root / common.model_dir(model) / case / run.name
        if problems:
            print(f'SKIP {model} {case} {run.name}: {problems[0]}')
        elif args.list:
            print(f'TODO {model} {case} {run.name} -> {out}')
        else:
            if suite in ('stage3', 'refinement') and not args.static_only:
                from pipeline.eval.refinement.criteria import evaluation_criteria
                try:
                    frozen_path = out / 'input' / 'criteria.json'
                    evaluation_criteria(case, read_json(frozen_path) if frozen_path.is_file() else None)
                except (OSError, ValueError, KeyError) as exc:
                    p.exit(2, f'Refinement rubric unavailable; no model calls started: {exc}\n')
            # Reuse approved standards; automatically draft and approve missing ones.
            if not args.static_only:
                if not ensure_standards(case, suite, args.judge):
                    p.exit(2, f'No valid approved standards for {case}; evaluation was not started.\n')
            ready.append((model, case, run, out))
    if ready and not (args.static_only or args.plan_only or args.source_only):
        engines = {read_json(run / 'delivery.json')['engine'] for _, _, run, _ in ready}
        dependency_errors = runtime_dependency_errors(engines)
        if dependency_errors:
            install = shlex.join([sys.executable, '-m', 'pip', 'install', '-r',
                                  str(Path(__file__).resolve().parents[2] / 'requirements.txt')])
            p.exit(2, 'Runtime dependencies unavailable; no evaluation was started.\n'
                   + '\n'.join(dependency_errors) + f'\nPython: {sys.executable}\nInstall: {install}\n')
    if args.metrics:
        if suite not in ('stage3', 'refinement') or args.static_only or args.plan_only or args.source_only:
            p.error('--metrics requires a normal stage 3 runtime evaluation')
        from pipeline.eval.refinement import selected
        dims = tuple(args.metrics.split(','))
        if not dims or set(dims) - set(selected.ALLOWED):
            p.error('selected dimensions must be mechanic,gamefeel')
        failed = 0
        for model, case, run, out in ready:
            try:
                result = selected.run(run, out, models=models, dimensions=dims, reuse_root=args.reuse_root, replay_plans=args.replay_plans)
                print(model, case, {k: (v['S'], v['Cov']) for k, v in result['dimensions'].items()}, flush=True)
            except Exception as exc:
                failed += 1
                print(f'HARNESS_ERROR {model} {case}: {type(exc).__name__}: {exc}', flush=True)
            if not _update_score_reports(common.EVAL_ROOTS[stage], args.stage):
                failed += 1
        return 1 if failed else 0
    # Phase 1: prepare every delivery first, so a case's shared frozen standard
    # sees all of its models' sources regardless of evaluation order.
    for model, case, run, out in ready:
        repair_step(out, {}, 'prepare', lambda: prepare.prepare(run, out, models=models, suite=suite))
    failed = 0
    for model, case, run, out in ready:
        peers = [o for _, c, _, o in ready if c == case and o != out]
        try:
            result = pipeline.run(run, out, standards_root=root, peers=peers, models=models, suite=suite,
                                  stop_after=('plan_only' if args.plan_only else
                                              'source_only' if args.source_only else
                                              'static_judge' if args.static_only else None))
            if 'dimensions' in result:
                dims = ' '.join(f'{k}={d["S"]}(cov {d["Cov"]})' for k, d in result['dimensions'].items())
                print(f'DONE {model} {case} {dims} complete={result["complete"]}')
            else:
                print(f'DONE {model} {case} total={result["total"]} complete={result["complete"]}')
        except HarnessError as exc:
            failed += 1
            print(f'HARNESS_ERROR {model} {case}: {exc}', file=sys.stderr)
        except Exception as exc:
            failed += 1
            print(f'ERROR {model} {case}: {type(exc).__name__}: {exc}', file=sys.stderr)
        if not _update_score_reports(common.EVAL_ROOTS[stage], args.stage):
            failed += 1
    return 1 if failed else 0


def main(argv=None) -> int:
    # Bootstrap failures have no per-delivery directory yet. Keep their receipts
    # separately; retrying the CLI reuses existing validated plans/recordings.
    import runpy
    import time
    receipt_dir = Path(__file__).resolve().parents[2] / 'test_data/outputs/eval_result/_script_errors' / str(time.time_ns())
    first = True

    def invoke():
        nonlocal first
        if first:
            first = False
            return _main(argv)
        # A repaired entry script must be loaded again: its current Python frame
        # still contains the old code even after the file was patched on disk.
        return runpy.run_path(str(Path(__file__).resolve()), run_name='_eval_retry')['_main'](argv)

    return repair_step(receipt_dir, {}, 'evaluate.py', invoke)


if __name__ == '__main__':
    raise SystemExit(main())
