"""Stage 3 runtime coverage, direct-trigger and state-conditioned tracks."""
from __future__ import annotations

from pipeline.eval.repair.retry import repair_step
from dataclasses import dataclass
from typing import Callable
import json
import os
from pathlib import Path
from ..whitebox.core import budgets, prepare
from ..whitebox.core.llm import HarnessError
from ..whitebox.core.paths import read_json, write_json
from ..whitebox.core.paths import write_json as _write_json
from ..whitebox.evidence import evidence
from ..whitebox.plan import plan
from ..whitebox.judge import judge
from ..whitebox.record import record, state_entry

BATCH = int(os.environ.get('A3GAME_PLAN_BATCH', 12))          # stage3: checks per take (full-coverage batches)

BATCH_MAX_TAKES = int(os.environ.get('A3GAME_MAX_TAKES', 12))

BATCH_TAKE_BUDGET_S = float(os.environ.get('A3GAME_TAKE_BUDGET_S', 1200))

STATE_ENTRY = os.environ.get('A3GAME_STATE_ENTRY', '1') != '0'

STATE_PLAN_TIMEOUT_S = int(os.environ.get('A3GAME_STATE_PLAN_TIMEOUT_S', 3000))

DIRECT = os.environ.get('A3GAME_DIRECT_TRIGGER', '1') != '0'

DIRECT_ROUNDS = int(os.environ.get('A3GAME_DIRECT_ROUNDS', 3))

MAX_RETRY_TAKES = int(os.environ.get('A3GAME_MAX_RETRY_TAKES', 99))   # normal-play retry takes (0 = fast mode)

_ERROR_LEVELS = ('error', 'fatal', 'exception', 'assert', 'critical')


@dataclass(frozen=True)
class RuntimeServices:
    """Shared runner operations, supplied explicitly to avoid a pipeline import cycle."""
    status: Callable
    feedback: Callable
    final_verdicts: Callable
    seed_feedback: Callable
    unresolved: Callable
    repair: Callable
    asset_views: Callable
    score: Callable
    check_trigger_signals: Callable
    project_budget_s: float


def _state_book(path: Path) -> dict:
    """state_conditioned.json: {version, takes: [one entry per state-entry take], checks: best per check}.
    An older single-take file is read as one entry."""
    if not path.is_file():
        return {'version': state_entry.VERSION, 'takes': [], 'checks': {}}
    data = read_json(path)
    if 'takes' in data:
        return data
    return {'version': state_entry.VERSION, 'takes': [data], 'checks': {i: {**c, 'take': data.get('take')} for i, c in (data.get('checks') or {}).items()}}

def state_summary(out: Path, rows: list) -> dict | None:
    """Separate state-conditioned track for score.json (never changes the main S)."""
    path = out / 'state_conditioned.json'
    if not path.is_file():
        return None
    book = _state_book(path)
    metric_of = {r['id']: r['metric'] for r in rows}
    by = {}
    for i, c in book['checks'].items():
        d = by.setdefault(metric_of.get(i, '?'), {'n': 0, 'normal': 0.0, 'state': 0.0})
        d['n'] += 1
        d['normal'] += c.get('normal_play_credit') or 0
        d['state'] += c.get('state_conditioned_credit') or 0
    return {'note': "checks normal play did not reach, re-tested from a game state set through the game's own save/load or methods; reported beside, never inside, the main score", 'takes': [{k: t.get(k) for k in ('take', 'targets', 'skipped', 'error')} | {'state_reached': (t.get('verification') or {}).get('state_reached')} for t in book['takes']], 'checks': book['checks'], 'by_dimension': {m: {'n': d['n'], 'normal_mean': round(100 * d['normal'] / d['n'], 2), 'state_conditioned_mean': round(100 * d['state'] / d['n'], 2)} for m, d in by.items()}}

def _direct_book(path: Path) -> dict:
    return read_json(path) if path.is_file() else {'version': 'stage3-direct-trigger.v1', 'takes': []}

