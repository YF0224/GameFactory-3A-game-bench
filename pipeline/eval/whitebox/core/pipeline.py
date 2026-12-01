"""Stage1 evaluation of one delivery: every metric in a single run.

    prepare -> static judge -> approved benchmark standards (frozen ahead of time, model-independent)
    -> take 1..MAX_TAKES: plan -> native record -> evidence (union of takes) -> evidence judge
    -> score

Take 1 plans every runtime criterion. A later take re-plans only criteria that
still have no runtime evidence (tiered credit <= 10% without an observed bug,
binary UNVERIFIED), with the earlier plans and judge reasons as feedback, and
re-judges only those criteria on the union of all takes. It stops after
MAX_TAKES takes, or as soon as a take resolves nothing new. The same take limit
applies to every model. Each criterion's final verdict is its latest judgment.

Each step persists its result and is skipped when that result already exists,
so an interrupted run resumes from its last finished step without repeating
model calls or recordings. A tool failure (``HarnessError``) stops the run and
is written to ``status.json``; it is never turned into a product score.
Rows without a verdict leave their metric unscored (``None``), never zero.
"""
from __future__ import annotations

from pipeline.eval.repair.retry import repair_step, repair_run

import json
import os
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from . import budgets, prepare, standards
from .llm import HarnessError
from ...model_config import EVALUATION_PLANNER_MODEL, JUDGE_MODEL
from . import suites
from .paths import read_json, write_json
from ..plan import plan  # used at module level in function signatures
from ..plan import playable_rules  # top-level: score() uses playable_rules.IDS
from ..evidence import evidence
from ..judge import judge
from ..record import record

from ...refinement import runtime as refinement_runtime
from ...refinement import scoring as refinement_scoring
from ...refinement import finalize as refinement_finalize
from ...refinement import media as refinement_media
from ...refinement.runtime import BATCH, BATCH_MAX_TAKES

VERSION = 'whitebox-pipeline.v1'
STEPS = ('prepare', 'static_judge', 'standards', 'plan_tN', 'record_tN', 'evidence_tN', 'evidence_judge_tN', 'score')
DEFAULT_MODELS = {'planner': EVALUATION_PLANNER_MODEL, 'judge': JUDGE_MODEL}
REPAIR_ENABLED = os.environ.get('A3GAME_AUTO_REPAIR', '1') != '0'


