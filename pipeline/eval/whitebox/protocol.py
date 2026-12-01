"""Fixed pilot criteria and deterministic aggregation; never rewrites frozen rubrics."""
from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from pathlib import Path
from statistics import mean

VERSION = "whitebox-eightcol-sol-pilot.v1"
EQUAL_COLUMNS = "eight-columns-equal.v1"
LEGACY_GROUPS = "macro-groups.v1"
COLUMNS = ["Story Completeness", "Mechanic Completeness", "Asset Reservation", "Reference Consistency", "White-box Quality", "Gameness", "Playability", "Code Quality"]
# Fixed BEFORE looking at a model's evaluation. Each atomic check has equal weight
# within a column, except Gameness, whose three groups have equal weight.
_DEFS = [
    ("story.background", 0, "static", "Background", "Delivery documents or in-game text clearly explain the story background, world, or reason for the setting."),
    ("story.identity", 0, "static", "Identity", "The player identity is stated explicitly and matches the task setting."),
    ("story.goal", 0, "static", "Goal", "The player goal and motivation are explained explicitly."),
    ("story.plot", 0, "static", "Plot", "A basic opening and ending or success/failure narrative meet the requirements; S-tier tasks may use a brief opening and do not require a long story."),
    ("mechanic.entry", 1, "runtime", "Entry", "Normal player input moves from the title screen into the controllable training arena; actual state and frames agree."),
    ("mechanic.move", 1, "runtime", "Movement", "Actual movement input moves the player in the scene; a paused state or open panel is not a valid pre-operation state."),
    ("mechanic.hit", 1, "runtime", "Attack", "A normal attack within valid range and facing reduces actual enemy HP. Cross-check input, position/facing, HP before and after, and frames; a missed swing does not count."),
    ("mechanic.dodge", 1, "runtime", "Dodge", "A normal dodge with sufficient stamina produces the expected displacement and consumes the required 15 stamina; do not infer invincibility frames or passing all boundary cases."),
    ("mechanic.pause", 1, "runtime", "Pause", "Normal pause input freezes the timer and gameplay movement, which resume afterward. Use a sufficient observation window; showing a pause menu does not establish that simulation froze."),
    ("mechanic.ending", 1, "runtime", "Ending", "A normal path reaches a win or loss result, and normal restart restores the initial gameplay state; do not directly change HP or invoke result functions."),
    ("asset.placeholder", 2, "static", "Placeholder", "Actual white-box placeholder objects are traceable to scenes or construction code, beyond names in a list."),
    ("asset.binding", 2, "static", "Binding", "Replacement asset paths and loading/instantiation interfaces connect to actual scene construction; declaring nonexistent asset paths is insufficient."),
    ("asset.hook", 2, "static", "Hook", "Actual attachment points or traceable motion/VFX/audio replacement interfaces exist, beyond promises in a contract."),
    ("input.objects", 3, "reference", "Key objects", "The white box represents the scene and key objects from the reference input; detailed assets are not required."),
    ("input.proportions", 3, "reference", "Proportions", "Key object silhouettes and relative proportions broadly match the reference input under white-box standards."),
    ("input.spatial", 3, "reference", "Spatial relationships", "Scene layout, landmarks, and primary spatial relationships match the input; insufficient camera coverage does not justify guessing."),
    ("quality.complete", 4, "visual", "Completeness", "Actual frames contain a recognizable arena, characters, and key interactive objects, without large missing regions or incorrect materials."),
    ("quality.readable", 4, "visual", "Readability", "White-box silhouettes, lighting, and object differentiation make gameplay understandable; polished artwork is not required."),
    ("quality.defects", 4, "visual", "Defects", "Observed views show no obvious intersections, floating objects, occlusion, or severe camera defects; do not generalize this to the entire scene."),
    ("game.layout.hierarchy", 5, "visual", "layout", "The actual UI has a clear information hierarchy that distinguishes primary state from secondary information."),
    ("game.layout.readable", 5, "visual", "layout", "Actual UI text, sizes, contrast, and layout are readable, without obvious occlusion or overlap."),
    ("game.guidance.controls", 5, "visual", "guidance", "The actual game shows or clearly communicates the necessary controls."),
    ("game.guidance.goal", 5, "visual", "guidance", "The actual game makes the goal and next action clear."),
    ("game.feedback.input", 5, "runtime", "feedback", "At least one triggered core input has clear, corresponding visual feedback, supported by frames before and after the operation."),
    ("game.feedback.event", 5, "runtime", "feedback", "At least one actual key event (such as a hit, damage, or phase change) produces corresponding visual feedback. Do not infer an event that was not observed; do not evaluate audio or haptics when they were not captured."),
    ("play.import", 6, "import", "Import", "Actual engine import and script compilation succeed in this run without product parsing or compilation errors; this does not establish a successful native platform export."),
    ("play.launch", 6, "runtime", "Launch", "This run actually loads the main project scene and continuously produces valid game frames without blocking product errors."),
    ("play.operate", 6, "runtime", "Operability", "This run enters gameplay through normal input and shows actual control responses, beyond merely opening a window."),
    ("code.organization", 7, "static", "Organization", "Source is organized by responsibility, and core flows and dependencies are traceable; cite actual code."),
    ("code.clarity", 7, "static", "Clarity", "Naming, state management, and duplicated logic in core source have no defects that substantially impair understanding; this is not a TODO scan."),
    ("code.extension", 7, "static", "Extensibility", "Asset replacement, parameter changes, and mechanic extensions have clear boundaries or interfaces; file counts alone do not establish this."),
]