def _direct_take(out: Path, manifest: dict, rows: list, metrics: dict, frozen: dict, ids: list, take: int, feedback: dict | None=None, *, services: RuntimeServices) -> dict:
    """Direct Trigger take (user decision 2026-11-11): for checks normal play left UNVERIFIED, the game's own
    functions (input handler first, then the feature entry, setup via save / load) are called in a recorded take;
    the judge decides PASS / FAIL / UNVERIFIED from the postcondition. Verdicts -> verdicts_evidence_d<take>.json.
    A normal-play FAIL is never overridden (see score())."""
    path = out / 'direct_trigger.json'
    book = _direct_book(path)
    if any((t.get('take') == take and t.get('done') for t in book['takes'])):
        return book
    entry = {'take': take, 'targets': ids, 'done': False}
    try:
        services.status(out, f'direct_plan_t{take}', 'running')
        if feedback is None:
            feedback = services.feedback(out, take, ids, services.final_verdicts(out, upto=BATCH_MAX_TAKES))
        sb = budgets.for_take(manifest['budget'], 1)
        sb = {**sb, 'plan_timeout_s': max(sb.get('plan_timeout_s', 1500), STATE_PLAN_TIMEOUT_S)}
        p = repair_step(out, manifest, 'plan.make_plan', lambda: plan.make_plan(out, {**manifest, 'budget': sb}, take, ids, feedback, direct=True), repair=services.repair)
        se = p.get('state_entry') or {}
        entry['plan'] = {k: se.get(k) for k in ('target_state', 'calls', 'postconditions', 'applies_to')}
        applies = [i for i in ids if i in (se.get('applies_to') or [])]
        if not se.get('calls') or not applies:
            entry['skipped'] = 'no game function found to start these features'
        else:
            services.status(out, f'direct_record_t{take}', 'running')
            repair_step(out, manifest, 'prepare.verify', lambda: prepare.verify(out), repair=services.repair)
            repair_step(out, manifest, 'record.record', lambda: record.record(out, {**manifest, 'budget': budgets.for_take(manifest['budget'], 1)}, p, take), repair=services.repair)
            check = repair_step(out, manifest, 'state_entry.verify', lambda: state_entry.verify(plan.take_dir(out, take) / 'record', p), repair=services.repair)
            entry['calls_result'] = check.get('calls')
            entry['failed_calls'] = [c for c in check.get('calls') or [] if not c.get('ok')]
            if not any((c.get('ok') for c in check.get('calls') or [])):
                entry['skipped'] = 'no direct call ran in the engine - checks stay UNVERIFIED'
            else:
                services.status(out, f'direct_judge_t{take}', 'running')
                ev = dict(repair_step(out, manifest, 'evidence.build', lambda: evidence.build(out, [take]), repair=services.repair))
                ev['direct_trigger'] = {'calls': se.get('calls'), 'postconditions': se.get('postconditions'), 'results': check.get('calls'), 'round': entry.get('round', 1)}
                repair_step(out, manifest, 'judge.judge', lambda: judge.judge(out, manifest, ev, 'evidence', frozen, only_ids=applies, tag=f'_d{take}'), repair=services.repair)
                entry['verdicts'] = f'verdicts_evidence_d{take}.json'
                entry['applies_to'] = applies
    except Exception as exc:
        entry['error'] = f'{type(exc).__name__}: {str(exc)[:800]}'
    entry['done'] = 'error' not in entry
    book['takes'] = [t for t in book['takes'] if t.get('take') != take] + [entry]
    repair_step(out, manifest, 'write_json', lambda: write_json(path, book), repair=services.repair)
    return book

def direct_feedback(out: Path, take: int, ids: list, rows: list, metrics: dict, *, services: RuntimeServices) -> dict:
    """Feedback for a Direct Trigger round: earlier plans / judge reasons / game log (normal takes and earlier
    direct takes), plus every earlier direct attempt at these checks: calls, engine results, postconditions and the
    judge's reason why it stayed UNVERIFIED."""
    fb = services.feedback(out, take, ids, services.final_verdicts(out, upto=BATCH_MAX_TAKES))
    attempts = {}
    for t in _direct_book(out / 'direct_trigger.json')['takes']:
        if not set(t.get('targets') or []) & set(ids):
            continue
        vf = out / (t.get('verdicts') or '')
        verd = read_json(vf) if t.get('verdicts') and vf.is_file() else {}
        for i in ids:
            if i not in (t.get('targets') or []):
                continue
            v = verd.get(i, {})
            attempts.setdefault(i, []).append({'take': t['take'], 'calls': (t.get('plan') or {}).get('calls'), 'engine_results': [{k: c.get(k) for k in ('member', 'ok', 'error', 't_ms')} for c in t.get('calls_result') or []], 'in_applies_to': i in (t.get('applies_to') or []), 'skipped': t.get('skipped'), 'error': t.get('error'), 'judge_reason': ' | '.join((v[x].get('reason', '') for x in ('basic_function', 'result_outcome') if x in v))[:600]})
    fb['earlier_direct_attempts'] = attempts
    return fb