def _try_repair(out: Path, error_msg: str, manifest: dict) -> dict | None:
    """Try to repair a HARNESS_ERROR automatically.

    Strategy (in order):
    1. Static repair scripts: modules in pipeline.eval.repair that declare
       ERROR_PATTERNS and apply().  Fast, deterministic, no model calls.
    2. LLM repair fallback: launch_repair.attempt() with the eval-repair skill,
       which calls an agent (Codex CLI) to diagnose the failure and patch either
       the runtime project copy (compile / import / startup problems) or the
       evaluation tool chain itself (adapter bugs, record logic, etc.).

    Returns the repair result dict with ok=True when a repair succeeded and a
    retry is safe; None when nothing could fix it.  Never raises.
    """
    if not REPAIR_ENABLED:
        return None

    import importlib
    import json as _json

    repair_log = out / 'repair_log.jsonl'

    def _log(entry: dict) -> None:
        try:
            with repair_log.open('a', encoding='utf-8') as f:
                f.write(_json.dumps(entry, ensure_ascii=False) + '\n')
        except Exception:  # noqa: BLE001
            pass

    # --- 1. Static repair scripts ---
    try:
        from pipeline.eval.repair import modules
        for key in modules():
            try:
                mod = importlib.import_module(f'pipeline.eval.repair.{key}')
            except Exception:  # noqa: BLE001
                continue
            patterns = getattr(mod, 'ERROR_PATTERNS', [])
            if not any(p in error_msg for p in patterns):
                continue
            engines = getattr(mod, 'ENGINES', ['*'])
            engine = manifest.get('engine', '')
            if '*' not in engines and engine not in engines:
                continue
            try:
                result = mod.apply(out, manifest=manifest, error=error_msg)
                _log({'stage': 'static', 'script': key, 'error': error_msg[:200], 'result': result})
                if result.get('ok'):
                    return result
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        pass

    # --- 2. LLM repair fallback ---
    # Determine which take is in-flight from status.json so the repair gets the
    # right log files.
    take_record: Path | None = None
    try:
        status = _json.loads((out / 'status.json').read_text(encoding='utf-8'))
        step = status.get('step', '')
        if step.startswith('record_t') and step[8:].isdigit():
            take_num = int(step[8:])
            take_record = out / 'takes' / str(take_num) / 'record'
    except Exception:  # noqa: BLE001
        pass
    if take_record is None:
        # Fall back to the highest take directory that exists
        takes_dir = out / 'takes'
        if takes_dir.is_dir():
            nums = [int(d.name) for d in takes_dir.iterdir() if d.name.isdigit()]
            if nums:
                take_record = out / 'takes' / str(max(nums)) / 'record'
    if take_record is None:
        take_record = out / 'takes' / '1' / 'record'

    try:
        from pipeline.eval.repair import launch_repair
        # Count prior LLM attempts to avoid infinite loops
        summary_path = out / 'runtime' / 'launch_repair' / 'summary.json'
        prior_attempts = 0
        if summary_path.is_file():
            try:
                s = _json.loads(summary_path.read_text(encoding='utf-8'))
                prior_attempts = len(s.get('attempts', []))
            except Exception:  # noqa: BLE001
                pass
        repair_root = out / 'runtime' / 'launch_repair'
        if repair_root.is_dir():
            prior_attempts = max(prior_attempts, sum(p.is_dir() and p.name.isdigit() for p in repair_root.iterdir()))
        max_llm_repairs = int(os.environ.get('A3GAME_LAUNCH_REPAIRS', '2'))
        if prior_attempts >= max_llm_repairs:
            _log({'stage': 'llm', 'skipped': f'max repairs reached ({prior_attempts})', 'error': error_msg[:200]})
            return None

        if not launch_repair.ENABLED:
            return None
        tool_root = manifest.get('_repair_workdir')
        receipt = launch_repair.attempt(out, manifest, error_msg, take_record,
                                        workdir=Path(tool_root) if tool_root else None)
        _log({'stage': 'llm', 'error': error_msg[:200], 'accepted': receipt.get('accepted'),
              'problems': receipt.get('problems', [])[:3]})
        if receipt.get('accepted'):
            return {'ok': True, 'action': 'llm_repair', 'detail': str(summary_path),
                    'reload_files': [str(Path(tool_root) / c['file']) for c in receipt.get('changed_files', [])
                                     if tool_root and c['file'].endswith('.py')]}
    except Exception as exc:  # noqa: BLE001
        _log({'stage': 'llm', 'error': error_msg[:200], 'repair_error': repr(exc)})

    return None


PROJECT_BUDGET_S = float(os.environ.get('A3GAME_PROJECT_BUDGET_S', 3600))


def _status(out: Path, step: str, state: str, **extra) -> None:
    write_json(out / 'status.json', {'version': VERSION, 'step': step, 'state': state,
                                     'updated_at': datetime.now(timezone.utc).isoformat(), **extra})


def _failure_status(out: Path, step: str, state: str, **extra) -> None:
    """Failure reporting must not replace the exception being repaired."""
    try:
        _status(out, step, state, **extra)
    except Exception as exc:
        print(f'Cannot save failure status for {out}: {exc}', file=sys.stderr)