def criteria():
    return [{"id": i, "column": COLUMNS[c], "mode": m, "group": g, "requirement": t} for i, c, m, g, t in _DEFS]


def dump(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_lines(path: Path):
    if not path.is_file():
        return []
    rows = []
    for number, text in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not text.strip():
            continue
        try:
            rows.append(json.loads(text))
        except json.JSONDecodeError as exc:
            # Preserve the original stream; never repair interleaved writers.
            raise ValueError(f'invalid JSONL at {path}:{number}: {exc}; raw bytes preserved') from exc
    return rows


def checked_path(root: Path, relative: str):
    p = (root / relative).resolve()
    if Path(relative).is_absolute() or not p.is_relative_to(root.resolve()) or not p.is_file():
        raise ValueError(f"invalid evidence path: {relative}")
    return p


def _valid_timestamp(value):
    # bool is an int subclass; NaN/Infinity and negative offsets are not clocks.
    return (type(value) in (int, float) and value >= 0
            and (not isinstance(value, float) or math.isfinite(value)))


def validate_judgments(raw: dict, manifest: dict, root: Path, specs=None):
    """Validate provenance/coverage, not semantic truth. Unproved claims score zero."""
    index = {e["id"]: e for e in manifest["items"]}
    # Verify source hashes BEFORE considering claims.
    for item in index.values():
        if sha(checked_path(root, item["path"])) != item["sha256"]:
            raise ValueError(f"evidence was modified: {item['id']}")
    entries = raw.get("checks", [])
    counts = Counter(x.get("id") for x in entries)
    if any(n != 1 for n in counts.values()):
        raise ValueError("duplicate judgment IDs")
    specs = criteria() if specs is None else specs
    allowed = {c['id'] for c in specs}
    if set(counts) - allowed:
        raise ValueError("unexpected judgment ID")
    candidates = {x['id']: x for x in entries}
    file_lines = {}
    validated = []
    for spec in specs:
        row = candidates.get(spec['id'], {})
        status = row.get('status', 'UNVERIFIED')
        if status not in {'PASS', 'FAIL', 'UNVERIFIED'}:
            raise ValueError(f"invalid status {status}")
        refs = row.get('evidence', [])
        problems = []
        if status in {'PASS', 'FAIL'} and not refs:
            problems.append('no evidence references')
        types = set()
        times = []
        action_times = []
        frame_times = []
        state_times = []
        clocks = set()
        multisession = manifest.get('clock') == 'independent_role_local_monotonic'
        session_times = {}

        def record_time(value, item, trace_row=None):
            if not _valid_timestamp(value):
                problems.append('invalid evidence timestamp')
                return False
            # Inherit only declared provenance; never convert unrelated clocks.
            labels = [manifest.get('clock'), item.get('clock')]
            if trace_row is not None:
                labels.append(trace_row.get('clock'))
            declared = [label for label in labels if label is not None]
            if any(not isinstance(label, str) or not label.strip() for label in declared):
                problems.append('invalid evidence clock')
                return False
            clocks.update(declared or [None])
            session = None
            if multisession:
                session = (trace_row or item).get('session_id') or item['id'].split(':',1)[0]
                if session not in {'A','B'}:
                    problems.append('missing native evidence session')
                    return False
            bucket = session_times.setdefault(session, {'action':[], 'state':[], 'frame':[], 'times':[]})
            if item['type']=='action':
                if trace_row is not None and trace_row.get('sent') is True and trace_row.get('kind') not in {'release','wait'}:
                    bucket['action'].append(value)
            else:bucket['times'].append(value)
            if item['type'] in {'state','frame'}:bucket[item['type']].append(value)
            if item['type'] == 'action':
                if trace_row is not None and trace_row.get('sent') is True and trace_row.get('kind') not in {'release','wait'}:
                    action_times.append(value)
            else:
                times.append(value)
            if item['type'] == 'state':state_times.append(value)
            if item['type'] == 'frame':
                frame_times.append(value)
            return True

        for ref in refs:
            item = index.get(ref.get('id'))
            if item is None:
                problems.append('unknown evidence ID')
                continue
            types.add(item['type'])
            if item['type'] == 'frame':
                record_time(item.get('t_ms'), item)
                continue
            if item['type'] == 'reference':
                continue
            # Every other file citation uses ORIGINAL physical line numbers,
            # including events and new/unknown text evidence channel types.
            if item['path'] not in file_lines:
                file_lines[item['path']] = checked_path(root, item['path']).read_text(errors='replace').splitlines()
            lines = file_lines[item['path']]
            lo, hi = ref.get('line_start'), ref.get('line_end')
            trace = item['type'] in {'state', 'action', 'event'}
            if not (type(lo) is int and type(hi) is int and 1 <= lo <= hi <= len(lines)):
                problems.append('invalid trace range' if trace else 'invalid line range')
                continue
            if trace:
                previous = {}
                for line in lines[lo-1:hi]:
                    try:
                        trace_row = json.loads(line)
                    except (ValueError, TypeError):
                        problems.append('invalid trace row')
                        continue
                    if not isinstance(trace_row, dict):
                        problems.append('invalid trace row')
                        continue
                    value = trace_row.get('t_ms')
                    if record_time(value, item, trace_row):
                        session=trace_row.get('session_id') if multisession else None
                        if session in previous and value < previous[session]:
                            problems.append('non-monotonic trace clock')
                        previous[session] = value
        if len(clocks) > 1:
            problems.append('incompatible or missing evidence clocks')
        mode = spec['mode']
        if status in {'PASS', 'FAIL'}:
            if mode == 'static' and not types & {'source', 'document'}:
                problems.append('static claim without source')
            if mode in {'visual', 'reference'} and 'frame' not in types:
                problems.append('visual claim without delivered runtime frame')
            if mode == 'reference' and 'reference' not in types:
                problems.append('reference comparison without delivered reference')
            if spec.get('requires_temporal_evidence'):
                if not any(len(set(v['frame']))>=2 and (v['state'] or v['action']) for v in session_times.values()):
                    problems.append('temporal visual claim needs multiple frames and actual trace')
                if row.get('preconditions_met') is not True or row.get('observation_complete') is not True:
                    problems.append('temporal visual trigger/window not established')
            if mode == 'runtime':
                if spec['id']=='play.launch':
                    if not types & {'state', 'frame'} or 'log' not in types:
                        problems.append('launch needs actual scene observation and engine log')
                elif 'action' not in types or not types & {'state', 'frame'}:
                    problems.append('runtime claim needs actual input and outcome')
                if status=='PASS' and spec['id']!='play.launch':
                    if not any(len(set(v['state']))>=2 and any(min(v['state'])<=t<=max(v['state']) for t in v['action']) for v in session_times.values()):
                        problems.append('dynamic PASS needs actual action and before/after delivered state')
                if row.get('preconditions_met') is not True:
                    problems.append('trigger preconditions not established')
                if not any(len(set(v['times']))>=2 and (spec['id']=='play.launch' or any(min(v['times'])<=t<=max(v['times']) for t in v['action'])) for v in session_times.values()):
                    problems.append('no synchronized before/action/after window')
                if row.get('observation_complete') is not True:
                    problems.append('observation window incomplete')
                if spec['id'] in {'mechanic.hit', 'game.feedback.input', 'game.feedback.event'}:
                    if not any(len(set(v['frame']))>=2 and any(min(v['frame'])<=t<=max(v['frame']) for t in v['action']) for v in session_times.values()):
                        problems.append('visual response needs synchronized before/after frames')
            if mode == 'import' and 'log' not in types:
                problems.append('import claim without actual import log')
            if status == 'FAIL' and not row.get('counterexample'):
                problems.append('FAIL requires actual counterexample')
        if spec.get('execution_tiers') in {'whitebox-mechanic10-50-100.v1', 'whitebox-mechanic10-50-100.v2'}:
            from .endpoint_sparse import execution_schema
            from .codex import validate_schema
            validate_schema(row.get('execution'), execution_schema())
            if status == 'PASS' and not set(manifest.get('endpoint_frames', {}).get(spec['id'], [])) & {ref['id'] for ref in refs}:
                problems.append('complete endpoint frame missing')
            if status == 'PASS' and row['execution']['status'] != 'NORMAL':
                problems.append('complete PASS requires observed normal execution')
            if spec.get('execution_tiers') == 'whitebox-mechanic10-50-100.v2':
                from .endpoint_sparse import endpoint_verification_schema
                verify = row.get('endpoint_verification')
                validate_schema(verify, endpoint_verification_schema())
                contract = manifest.get('endpoint_contracts', {}).get(spec['id'], {})
                rubric = contract.get('rubric', {})
                if status == 'PASS' and (not contract or not verify['last_action_completed']
                        or not verify['stable_result'] or not verify['reason'].strip()
                        or any(len(verify[key]) != len(rubric.get(key, [])) or not all(verify[key])
                               for key in ('visible_conditions','state_event_conditions'))):
                    problems.append('complete endpoint obligations or stable final action not verified')
                if status == 'PASS' and not problems:
                    from .endpoint_sparse import observation_support
                    observed, endpoint = observation_support(root, {'scoring_policy':{'version':spec['execution_tiers']}}, {**row, **spec})
                    if not observed or not endpoint:
                        problems.append('complete endpoint final action or stable frame lacks actual execution support')
        if problems:
            status = 'UNVERIFIED'
        validated.append({**row, **spec, 'status': status,
                          'score': 1 if status == 'PASS' else 0,
                          'validation_issues': problems})
    return validated


def aggregate(rows: list[dict], *, valid: bool, method: str, protocol=VERSION, scope=None, aggregation=EQUAL_COLUMNS):
    if aggregation not in {EQUAL_COLUMNS, LEGACY_GROUPS}:
        raise ValueError("unknown aggregation rule")
    from .asset_reservation import coverage as asset_coverage
    by_col = {}
    for col in COLUMNS:
        group = [r for r in rows if r['column'] == col]
        if not valid:
            score = None
        elif col == COLUMNS[1] and protocol == 'whitebox-eightcol-batch-expanded.v4':
            endpoints = {}
            for row in group:
                endpoint = row.get('endpoint_id')
                weight = row.get('endpoint_weight')
                atom_weight = row.get('atom_weight')
                if not endpoint or not isinstance(weight, (int, float)) or weight <= 0 or not isinstance(atom_weight, (int, float)) or atom_weight <= 0:
                    raise ValueError('v4 mechanic atom is missing valid preregistered weights')
                endpoints.setdefault(endpoint, {'weight': weight, 'atoms': []})
                if endpoints[endpoint]['weight'] != weight:
                    raise ValueError('inconsistent endpoint weight')
                endpoints[endpoint]['atoms'].append(row)
            endpoint_scores = []
            for endpoint, data in endpoints.items():
                weights = [r['atom_weight'] for r in data['atoms']]
                if not math.isclose(sum(weights), 1.0, rel_tol=0, abs_tol=1e-9):
                    raise ValueError(f'v4 atom weights do not normalize for {endpoint}')
                endpoint_scores.append((data['weight'], 100 * sum(r['score'] * r['atom_weight'] for r in data['atoms'])))
            score = (sum(w * s for w, s in endpoint_scores) / sum(w for w, _ in endpoint_scores)) if endpoint_scores else 0.0
        elif col == 'Gameness':
            score = 100 * mean(mean(r['score'] for r in group if r['group'] == g) for g in ['layout', 'guidance', 'feedback'])
        else:
            score = 100 * mean(r['score'] for r in group)
        by_col[col] = {'score': round(score, 2) if score is not None else None,
                       'counts': dict(Counter(r['status'] for r in group)), 'checks': len(group)}
        if col == COLUMNS[2]:
            covered = asset_coverage(group)
            if covered is not None:
                by_col[col]['coverage'] = covered
    overall = None
    if valid:
        if aggregation == EQUAL_COLUMNS:
            overall = round(mean(by_col[n]['score'] for n in COLUMNS), 2)
        else:
            c = mean(by_col[n]['score'] for n in COLUMNS[:3])
            q = mean(by_col[n]['score'] for n in COLUMNS[3:5])
            overall = round(mean([c, q, by_col['Gameness']['score'], by_col['Playability']['score']]), 2)
    result = {'protocol': protocol, 'method': method, 'valid': valid,
            'aggregation': aggregation, 'code_in_total': aggregation == EQUAL_COLUMNS,
            'scope': scope or 'G001 pilot; six predeclared mechanic smoke checks, NOT full frozen mechanism correctness',
            'score_semantics': 'budget-bounded verified completion; UNVERIFIED=0; harness errors invalidate the run',
            'native_export_tested': False, 'audio_judged': False,
            'columns': by_col, 'overall_score': overall,
            'status_counts': dict(Counter(r['status'] for r in rows)), 'checks': rows}
    if protocol == 'whitebox-eightcol-batch-expanded.v4':
        mechanics = [r for r in rows if r['column'] == COLUMNS[1]]
        counts = Counter(r['status'] for r in mechanics)
        result['mechanic_evidence_coverage'] = {
            'total_atoms': len(mechanics), 'pass': counts['PASS'], 'fail': counts['FAIL'],
            'unverified': counts['UNVERIFIED'],
            'coverage_rate': round((counts['PASS'] + counts['FAIL']) / len(mechanics), 4) if mechanics else 0.0,
            'fail_rate': round(counts['FAIL'] / len(mechanics), 4) if mechanics else 0.0,
            'unverified_rate': round(counts['UNVERIFIED'] / len(mechanics), 4) if mechanics else 0.0,
            'semantics': 'FAIL and UNVERIFIED each contribute 0; UNVERIFIED is not an established product defect.'}
    return result



def write_operation_report(root: Path, plan: dict):
    """Human-readable view of the same frozen plan; never execution proof."""
    lines = ['# Sol operation report (plan)', '',
             'This file is generated deterministically from sol_plan.json and does not establish that tests have run or passed. See runtime/execution.json for actual results.', '',
             plan['summary'], '', '## Static findings', '', plan['static_findings'], '',
             f"Maximum runtime budget: {plan['max_duration_ms']} ms.", '']
    for probe in plan['probes']:
        lines += [f"## {probe['id']}", '', probe['purpose'], '',
                  'Checks: ' + ', '.join(probe['criterion_ids']), '',
                  'Preconditions: `' + json.dumps(probe['preconditions'], ensure_ascii=False) + '`', '',
                  '| Step | Type | Input | Duration/timeout ms | Observation condition |',
                  '|---|---|---|---|---|']
        for step in probe['steps']:
            condition = ''
            if step['kind'] in {'wait_until', 'move_until'}:
                condition = f"{step['watch']} {step['op']} {step['target_watch'] or step['value']}"
            if step['kind'].startswith('mouse_'):
                physical = json.dumps({key: step[key] for key in
                    ('x', 'y', 'to_x', 'to_y', 'button', 'delta_x', 'delta_y')
                    if key in step}, ensure_ascii=False, sort_keys=True)
            else:
                physical = step.get('key', '')
            physical = physical.replace('|', '\\|')
            lines.append(f"| {step['id']} | {step['kind']} | {physical} | {step['duration_ms']}/{step.get('timeout_ms', 0)} | {condition} |")
        lines.append('')
    (root/'operation_report.md').write_text('\n'.join(lines), encoding='utf-8')

def write_report(root: Path, report: dict):
    dump(root / 'scores.json', report)
    names = COLUMNS + ['Total']
    values = [report['columns'][n]['score'] for n in COLUMNS] + [report['overall_score']]
    cell = lambda x: 'INVALID' if x is None else f'{x:.2f}'
    formula = ('Total = (Story Completeness + Mechanic Completeness + Asset Reservation + Reference Consistency + White-box Quality + Gameness + Playability + Code Quality) / 8. Each column has weight 1/8.'
               if report.get('aggregation', LEGACY_GROUPS) == EQUAL_COLUMNS else
               'Legacy formula: total = mean(mean(story, mechanics, asset reservation), mean(reference consistency, white-box quality), Gameness, Playability). Code Quality is excluded.')
    lines = ['# White-box eight-dimension pilot evaluation', '', f"Protocol: `{report['protocol']}`; valid run: {report['valid']}",
             '', '**This measures completion verified within budget, not accuracy on the full frozen benchmark. UNVERIFIED scores 0; a harness error invalidates the entire run.**',
             'The mechanic dimension samples six fixed checks; story, assets, and code use static evidence. The Playability import check does not validate native exported packages; audio and haptics are not evaluated.', '',
             '| Method | ' + ' | '.join(names) + ' |', '|---|' + '---|' * len(names),
             '| ' + report['method'] + ' | ' + ' | '.join(cell(v) for v in values) + ' |', '',
             formula, '']
    if report.get('judge_summary'):
        lines.extend([report['judge_summary'], ''])
    if report.get('limitations'):
        lines.extend(['Scope and limitations:', ''] + ['- ' + x for x in report['limitations']] + [''])
    asset = report['columns'][COLUMNS[2]].get('coverage')
    if asset:
        lines.extend(['Asset Reservation: check the corresponding slot for each requirement; ' + f"{asset['reserved']}/{asset['required']} bindings verified.",
                      '', '| Category | Valid slots / requirements | Coverage |', '|---|---:|---:|'])
        for kind, group in asset['by_kind'].items():
            lines.append(f"| {kind} | {group['reserved']}/{group['required']} | {group['score']:.2f}% |")
        lines.extend(['', 'All items in the dimension are equally weighted by frozen requirements; category subtotals receive no extra weight. Frozen compound VFX requirements retain their original conditions.', ''])
    lines.extend(['## Evidence by check', ''])
    for r in report['checks']:
        lines.extend([f"### {r['id']} — {r['status']}", r['requirement'], '', r.get('reason', 'No judgment returned'), ''])
        if r.get('frozen_subcheck_id'):
            lines.append(f"- Frozen source: `{r['frozen_assertion_id']}` / `{r['frozen_subcheck_id']}`; requirements: {', '.join(r.get('requirement_ids', []))}")
        for e in r.get('evidence', []):
            lines.append(f"- `{e['id']}` lines {e.get('line_start')}–{e.get('line_end')}: {e.get('observation', '')}")
        if r.get('validation_issues'):
            lines.append('- Validation downgrade: ' + '; '.join(r['validation_issues']))
        lines.append('')
    (root / 'report.md').write_text('\n'.join(lines), encoding='utf-8')