def direct_rounds(out: Path, manifest: dict, rows: list, metrics: dict, frozen: dict, first_take: int, rounds: int=DIRECT_ROUNDS, *, services: RuntimeServices) -> int:
    """Direct Trigger rounds over the checks normal play left UNVERIFIED: each round targets the checks still
    undecided (normal None, no direct PASS / FAIL), batches of BATCH, with feedback from the earlier attempts; stops
    after `rounds` rounds or when a round decides nothing new. Never touches normal-play takes / verdicts.
    Returns the next free take number."""
    final = services.final_verdicts(out, upto=BATCH_MAX_TAKES)

    def normal_credit(r):
        if r['mode'] == 'static' or metrics[r['metric']].FORMAT != 'tiered' or r['id'] not in final:
            return 'n/a'
        try:
            return metrics[r['metric']].credit(r, final[r['id']])
        except ValueError:
            return None
    pool = [r['id'] for r in plan.targets(rows) if normal_credit(r) is None]
    take = first_take
    done_rounds = {t.get('round') for t in _direct_book(out / 'direct_trigger.json')['takes']}
    for rnd in range(1, rounds + 1):
        decided = set(direct_verdicts(out, rows, metrics))
        todo = [i for i in pool if i not in decided]
        if not todo:
            break
        before = len(decided)
        for start in range(0, len(todo), BATCH):
            batch = todo[start:start + BATCH]
            fb = direct_feedback(out, take, batch, rows, metrics, services=services)
            seed = services.seed_feedback(out, batch)
            if seed:
                fb['previous_run'] = seed
            book = _direct_take(out, manifest, rows, metrics, frozen, batch, take, feedback=fb, services=services)
            for t in book['takes']:
                if t.get('take') == take:
                    t['round'] = rnd
            write_json(out / 'direct_trigger.json', book)
            take += 1
        if len(set(direct_verdicts(out, rows, metrics))) == before:
            break
    book = _direct_book(out / 'direct_trigger.json')
    book['complete'] = True
    write_json(out / 'direct_trigger.json', book)
    return take

def direct_clean_runs(out: Path) -> dict:
    """Checks a Direct Trigger take actually ran (all of its calls OK in the engine) whose take log is clean:
    no game error / exception / fatal line and no game crash. Value = the take(s)."""
    clean = {}
    for t in _direct_book(out / 'direct_trigger.json')['takes']:
        calls = t.get('calls_result') or []
        if not calls or not all((c.get('ok') for c in calls)):
            continue
        rec = plan.take_dir(out, t['take']) / 'record'
        if (rec / 'game_crash.json').is_file():
            continue
        bad = False
        ev = rec / 'event_trace.jsonl'
        for line in ev.read_text(errors='replace').splitlines() if ev.is_file() else []:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            lvl = str(e.get('level', '')).lower()
            msg = str(e.get('message', ''))
            if lvl in _ERROR_LEVELS or 'Exception' in msg or 'GAME CRASH' in msg:
                bad = True
                break
        if bad:
            continue
        for i in t.get('applies_to') or []:
            clean.setdefault(i, []).append(t['take'])
    return clean

def tried_checks(out: Path) -> dict:
    """Checks really tried: an input naming the check was delivered in a normal take, or a Direct Trigger take that
    included it ran at least one call in the engine. Value = how ({'normal_takes': n, 'direct_takes': n})."""
    tried = {}
    cov = out / 'coverage.json'
    for i in read_json(cov).get('attempted', []) if cov.is_file() else []:
        tried.setdefault(i, {'normal_takes': 0, 'direct_takes': 0})['normal_takes'] += 1
    for t in _direct_book(out / 'direct_trigger.json')['takes']:
        if any((c.get('ok') for c in t.get('calls_result') or [])):
            for i in t.get('applies_to') or []:
                tried.setdefault(i, {'normal_takes': 0, 'direct_takes': 0})['direct_takes'] += 1
    return tried