def final_verdicts(out: Path, upto: int = plan.MAX_TAKES) -> dict:
    """Latest judgment of every criterion: static, then evidence takes 1..upto in order."""
    verdicts = {}
    found = sorted(int(p.stem.rsplit('_t', 1)[1]) for p in out.glob('verdicts_evidence_t[0-9]*.json')
                   if p.stem.rsplit('_t', 1)[1].isdigit())
    # For stage1 upto is the ceiling; for refinement BATCH_MAX_TAKES may extend it.
    _take_limit = max(upto, BATCH_MAX_TAKES)
    names = (['verdicts_static.json', 'verdicts_evidence_t0.json']
             + [f'verdicts_evidence_t{k}.json' for k in found if 0 < k <= _take_limit])
    # texture_src/: texture re-judged against the original asset render (overrides the take verdicts)
    # verdicts_evidence_lean.json: mechanic / gamefeel re-judged on the same evidence under the lean
    # rubric; texture_src/: texture against the original-asset render. Both override the take verdicts.
    for name in names + ['verdicts_playable_rules.json', 'verdicts_evidence_lean.json',
                         'texture_src/verdicts_evidence_tex.json']:
        if (out / name).is_file():
            verdicts.update(read_json(out / name))
    return verdicts


def unresolved(rows: list[dict], verdicts: dict, metrics: dict) -> list[str]:
    """Runtime criteria never observed at runtime (source tier at most, no observed product bug)."""
    ids = []
    for r in rows:
        if r['mode'] == 'static' or r['id'] not in verdicts:
            continue
        v, metric = verdicts[r['id']], metrics[r['metric']]
        if metric.FORMAT == 'binary':
            if v['status'] == 'UNVERIFIED':
                ids.append(r['id'])
            continue
        if v['basic_function']['status'] == 'BUG' or v['result_outcome']['status'] == 'CONTRADICTED':
            continue                          # a product problem was observed; another take cannot change it
        try:
            c = metric.credit(r, v)             # binary: None = UNVERIFIED (another take may decide it)
            low = c is None or c <= 0.1
        except ValueError:
            low = True
        if low:
            ids.append(r['id'])
    return ids


def _feedback(out: Path, take: int, ids: list[str], verdicts: dict) -> dict:
    earlier = []
    for k in range(1, take):
        folder = plan.take_dir(out, k)
        if not (folder / 'plan.json').is_file():      # a take whose plan was never accepted (recorded as failed)
            continue
        p = read_json(folder / 'plan.json')
        earlier.append({'take': k, 'summary': p['summary'],
                        'probes': [{'id': x['id'], 'purpose': x['purpose'], 'criterion_ids': x['criterion_ids']}
                                   for x in p['probes']]})
    reasons = {}
    for i in ids:
        v = verdicts.get(i, {})
        reasons[i] = (v.get('reason') or ' | '.join(v[part]['reason'] for part in ('basic_function', 'result_outcome')
                                                    if part in v))[:400]
    fb = {'earlier_plans': earlier, 'judge_reasons': reasons}
    tele = game_telemetry(out, take)
    if tele:
        fb['game_log_from_earlier_takes'] = tele
    sig = signal_results(out, take, ids)
    if sig:
        fb['trigger_signals'] = sig
    return fb


TELEMETRY_CHARS = int(os.environ.get('A3GAME_TELEMETRY_CHARS', 14000))
SEED_PLANS = os.environ.get('A3GAME_SEED_PLANS') == '1'
SEED_CHARS = int(os.environ.get('A3GAME_SEED_CHARS', 30000))


def seed_run(out: Path) -> Path | None:
    """The most recent earlier eval dir of the same game (same model folder) that has planned takes."""
    cands = [d for d in Path(out).parent.iterdir() if d.is_dir() and d.resolve() != Path(out).resolve()
             and ('_refine_eval_' in d.name or '_opus_plan_' in d.name) and any(d.glob('takes/*/plan.json'))
             and any(d.glob('verdicts_evidence_t[0-9]*.json'))]          # real evaluation runs, not test copies
    return max(cands, key=lambda d: max(p.stat().st_mtime for p in d.glob('takes/*/plan.json'))) if cands else None


