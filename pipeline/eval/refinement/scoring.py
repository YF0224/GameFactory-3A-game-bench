"""Stage 3 verdict combination and import/texture report policy."""
from pathlib import Path
from ..whitebox.core import suites
from ..whitebox.core.paths import read_json
from .media import _inject_audio_identity_paths
from .runtime import (_direct_book, direct_verdicts, direct_clean_runs, tried_checks,
                      direct_coverage, state_summary)

def prepare_verdicts(out, rows, verdicts, manifest):
    # Inject audio identity paths into audio import rows so _import_credit() can run
    # Chromaprint fingerprint matching without needing to discover paths at score time.
    if manifest.get('suite') in ('stage3', 'refinement'):
        _inject_audio_identity_paths(out, rows)
    if manifest.get('suite') in ('stage3', 'refinement'):
        # declared trigger log lines the game printed in any normal take (pipeline.check_trigger_signals)
        seen = set()
        for f in out.glob('takes/*/trigger_signals.json'):
            if f.parent.name.isdigit():
                seen |= set(read_json(f).get('seen', []))
        verdicts = {i: ({**v, '_trigger_signal_seen': True} if i in seen and isinstance(v, dict) else v)
                    for i, v in verdicts.items()}
    tracks = None
    if manifest.get('suite') in ('stage3', 'refinement') and (out / 'direct_trigger.json').is_file():
        metrics_ = suites.get('stage3').metrics
        direct = direct_verdicts(out, rows, metrics_)
        tracks = {'normal': {}, 'direct': {}, 'used_direct': []}
        for r in rows:
            i = r['id']
            if r['mode'] == 'static' or metrics_[r['metric']].FORMAT != 'tiered':
                continue
            try:
                nc = metrics_[r['metric']].credit(r, verdicts[i]) if i in verdicts else None
            except ValueError:
                nc = None
            tracks['normal'][i] = nc
            if i in direct:
                tracks['direct'][i] = direct[i][0]
                if nc is None:                    # Direct only fills UNVERIFIED; a normal FAIL stays 0
                    verdicts = {**verdicts, i: direct[i][1]}
                    tracks['used_direct'].append(i)
    clean_direct = {}
    if manifest.get('suite') in ('stage3', 'refinement') and (out / 'direct_trigger.json').is_file():
        # user decision 2026-11-11: Direct Trigger ran the game's own functions and that take's game log is clean
        # (no error / exception lines, no crash) but no frame proves the result -> 50%
        metrics_ = suites.get('stage3').metrics
        clean = direct_clean_runs(out)
        for r in rows:
            i = r['id']
            if r['mode'] == 'static' or metrics_[r['metric']].FORMAT != 'tiered' or i not in verdicts or i not in clean:
                continue
            try:
                c = metrics_[r['metric']].credit(r, verdicts[i])
            except ValueError:
                continue
            if c is None:
                verdicts = {**verdicts, i: {**verdicts[i], '_direct_clean_run': True}}
                clean_direct[i] = clean[i]
    absent = {}
    if manifest.get('suite') in ('stage3', 'refinement') and _direct_book(out / 'direct_trigger.json').get('complete'):
        # Absence = FAIL, only once normal play and all Direct Trigger rounds are done.
        metrics_ = suites.get('stage3').metrics
        tried = tried_checks(out)
        for r in rows:
            i = r['id']
            if r['mode'] == 'static' or metrics_[r['metric']].FORMAT != 'tiered' or i not in verdicts:
                continue
            v = verdicts[i]
            if any(v[x]['status'] == 'HARNESS_ERROR' for x in ('source_existence', 'basic_function', 'result_outcome')):
                continue                                   # tool fault: UNVERIFIED
            try:
                c = metrics_[r['metric']].credit(r, v)
            except ValueError:
                continue
            if c is None and i in tried and not v.get('_direct_clean_run'):
                verdicts = {**verdicts, i: {**v, '_not_observed_fail': True}}
                absent[i] = tried[i]
    return verdicts, tracks, clean_direct, absent


def decorate_result(out, rows, result, manifest, tracks, clean_direct, absent):
    if clean_direct:
        result['direct_clean_run_50'] = {
            'note': 'Direct Trigger ran the game\'s own functions, the take\'s game log has no error / exception / crash, '
                    'but no frame proved the result: 50%', 'checks': clean_direct}
    if absent:
        result['fail_not_observed'] = {
            'note': 'tried (normal-play input sent or Direct Trigger call ran) but the expected behaviour never appeared '
                    'in any event frame or game log, after normal play and all Direct Trigger rounds',
            'checks': absent}
    if tracks is not None:
        vals = lambda d: [v for v in d.values() if v is not None]
        result['tracks'] = {
            'note': 'binary PASS 1 / FAIL 0 / UNVERIFIED; Direct Trigger fills only checks normal play left UNVERIFIED',
            'normal_play': {'decided': len(vals(tracks['normal'])), 'pass': sum(1 for v in vals(tracks['normal']) if v == 1.0)},
            'direct_trigger': {'decided': len(vals(tracks['direct'])), 'pass': sum(1 for v in vals(tracks['direct']) if v == 1.0)},
            'checks_decided_by_direct_trigger': tracks['used_direct'], 'per_check': {
                i: {'normal': tracks['normal'].get(i), 'direct': tracks['direct'].get(i)} for i in tracks['normal']}}
        result['tracks'].update(direct_coverage(out, tracks))
    # Formal dimensions retain judge credits; measurements are diagnostics only.
    if manifest.get('suite') in ('stage3', 'refinement'):
        result['integration_scoring_policy'] = 'judge-only-10-50-100.20261201'
        diagnostics = {}
        for key, file in (('import_presence', 'import_presence.json'),
                          ('legacy_texture_comparison', 'texture_ingame.json')):
            if (out / file).is_file():
                diagnostics[key] = {'source': file, 'formal_score': False,
                                    'data': read_json(out / file)}
        if diagnostics:
            result['integration_diagnostics'] = diagnostics
    summary = state_summary(out, rows)
    if summary:
        result['state_conditioned'] = summary
    return result