def direct_coverage(out: Path, tracks: dict) -> dict:
    """Planning / execution / verification coverage of the Direct Trigger track over the checks normal play left
    UNVERIFIED, and a reason for every check that is still UNVERIFIED."""
    book = _direct_book(out / 'direct_trigger.json')
    pool = [i for i, c in tracks['normal'].items() if c is None]
    planned, executed, reasons = (set(), set(), {})
    for t in book['takes']:
        applies = set(t.get('applies_to') or (t.get('plan') or {}).get('applies_to') or [])
        planned |= applies
        if t.get('calls_result') and (not t.get('failed_calls')) and (not t.get('skipped')) and (not t.get('error')):
            executed |= applies
    for i in pool:
        if tracks['direct'].get(i) is not None:
            continue
        ts = [t for t in book['takes'] if i in (t.get('targets') or [])]
        if not ts:
            reasons[i] = 'not targeted by a Direct Trigger take yet'
        elif i not in planned:
            reasons[i] = 'no game entry function found by the planner'
        elif i not in executed:
            reasons[i] = 'its direct calls failed / take skipped: ' + '; '.join((str(t.get('skipped') or t.get('error') or [c.get('error') for c in t.get('failed_calls') or []])[:200] for t in ts))
        else:
            vf = [out / t['verdicts'] for t in ts if t.get('verdicts') and (out / t['verdicts']).is_file()]
            why = ''
            for f in vf:
                v = read_json(f).get(i)
                if v:
                    why = v['result_outcome'].get('reason') or v['basic_function'].get('reason') or ''
            reasons[i] = 'ran, but no postcondition seen: ' + why[:300]
    n = len(pool) or 1
    return {'direct_coverage': {'unverified_after_normal_play': len(pool), 'planning': round(len(planned & set(pool)) / n, 3), 'execution': round(len(executed & set(pool)) / n, 3), 'verification': round(sum((1 for i in pool if tracks['direct'].get(i) is not None)) / n, 3)}, 'unverified_reasons': reasons}

def direct_verdicts(out: Path, rows: list, metrics: dict) -> dict:
    """Per check, the Direct Trigger result over all direct takes: FAIL if any take observed a wrong result,
    else PASS if any take proved it, else nothing."""
    book = _direct_book(out / 'direct_trigger.json')
    by_id = {r['id']: r for r in rows}
    best = {}
    for t in book['takes']:
        f = out / (t.get('verdicts') or '')
        if not t.get('verdicts') or not f.is_file():
            continue
        for i, v in read_json(f).items():
            r = by_id.get(i)
            if r is None:
                continue
            try:
                c = metrics[r['metric']].credit(r, v)
            except ValueError:
                c = None
            if c is None:
                continue
            if i not in best or c < best[i][0]:
                best[i] = (c, v, t['take'])
    return best