def seed_feedback(out: Path, ids: list) -> dict | None:
    """Previous run's plans for these checks, the outcome of each, its game log and Direct Trigger calls, so the
    planner repairs earlier plans instead of starting blind (A3GAME_SEED_PLANS=1). Data only."""
    if not SEED_PLANS:
        return None
    src = seed_run(out)
    if src is None:
        return None
    want = set(ids)
    probes, outcomes = [], {}
    takes = sorted(int(p.parent.name) for p in src.glob('takes/*/plan.json') if p.parent.name.isdigit())
    for k in takes:
        p = read_json(src / 'takes' / str(k) / 'plan.json')
        for pr in p.get('probes', []):
            if want & set(pr.get('criterion_ids', [])):
                probes.append({'take': k, 'id': pr['id'], 'criterion_ids': [c for c in pr['criterion_ids'] if c in want],
                               'purpose': pr.get('purpose'), 'steps': pr.get('steps')})
        if p.get('state_entry'):
            se = p['state_entry']
            if want & set(se.get('applies_to') or []):
                probes.append({'take': k, 'direct_or_state_entry_calls': se.get('calls'),
                               'applies_to': [c for c in se.get('applies_to') or [] if c in want]})
    verdicts = {}
    for f in sorted(src.glob('verdicts_evidence_[td]*.json')):
        try:
            verdicts.update({i: v for i, v in read_json(f).items() if i in want})
        except (OSError, ValueError):
            pass
    for i, v in verdicts.items():
        if isinstance(v, dict) and 'basic_function' in v:
            outcomes[i] = {'basic': v['basic_function'].get('status'), 'result': v['result_outcome'].get('status'),
                           'reason': (v['result_outcome'].get('reason') or v['basic_function'].get('reason') or '')[:300]}
    tele = game_telemetry(src, (max(takes) + 1) if takes else 1)
    seed = {'run': src.name, 'probes': probes, 'outcomes': outcomes, 'game_log': tele}
    text = json.dumps(seed, ensure_ascii=False)
    while len(text) > SEED_CHARS and seed['game_log']:
        seed['game_log'] = seed['game_log'][:-1]                # oldest takes' logs go first
        text = json.dumps(seed, ensure_ascii=False)
    while len(text) > SEED_CHARS and len(seed['probes']) > 1:
        seed['probes'] = seed['probes'][-max(1, len(seed['probes']) * 2 // 3):]   # keep the latest plans
        text = json.dumps(seed, ensure_ascii=False)
    return seed


def game_telemetry(out: Path, take: int) -> list:
    """What the game itself logged in the last earlier takes (event_trace.jsonl): repeated lines collapsed with a
    count and first / last time, newest take first, so a retry plan can correct its route / aim from real positions,
    focus, traces and state changes instead of only the judge's verdict."""
    result, budget = [], TELEMETRY_CHARS
    for k in range(take - 1, 0, -1):
        f = plan.take_dir(out, k) / 'record' / 'event_trace.jsonl'
        if not f.is_file() or budget <= 0:
            continue
        groups = {}
        for line in f.read_text(errors='replace').splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            msg = str(e.get('message', ''))[:220]
            key = ' '.join(w for w in msg.split() if not any(ch.isdigit() for ch in w))[:90] or msg[:90]
            g = groups.setdefault(key, {'n': 0, 'first_ms': e.get('t_ms'), 'rows': []})
            g['n'] += 1
            g['rows'].append((e.get('t_ms') or 0, msg))
        lines = []
        for g in sorted(groups.values(), key=lambda g: g['first_ms'] or 0):
            rows = g['rows']
            if len(rows) <= 15:            # rare lines (traces, interactions, state changes): every one, with time
                lines += [f"t={round(t)}ms {m}"[:400] for t, m in rows]
            else:                          # frequent lines (pose / view ticks): first, 5 samples, last
                idx = sorted({0, len(rows) - 1, *[round(i * (len(rows) - 1) / 6) for i in range(1, 6)]})
                lines.append(f"[{len(rows)} lines like this, sampled]")
                lines += [f"t={round(rows[i][0])}ms {rows[i][1]}"[:400] for i in idx]
        text = '\n'.join(lines)
        if len(text) > budget:
            text = text[:budget] + '\n...(truncated)'
        budget -= len(text)
        result.append({'take': k, 'game_log': text})
    return result


def signal_results(out: Path, take: int, ids: list) -> dict:
    """Per check: the trigger log signal the planner declared and whether the game printed it in each take."""
    res = {}
    for k in range(1, take):
        f = plan.take_dir(out, k) / 'trigger_signals.json'
        if not f.is_file():
            continue
        for i, r in read_json(f).get('signals', {}).items():
            if i in ids:
                res.setdefault(i, []).append({'take': k, **r})
    return res


def check_trigger_signals(out: Path, take: int) -> dict:
    """After a take: which declared trigger log lines the game actually printed (no model call)."""
    folder = plan.take_dir(out, take)
    p = read_json(folder / 'plan.json') if (folder / 'plan.json').is_file() else {}
    ev = folder / 'record' / 'event_trace.jsonl'
    text = ev.read_text(errors='replace') if ev.is_file() else ''
    lines = text.splitlines()
    signals = {}
    for sgl in p.get('trigger_signals', []) or []:
        sub = (sgl.get('log_substring') or '').strip()
        if not sub:
            continue
        hits = [l for l in lines if sub in l]
        for cid in sgl.get('criterion_ids') or []:
            signals[cid] = {'log_substring': sub, 'seen': bool(hits), 'times_seen': len(hits),
                            'first': json.loads(hits[0]).get('t_ms') if hits else None}
    result = {'take': take, 'signals': signals, 'seen': sorted(i for i, r in signals.items() if r['seen'])}
    write_json(folder / 'trigger_signals.json', result)
    return result


def score(out: Path, provisional: bool = False) -> dict:
    rows = read_json(out / 'input' / 'criteria.json')['criteria']
    verdicts = final_verdicts(out)
    manifest = read_json(out / 'manifest.json')
    refinement_result = None
    if manifest.get('suite') in ('stage3', 'refinement'):
        _rv = refinement_scoring.prepare_verdicts(out, rows, verdicts, manifest)
        if isinstance(_rv, tuple):
            verdicts, *refinement_result = _rv
        else:
            verdicts = _rv  # single-value return: no extra args for decorate_result
    result = suites.get(manifest.get('suite', 'stage1')).score(rows, verdicts)
    result.update(game_id=manifest['game_id'], suite=manifest.get('suite', 'stage1'), status='SCORED_PENDING_AUDIT'
                  if result['complete'] else 'INCOMPLETE', audit_status='Not audited')
    rules = out / 'playable_rules.json'
    if manifest.get('suite', 'stage1') not in ('stage1', 'whitebox') and rules.is_file():
        checks = read_json(out / 'verdicts_playable_rules.json') if (out / 'verdicts_playable_rules.json').is_file() else {}
        status = {i: checks[i]['status'] if i in checks else 'HARNESS_ERROR' for i in playable_rules.IDS}
        result['playable'] = {'checks': status, 'score': round(100 * sum(v == 'PASS' for v in status.values()) / 3, 2)
                              if 'HARNESS_ERROR' not in status.values() else None,
                              'note': 'rules only; reported beside the dimensions, not part of them'}
    if provisional:
        result['provisional'] = 'scored after a take; more takes may follow'
    if refinement_result is not None:
        refinement_scoring.decorate_result(out, rows, result, manifest, *refinement_result)
    from pipeline.eval.repair import ue_compile_compat
    repairs = ue_compile_compat.score_provenance(out)
    if repairs:
        result['launch_repairs'] = repairs  # per-take provenance only; no score/check changes
    write_json(out / 'score.json', result)
    return result




def _refinement_services():
    return refinement_runtime.RuntimeServices(
        status=_status, feedback=_feedback, final_verdicts=final_verdicts,
        seed_feedback=seed_feedback, unresolved=unresolved, repair=_try_repair,
        asset_views=refinement_media.render_asset_views, score=score, check_trigger_signals=check_trigger_signals,
        project_budget_s=PROJECT_BUDGET_S)


@repair_run
def run(delivery_dir: Path, out: Path, *, standards_root: Path, peers=(), models: dict | None = None,
        stop_after: str | None = None, suite: str = 'stage1') -> dict:
    """Evaluate one delivery directory (with delivery.json) into eval dir ``out``.

    ``standards_root``: eval root holding ``_standards/``; ``peers``: prepared eval
    dirs of the other models' deliveries of the same case (source context for
    freezing the shared standards — prepare every delivery of a case first)."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    step = 'prepare'
    started = record.busy_clock()            # the project budget counts the whole run (static judge included)
    try:
        manifest = repair_step(out, {}, 'prepare.prepare', lambda: prepare.prepare(delivery_dir, out, models=models or DEFAULT_MODELS, suite=suite), repair=_try_repair)
        if suites.get(manifest.get('suite', 'stage1')).name != suites.get(suite).name:
            raise ValueError(f'{out} was prepared for suite {manifest.get("suite")}, not {suite}')
        metrics = suites.get(suite).metrics
        repair_step(out, manifest, 'prepare.verify', lambda: prepare.verify(out), repair=_try_repair)
        step = 'static_judge'
        repair_step(out, manifest, 'judge.judge', lambda: judge.judge(out, manifest, evidence.build_static(out), 'static'), repair=_try_repair)
        if stop_after != 'static_judge':
            step = 'standards'
            rows = read_json(out / 'input' / 'criteria.json')['criteria']
            # Benchmark standards are frozen and human-approved ahead of time (model-independent);
            # evaluation only loads them and refuses to run without an approved version.
            criteria_version = read_json(out / 'input' / 'criteria.json')['version']
            try:
                frozen = standards.load(suite, criteria_version, manifest['game_id'], rows)
            except ValueError as exc:
                raise HarnessError(str(exc)) from exc
        if stop_after == 'plan_only':
            # Plan the first take (validated, executable) but record nothing; then judge on source only.
            step = 'plan_t1'
            repair_step(out, manifest, 'plan.make_plan', lambda: plan.make_plan(out, manifest, 1), repair=_try_repair)
        if stop_after in ('source_only', 'plan_only'):
            # No plan / engine: judge every runtime criterion on source evidence alone
            # (tiered metrics can reach the 10% source tier; nothing runtime can pass).
            step = 'evidence_judge_t0'
            repair_step(out, manifest, 'judge.judge', lambda: judge.judge(out, manifest, evidence.build_static(out), 'evidence', frozen, tag='_t0'), repair=_try_repair)
        elif stop_after != 'static_judge':
            history, pending, feedback = [], None, None
            take_secs = []
            if suite in ('stage3', 'refinement') and BATCH > 0:
                step = 'batched_takes'           # the take / stage is written to status.json as it runs
                refinement_runtime.run_takes(out, manifest, rows, metrics, frozen, peers, started,
                                                  services=_refinement_services())
            for take in (range(1, plan.MAX_TAKES + 1) if not (suite in ('stage3', 'refinement') and BATCH > 0) else ()):
                if take > 1:
                    # Per-project wall-clock budget: start another take only if one more average take fits.
                    left = PROJECT_BUDGET_S - (record.busy_clock() - started)
                    if left < sum(take_secs) / len(take_secs):
                        history[-1]['stopped'] = f'project budget: {left:.0f}s left < one take'
                        break
                take_started = record.busy_clock()
                _status(out, f'take_{take}', 'running')
                step = f'plan_t{take}'
                take_manifest = {**manifest, 'budget': budgets.for_take(manifest['budget'], take)}
                executable = repair_step(out, manifest, 'plan.make_plan', lambda: plan.make_plan(out, take_manifest, take, pending, feedback), repair=_try_repair)
                step = f'record_t{take}'
                repair_step(out, manifest, 'prepare.verify', lambda: prepare.verify(out), repair=_try_repair)
                repair_step(out, manifest, 'record.record', lambda: record.record(out, take_manifest, executable, take), repair=_try_repair)
                if take == 1:
                    step = 'asset_views'
                    repair_step(out, manifest, 'refinement_media.render_asset_views', lambda: refinement_media.render_asset_views(out, manifest, rows, peers), repair=_try_repair)
                step = f'evidence_t{take}'
                ev = repair_step(out, manifest, 'evidence.build', lambda: evidence.build(out, list(range(1, take + 1))), repair=_try_repair)
                step = f'evidence_judge_t{take}'
                repair_step(out, manifest, 'judge.judge', lambda: judge.judge(out, manifest, ev, 'evidence', frozen, only_ids=pending, tag=f'_t{take}'), repair=_try_repair)
                verdicts = final_verdicts(out, upto=take)   # stable when resuming
                remaining = unresolved(rows, verdicts, metrics)
                resolved = len(pending) - len(remaining) if pending is not None else None
                history.append({'take': take, 'targets': len(pending) if pending is not None else None,
                                'resolved': resolved, 'remaining': len(remaining)})
                take_secs.append(record.busy_clock() - take_started)
                repair_step(out, manifest, 'write_json', lambda: write_json(out / 'takes.json', {'max_takes': plan.MAX_TAKES, 'history': history,
                                                'remaining': remaining, 'budget_s': PROJECT_BUDGET_S,
                                                'take_seconds': [round(x) for x in take_secs]}), repair=_try_repair)
                repair_step(out, manifest, 'score', lambda: score(out, provisional=True), repair=_try_repair)          # a score after every take, not only at the end
                if not remaining:
                    break
                if resolved == 0:
                    history[-1]['stopped'] = 'no check newly observed in this take'
                    break
                pending, feedback = remaining, _feedback(out, take + 1, remaining, verdicts)
        all_rows = read_json(out / 'input' / 'criteria.json')['criteria']
        if stop_after is None and suite in ('stage3', 'refinement'):
            step = 'import_texture'
            repair_step(out, manifest, 'refinement_finalize.evaluate', lambda: refinement_finalize.evaluate(out, manifest), repair=_try_repair)
        need_playable = (
            (stop_after is None and suite not in ('stage1', 'whitebox'))
            or (stop_after != 'static_judge'
                and any(getattr(metrics[r['metric']], 'RULE_BASED', False) for r in all_rows))
        )
        if need_playable:
            # Covers suites that always report playable and any suite with RULE_BASED metrics.
            step = 'playable_rules'
            repair_step(out, manifest, 'playable_rules.evaluate', lambda: playable_rules.evaluate(out, manifest, BATCH_MAX_TAKES), repair=_try_repair)
        step = 'score'
        result = repair_step(out, manifest, 'score', lambda: score(out), repair=_try_repair)
        _status(out, 'score', 'done', complete=result['complete'])
        return result
    except HarnessError as exc:
        _failure_status(out, step, 'HARNESS_ERROR', error=str(exc))
        if (out / 'manifest.json').is_file() and (out / 'input' / 'criteria.json').is_file():
            try:
                score(out)  # preserve partial scores when scoring itself is healthy
            except Exception:
                pass
        raise
    except Exception as exc:
        _failure_status(out, step, 'ERROR', error=f'{type(exc).__name__}: {exc}', traceback=traceback.format_exc())
        raise


PLAYABLE_GAMEPLAY_MS = 75000
PLAYABLE_TAKES = 2


@repair_run
def run_playable(delivery_dir: Path, out: Path, *, models: dict, takes: int = PLAYABLE_TAKES,
                 continuation: str | None = None) -> dict:
    """Playable only (stage1 rows play.*): short entry + operate takes, decided by playable_rules.

    No static judge, no standards, no judge model: the planner writes each take, the engine import
    and the recordings decide. A second take runs only while operate is not yet PASS."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    step = 'prepare'
    try:
        manifest = repair_step(out, {}, 'prepare.prepare', lambda: prepare.prepare(delivery_dir, out, models=models, suite='stage1', playable_only=True), repair=_try_repair)
        repair_step(out, manifest, 'prepare.verify', lambda: prepare.verify(out), repair=_try_repair)
        budget = dict(manifest['budget'])
        extra = PLAYABLE_GAMEPLAY_MS - budget['gameplay_ms']
        for key in ('gameplay_ms', 'recording_ms', 'total_wall_clock_ms'):
            budget[key] += extra
        budget['engine_call_ms'] = max(budget['engine_call_ms'] + extra, budget['total_wall_clock_ms'])
        short = {**manifest, 'budget': budget}
        ids = ['play.launch', 'play.operate']
        verdicts, feedback, history = {}, None, []
        first_take = 1
        if continuation is not None:
            from pipeline.eval.repair import ue_g020_capture_continuation
            first_take, feedback = ue_g020_capture_continuation.validate_resume(out, continuation, models, takes)
        for take in range(first_take, takes + 1):
            step = f'plan_t{take}'
            executable = repair_step(out, manifest, 'plan.make_plan', lambda: plan.make_plan(out, short, take, ids, feedback), repair=_try_repair)
            step = f'record_t{take}'
            if continuation is not None:
                ue_g020_capture_continuation.before_record(out, continuation, take, executable)
            repair_step(out, manifest, 'record.record', lambda: record.record(out, short, executable, take), repair=_try_repair)
            step = f'playable_rules_t{take}'
            verdicts = repair_step(out, manifest, 'playable_rules.evaluate', lambda: playable_rules.evaluate(out, manifest, take), repair=_try_repair)
            op = verdicts.get('play.operate', {}).get('status')
            history.append({'take': take, 'checks': {k: v['status'] for k, v in verdicts.items()}})
            if op == 'PASS' or verdicts.get('play.launch', {}).get('status') == 'FAIL':
                break
            feedback = {'earlier_plans': [read_json(plan.take_dir(out, k) / 'plan.json')['summary']
                                          for k in range(1, take + 1)],
                        'judge_reasons': {'play.operate': (verdicts.get('play.operate') or {}).get(
                            'reason', 'no checkable input in the recording')}}
        checks = {i: (verdicts[i]['status'] if i in verdicts else 'HARNESS_ERROR') for i in playable_rules.IDS}
        complete = 'HARNESS_ERROR' not in checks.values()
        result = {'version': playable_rules.VERSION, 'game_id': manifest['game_id'], 'engine': manifest['engine'],
                  'planner': models.get('planner'), 'checks': checks, 'takes': history, 'complete': complete,
                  'playable': round(100 * sum(v == 'PASS' for v in checks.values()) / 3, 2) if complete else None}
        repair_step(out, manifest, 'write_json', lambda: write_json(out / 'playable_score.json', result), repair=_try_repair)
        _status(out, 'playable', 'done', complete=complete)
        return result
    except HarnessError as exc:
        _failure_status(out, step, 'HARNESS_ERROR', error=str(exc))
        raise
    except Exception as exc:
        _failure_status(out, step, 'ERROR', error=f'{type(exc).__name__}: {exc}', traceback=traceback.format_exc())
        raise