def run_state_take(out: Path, manifest: dict, rows: list, metrics: dict, frozen: dict, deep: list, take: int, feedback: dict | None=None, *, services: RuntimeServices) -> None:
    """One take that starts from a deeper state via the game's own members (state_entry.py), for checks
    normal play never reached. Verdicts -> verdicts_evidence_s<take>.json, summary -> state_conditioned.json;
    the normal-play score is untouched. A failure here is recorded, never fails the game."""
    path = out / 'state_conditioned.json'
    book = _state_book(path)
    if any((t.get('take') == take and t.get('done') for t in book['takes'])):
        return
    result = {'version': state_entry.VERSION, 'take': take, 'targets': deep, 'done': False}

    def write_json(_path, res):
        book['takes'] = [t for t in book['takes'] if t.get('take') != res['take']] + [res]
        merged = {}
        for t in book['takes']:
            for i, c in (t.get('checks') or {}).items():
                prev = merged.get(i)
                if prev is None or (c.get('state_conditioned_credit') or 0) > (prev.get('state_conditioned_credit') or 0):
                    merged[i] = {**c, 'take': t['take']}
        book.update(checks=merged, done=all((t.get('done') for t in book['takes'])))
        _write_json(_path, book)
    try:
        services.status(out, f'state_plan_t{take}', 'running')
        if feedback is None:
            feedback = services.feedback(out, take, deep, services.final_verdicts(out, upto=BATCH_MAX_TAKES))
            for t in _state_book(path)['takes']:
                vf = out / f"verdicts_evidence_s{t.get('take')}.json"
                sv = read_json(vf) if vf.is_file() else {}
                for i in deep:
                    if i in sv:
                        feedback['judge_reasons'][i] = ('STATE-ENTRY TAKE ' + str(t.get('take')) + ' (entry: ' + str((t.get('state_entry') or {}).get('target_state'))[:300] + ') -> ' + ' | '.join((sv[i][x].get('reason', '') for x in ('basic_function', 'result_outcome'))))[:700]
        sb = budgets.for_take(manifest['budget'], 1)
        sb = {**sb, 'plan_timeout_s': max(sb.get('plan_timeout_s', 1500), STATE_PLAN_TIMEOUT_S)}
        for attempt in (1, 2):
            try:
                p = repair_step(out, manifest, 'plan.make_plan', lambda: plan.make_plan(out, {**manifest, 'budget': sb}, take, deep, feedback, state_conditioned=True), repair=services.repair)
                break
            except HarnessError as exc:
                if attempt == 2 or 'timeout' not in str(exc).lower():
                    raise
                arch = plan.take_dir(out, take)
                for d in (out / 'model_calls').glob(f'plan_t{take}*'):
                    d.rename(d.with_name(d.name + f'_timeout{attempt}'))
        result['state_entry'] = p.get('state_entry')
        if not (p.get('state_entry') or {}).get('calls'):
            result['skipped'] = 'no state entry available: ' + str((p.get('state_entry') or {}).get('target_state'))
            result['done'] = True
            repair_step(out, manifest, 'write_json', lambda: write_json(path, result), repair=services.repair)
            return
        services.status(out, f'state_record_t{take}', 'running')
        repair_step(out, manifest, 'prepare.verify', lambda: prepare.verify(out), repair=services.repair)
        repair_step(out, manifest, 'record.record', lambda: record.record(out, {**manifest, 'budget': budgets.for_take(manifest['budget'], 1)}, p, take), repair=services.repair)
        check = repair_step(out, manifest, 'state_entry.verify', lambda: state_entry.verify(plan.take_dir(out, take) / 'record', p), repair=services.repair)
        result['verification'] = check
        applies = [i for i in deep if i in (p['state_entry'].get('applies_to') or [])]
        if check['state_reached'] in (True, 'unverified') and applies:
            services.status(out, f'state_judge_t{take}', 'running')
            ev = dict(repair_step(out, manifest, 'evidence.build', lambda: evidence.build(out, [take]), repair=services.repair))
            ev['state_entry'] = {**p['state_entry'], 'state_reached': check['state_reached']}
            v = repair_step(out, manifest, 'judge.judge', lambda: judge.judge(out, manifest, ev, 'evidence', frozen, only_ids=applies, tag=f'_s{take}'), repair=services.repair)
            normal = services.final_verdicts(out, upto=BATCH_MAX_TAKES)

            def credit(i, verdicts):
                r = next((x for x in rows if x['id'] == i))
                try:
                    return metrics[r['metric']].credit(r, verdicts[i]) if i in verdicts else None
                except ValueError:
                    return None
            result['checks'] = {i: {'normal_play_credit': credit(i, normal), 'state_conditioned_credit': credit(i, v), 'reached_by_normal_play': False} for i in applies}
        else:
            result['skipped'] = 'state not reached' if check['state_reached'] is False else 'planner marked no target as valid for this state'
    except Exception as exc:
        result['error'] = f'{type(exc).__name__}: {str(exc)[:800]}'
    result['done'] = 'error' not in result
    repair_step(out, manifest, 'write_json', lambda: write_json(path, result), repair=services.repair)

def run_takes(out: Path, manifest: dict, rows: list, metrics: dict, frozen: dict, peers, started: float, *, services: RuntimeServices) -> None:
    """Stage3 coverage loop: every take plans a batch of BATCH checks never attempted before (the planner must
    put each in a probe or declare it unreachable with a reason); once every check was attempted, takes go to
    still-unresolved checks. Budget = max(PROJECT_BUDGET_S, batches * BATCH_TAKE_BUDGET_S). Checks never
    reached by any take are judged on source only at the end, so every check gets a verdict."""
    import math
    runtime = [r['id'] for r in plan.targets(rows)]
    n_batches = math.ceil(len(runtime) / BATCH) if runtime else 0
    budget_s = max(services.project_budget_s, n_batches * BATCH_TAKE_BUDGET_S)
    max_takes = min(BATCH_MAX_TAKES, n_batches + 2)
    attempted, unreachable, history, feedback, take_secs = ([], {}, [], None, [])
    signals_seen, stale_retries = (set(), 0)
    omitted, set_aside = ({}, [])
    state = out / 'coverage.json'
    if state.is_file():
        prev = read_json(state)
        attempted, history = (prev.get('attempted', []), prev.get('history', []))
        unreachable = prev.get('declared_unreachable', {})
        omitted, set_aside = (prev.get('planner_omissions', {}), prev.get('planner_set_aside', []))
    for take in range(1, max_takes + 1):
        if take <= len(history):
            continue
        never = [i for i in runtime if i not in attempted and i not in unreachable and (i not in set_aside)]
        verdicts = services.final_verdicts(out, upto=BATCH_MAX_TAKES)
        remaining = [i for i in services.unresolved(rows, verdicts, metrics) if i in attempted]
        retry = not never
        pending = never[:BATCH] if never else remaining[:BATCH]
        if not pending:
            break
        if retry and sum((1 for h in history if h.get('kind') == 'retry')) >= MAX_RETRY_TAKES:
            history[-1]['stopped'] = f'normal-play retry limit ({MAX_RETRY_TAKES}) - remaining checks go to Direct Trigger'
            repair_step(out, manifest, 'write_json', lambda: write_json(state, {**read_json(state), 'history': history}), repair=services.repair)
            break
        if take > 1:
            left = budget_s - (record.busy_clock() - started)
            if take_secs and left < sum(take_secs) / len(take_secs):
                history[-1]['stopped'] = f'project budget: {left:.0f}s left < one take'
                break
        t0 = record.busy_clock()
        services.status(out, f'plan_t{take}', 'running')
        take_manifest = {**manifest, 'budget': budgets.for_take(manifest['budget'], 1)}
        if retry:
            feedback = services.feedback(out, take, pending, verdicts)
        fb = feedback if retry else None
        seed = services.seed_feedback(out, pending) if not (plan.take_dir(out, take) / 'plan.json').is_file() else None
        if seed:
            fb = {**(fb or {}), 'previous_run': seed}
        executable = repair_step(out, manifest, 'plan.make_plan', lambda: plan.make_plan(out, take_manifest, take, pending, fb), repair=services.repair)
        repair_step(out, manifest, 'prepare.verify', lambda: prepare.verify(out), repair=services.repair)
        services.status(out, f'record_t{take}', 'running')
        repair_step(out, manifest, 'record.record', lambda: record.record(out, take_manifest, executable, take), repair=services.repair)
        if take == 1:
            repair_step(out, manifest, 'services.asset_views', lambda: services.asset_views(out, manifest, rows, peers), repair=services.repair)
        services.status(out, f'evidence_judge_t{take}', 'running')
        ev = repair_step(out, manifest, 'evidence.build', lambda: evidence.build(out, list(range(1, take + 1))), repair=services.repair)
        repair_step(out, manifest, 'judge.judge', lambda: judge.judge(out, manifest, ev, 'evidence', frozen, only_ids=pending, tag=f'_t{take}'), repair=services.repair)
        before = len(remaining) if retry else None
        cov = read_json(plan.take_dir(out, take) / 'plan_coverage.json')
        acts = plan.take_dir(out, take) / 'record' / 'actions.jsonl'
        executed = set()
        for line in acts.read_text(errors='replace').splitlines() if acts.is_file() else []:
            try:
                a = json.loads(line)
            except ValueError:
                continue
            if a.get('sent') is not False and a.get('ok') is not False:
                executed.update(a.get('criterion_ids') or [])
        for i, why in cov.get('declared_unreachable', {}).items():
            if i in pending and i not in executed:
                unreachable[i] = why
        for i in cov.get('unplanned', []):
            if i in pending and i not in executed:
                omitted[i] = omitted.get(i, 0) + 1
                if omitted[i] >= 2 and i not in set_aside:
                    set_aside.append(i)
        attempted += [i for i in pending if i in executed and i not in attempted]
        verdicts = services.final_verdicts(out, upto=BATCH_MAX_TAKES)
        still = [i for i in services.unresolved(rows, verdicts, metrics) if i in attempted]

        def credit(i):
            r = next((x for x in rows if x['id'] == i))
            try:
                return metrics[r['metric']].credit(r, verdicts[i]) if i in verdicts else None
            except ValueError:
                return None
        evidenced = [i for i in pending if i in executed and (credit(i) or 0) >= 0.5]
        history.append({'take': take, 'kind': 'retry' if retry else 'new', 'targets': len(pending), 'planned': len(set(cov['planned']) & set(pending)), 'declared_unreachable': len([i for i in pending if i in unreachable]), 'executed': len([i for i in pending if i in executed]), 'evidenced_50_plus': len(evidenced), 'not_executed': [i for i in pending if i not in executed and i not in unreachable], 'seconds': None, 'unresolved_after': len(still)})
        take_secs.append(record.busy_clock() - t0)
        history[-1]['seconds'] = round(take_secs[-1])
        n = len(runtime) or 1
        repair_step(out, manifest, 'write_json', lambda: write_json(state, {'batch': BATCH, 'runtime_checks': len(runtime), 'attempted': attempted, 'declared_unreachable': unreachable, 'planner_omissions': omitted, 'planner_set_aside': set_aside, 'never_attempted': [i for i in runtime if i not in attempted and i not in unreachable], 'plan_coverage': round(len(set(attempted) | set(unreachable)) / n, 3), 'attempt_coverage': round(len(attempted) / n, 3), 'evidence_coverage': round(sum((1 for i in attempted if (credit(i) or 0) >= 0.5)) / n, 3), 'history': history, 'budget_s': budget_s, 'take_seconds': [round(x) for x in take_secs]}), repair=services.repair)
        repair_step(out, manifest, 'write_json', lambda: write_json(out / 'takes.json', {'max_takes': max_takes, 'history': history, 'remaining': still}), repair=services.repair)
        runnable = len(pending) - history[-1]['declared_unreachable']
        if not retry and runnable >= 4 and (history[-1]['executed'] < 0.3 * runnable):
            history[-1]['stopped'] = f"low attempt rate: {history[-1]['executed']}/{runnable} executed"
            repair_step(out, manifest, 'write_json', lambda: write_json(state, {**read_json(state), 'history': history}), repair=services.repair)
            break
        repair_step(out, manifest, 'services.score', lambda: services.score(out, provisional=True), repair=services.repair)
        sig = services.check_trigger_signals(out, take)
        new_signals = [i for i in sig['seen'] if i not in signals_seen]
        signals_seen.update(sig['seen'])
        history[-1]['trigger_signals_seen'] = len(sig['seen'])
        history[-1]['new_trigger_signals'] = len(new_signals)
        if retry and before is not None and (len(still) >= before):
            if new_signals and stale_retries < 1:
                stale_retries += 1
            else:
                history[-1]['stopped'] = 'retry take resolved nothing and reached no new trigger signal'
                repair_step(out, manifest, 'write_json', lambda: write_json(state, {**read_json(state), 'history': history}), repair=services.repair)
                break
        elif retry:
            stale_retries = 0
    verdicts = services.final_verdicts(out, upto=BATCH_MAX_TAKES)
    missing = [i for i in runtime if i not in verdicts]
    if missing:
        repair_step(out, manifest, 'judge.judge', lambda: judge.judge(out, manifest, evidence.build_static(out), 'evidence', frozen, only_ids=missing, tag='_t0'), repair=services.repair)
    final = services.final_verdicts(out, upto=BATCH_MAX_TAKES)
    never_seen = [i for i in services.unresolved(rows, final, metrics) if i in attempted and (not (final.get(i, {}).get('basic_function') or {}).get('triggered_observed'))]
    deep = [i for i in runtime if (i in unreachable or i in set_aside) and i not in attempted or i in never_seen]
    done_state = set(_state_book(out / 'state_conditioned.json')['checks'])
    deep = [i for i in deep if i not in done_state]
    if deep and STATE_ENTRY and (not DIRECT) and (manifest['engine'] in state_entry.ENV):
        nxt = max([len(history)] + [int(p.name) for p in (out / 'takes').iterdir() if p.name.isdigit()]) + 1
        for n, start in enumerate(range(0, len(deep), BATCH)):
            run_state_take(out, manifest, rows, metrics, frozen, deep[start:start + BATCH], nxt + n, services=services)
    if DIRECT and manifest['engine'] in state_entry.ENV:
        final = services.final_verdicts(out, upto=BATCH_MAX_TAKES)

        def normal_credit(i):
            r = next((x for x in rows if x['id'] == i))
            if metrics[r['metric']].FORMAT != 'tiered' or i not in final:
                return 'n/a'
            try:
                return metrics[r['metric']].credit(r, final[i])
            except ValueError:
                return None
        nxt = max([len(history)] + [int(p.name) for p in (out / 'takes').iterdir() if p.name.isdigit()]) + 1
        direct_rounds(out, manifest, rows, metrics, frozen, nxt, services=services)
