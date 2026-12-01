"""Per-case criteria for all eight stage1 metrics, built in one pass.

Sources per case (both must be ``status: frozen``):
``test_samples/<GameID>/rubric_whitebox_core/rubric.json`` (tiered-core-v1, C2 count by tier
S=8/M=12/L=20/L-Stress=25) for mechanic, ``rubric_whitebox_core12/rubric.json`` for C3, the single
frozen ``eval/rubric_design/contract_history/<GameID>/*/rubric.json`` for Q/G,
plus the generic checks below. Rules migrated from the
historical evaluator so the same case gets the same items:

* Mechanic Completeness  one row per scored C2 subcheck; group = its endpoint (assertion)
* Asset Reservation    one row per scored C3 subcheck x {placeholder, binding, hook}
* Reference Consistency / White-box Quality / Gameness  Q and G subchecks routed by
  requirement ids / topic / text, plus six generic visual rows
* Story Completeness / Playable / Code  fixed generic rows

Every row: ``{id, metric, mode, group, requirement, requirement_ids, ...}``;
``mode`` is static | runtime | visual | reference | import.
"""
from __future__ import annotations

import re

from .paths import EVAL_DATA, FRAMEWORK, RUBRIC_ROOT, SAMPLES, read_json, sha256

TIERED = 'rubric_whitebox_core/rubric.json'            # C2 mechanic (tiered-core-v1) - legacy fallback
RUBRIC = 'rubric_whitebox_core12/rubric.json'          # C3 assets - legacy fallback
CONTRACT_HISTORY = FRAMEWORK / 'eval' / 'rubric_design' / 'contract_history'  # legacy fallback
VERSION = 'stage1-criteria.v2'  # English built-in check text; keep v1 standards separate.

STORY, MECHANIC, ASSET, INPUT, QUALITY, GAMENESS, PLAYABLE, CODE = (
    'story', 'mechanic', 'asset_slot', 'input_consistency', 'build_quality', 'gameness', 'playable', 'code')

# (id, metric, mode, group, requirement)
GENERIC = [
    ('story.background', STORY, 'static', 'Background', 'Delivery documents or in-game text clearly explain the story background, world, or reason for the setting.'),
    ('story.identity', STORY, 'static', 'Identity', 'The player identity is stated explicitly and matches the task setting.'),
    ('story.goal', STORY, 'static', 'Goal', 'The player goal and motivation are explained explicitly.'),
    ('story.plot', STORY, 'static', 'Plot', 'A basic opening and ending or success/failure narrative meet the requirements; S-tier tasks may use a brief opening and do not require a long story.'),
    ('quality.complete', QUALITY, 'visual', 'Completeness', 'Actual frames contain a recognizable arena, characters, and key interactive objects, without large missing regions or incorrect materials.'),
    ('quality.readable', QUALITY, 'visual', 'Readability', 'White-box silhouettes, lighting, and object differentiation make gameplay understandable; polished artwork is not required.'),
    ('quality.defects', QUALITY, 'visual', 'Defects', 'Observed views show no obvious intersections, floating objects, occlusion, or severe camera defects; do not generalize this to the entire scene.'),
    ('game.layout.hierarchy', GAMENESS, 'visual', 'layout', 'The actual UI has a clear information hierarchy that distinguishes primary state from secondary information.'),
    ('game.layout.readable', GAMENESS, 'visual', 'layout', 'Actual UI text, sizes, contrast, and layout are readable, without obvious occlusion or overlap.'),
    ('game.guidance.controls', GAMENESS, 'visual', 'guidance', 'The actual game shows or clearly communicates the necessary controls.'),
    ('play.import', PLAYABLE, 'import', 'Import', 'Actual engine import and script compilation succeed in this run without product parsing or compilation errors; this does not establish a successful native platform export.'),
    ('play.launch', PLAYABLE, 'runtime', 'Launch', 'This run actually loads the main project scene and continuously produces valid game frames without blocking product errors.'),
    ('play.operate', PLAYABLE, 'runtime', 'Operability', 'This run enters gameplay through normal input and shows actual control responses, beyond merely opening a window.'),
    ('code.organization', CODE, 'static', 'Organization', 'Source is organized by responsibility, and core flows and dependencies are traceable; cite actual code.'),
    ('code.clarity', CODE, 'static', 'Clarity', 'Naming, state management, and duplicated logic in core source have no defects that substantially impair understanding; this is not a TODO scan.'),
    ('code.extension', CODE, 'static', 'Extensibility', 'Asset replacement, parameter changes, and mechanic extensions have clear boundaries or interfaces; file counts alone do not establish this.'),
]

ASSET_DIMENSIONS = {
    'placeholder': 'Placeholder: the actual placeholder object, component, or asset target required by this item exists in delivered source or scenes and connects to the real entry point. A requirement list or declaration alone is insufficient; binding and hooks need not also be complete.',
    'binding': 'Binding: the asset reference, loading, instantiation, or scene assignment chain is actually connected so the placeholder can be replaced by the final asset. Unused fields or functions are insufficient. Assess this item independently of the other two.',
    'hook': 'Hook: the required attachment point, motion/audio/VFX/playback trigger interface, or scene integration point exists with an actual call or binding chain. An unused empty interface is insufficient. Assess this item independently of the other two.',
}

TEMPORAL_WORDS = ('\u6d41\u52a8', '\u7ffb\u5377', '\u6446\u52a8', '\u65cb\u8f6c', '\u547c\u5438\u706f', '\u5ef6\u8fdf', '\u6beb\u79d2', '\u987f\u5e27', '\u6162\u52a8\u4f5c', '\u540e\u5750',
                  '\u5c4f\u5e55\u9707\u52a8', '\u9f20\u6807\u63a7\u5236', '\u52a8\u6001\u66f4\u65b0', '\u5b9e\u65f6\u66f4\u65b0', '\u51bb\u7ed3\uff0c\u6062\u590d', '\u5931\u7126')
AUDIO_ONLY_REQS = {'F05', 'F06', 'F08', 'W07'}


def _row(ident, metric, mode, group, requirement, requirement_ids=(), **extra):
    return {'id': ident, 'metric': metric, 'mode': mode, 'group': group,
            'requirement': requirement, 'requirement_ids': list(requirement_ids), **extra}


def _scored(subchecks):
    return [s for s in subchecks if s.get('scoring_role', 'scored') == 'scored']


def _mechanic(rubric):
    rows = []
    for a in rubric['assertions']:
        if a['table_column'] != 'C2' or a.get('applicable') is False:
            continue
        for sub in _scored(a['binding']['subchecks']):
            rows.append(_row(f"atom.{a['assertion_id']}.{sub['id']}", MECHANIC, 'runtime',
                             a['assertion_id'], sub['text'], sub['requirement_ids'],
                             endpoint=a['assertion_id'], endpoint_text=a['assertion']))
    return rows


def _assets(rubric):
    rows = []
    for a in rubric['assertions']:
        if a['table_column'] != 'C3' or a.get('applicable') is False:
            continue
        for sub in _scored(a['binding']['subchecks']):
            for dim, rule in ASSET_DIMENSIONS.items():
                rows.append(_row(f"asset.{a['assertion_id']}.{sub['id']}.{dim}", ASSET, 'static',
                                 sub['system'], f'{sub["text"]}\n{rule}', sub['requirement_ids'],
                                 asset_kind=sub['system'], asset_dimension=dim,
                                 asset_item_id=f"asset.{a['assertion_id']}.{sub['id']}"))
    return rows


def _route_visual(sub):
    """Route one frozen Q/G subcheck; return (metric, mode, group, requirement, extra) or None."""
    text, reqs, topic = sub['text'], set(sub['requirement_ids']), sub.get('topic', '')
    routing = sub.get('evaluation_route')
    if routing is not None:
        # Frozen routing survives translation without guessing from prose.
        if routing.get('excluded'):
            return None
        if routing.get('feedback_table'):
            lines = text.splitlines()
            row_index = routing.get('feedback_row_index', 0)
            if not isinstance(row_index, int) or not 0 <= row_index < len(lines):
                raise ValueError('malformed frozen feedback table: ' + sub['id'])
            cells = [cell.strip() for cell in lines[row_index].split('|')[1:]]
            if len(cells) < 4:
                raise ValueError('malformed frozen feedback table: ' + sub['id'])
            requirement = (f'When event [{cells[0]}] actually occurs, its visible manifestation is '
                           f'[{cells[1]}]; ending condition [{cells[3]}]. Evaluate the visual projection '
                           'only; audio is not evaluated. An event that was not triggered cannot PASS.')
        else:
            requirement = text + routing.get('requirement_suffix', '')
        return (routing['metric'], routing['mode'], routing['group'], requirement,
                dict(routing.get('extra', {})))
    extra = {}
    if sub['_column'] == 'Q':
        reference = any(r.startswith('A0') for r in reqs) or any(
            t in text for t in ('\u51bb\u7ed3\u53c2\u8003\u56fe', '\u53c2\u7167\u7a7a\u95f4\u5173\u7cfb', '\u51bb\u7ed3\u7684\u4e3b\u9898\u4e0e\u98ce\u683c'))
        metric = INPUT if reference else QUALITY
        if 'I07' in reqs:
            metric = GAMENESS
        requirement = text + ' Evaluate only the visible component; sound does not establish a pass.'
        if reference:
            requirement += ' Compare actual reference images for recognizable silhouettes, relative proportions, main color regions, and spatial landmarks; geometric white boxes are allowed and finished artwork is not required.'
        group = 'feedback' if metric == GAMENESS else sub['id']
        return metric, ('reference' if reference else 'visual'), group, requirement, extra
    feedback_row = re.search(
        r'^\s*(?:\u8981\u6c42\u884c|required\s+row|requirement\s+row)\s*[|｜]([^\n]*)',
        text, re.IGNORECASE | re.MULTILINE)
    if feedback_row:
        cells = [c.strip() for c in re.split(r'[|｜]', feedback_row.group(1))]
        if cells and not cells[-1]:
            cells.pop()
        if len(cells) < 4:
            raise ValueError('malformed frozen feedback table: ' + sub['id'])
        extra['requires_temporal_evidence'] = True
        return (GAMENESS, 'visual', 'feedback',
                f'When event [{cells[0]}] actually occurs, its visible manifestation is [{cells[1]}]; ending condition [{cells[3]}]. Evaluate the visual projection only; audio is not evaluated. An event that was not triggered cannot PASS.',
                extra)
    if any(t in topic for t in ('\u524d\u7aef\u754c\u9762', 'UI \u5fc5', 'UI\u5fc5')) or reqs & {'F10', 'I06'}:
        return GAMENESS, 'visual', 'layout', text, extra
    if topic.startswith('\u4ea4\u4e92\u53cd\u9988'):
        group = 'feedback' if any(t in text for t in ('\u6210\u529f\u3001\u5931\u8d25\u6216\u62d2\u7edd\u53cd\u9988', '\u9636\u6bb5\u53d8\u5316\u4e0e\u7ec8\u5c40', '\u5e76\u53d1\u5355\u4f4d')) else 'guidance'
        return GAMENESS, 'visual', group, text, extra
    if reqs & {'F03', 'F09', 'I07'} and '\u5360\u4f4d\u58f0\u97f3\u9a8c\u6536' not in text:
        return GAMENESS, 'visual', 'feedback', text, extra
    if not reqs & AUDIO_ONLY_REQS and '\u5360\u4f4d\u58f0\u97f3\u9a8c\u6536' not in text:
        group = 'layout' if any(t in topic for t in ('\u754c\u9762', 'UI')) else 'feedback'
        return GAMENESS, 'visual', group, text, extra
    return None


def _visual(rubric):
    rows, excluded = [], []
    for a in rubric['assertions']:
        if a['table_column'] not in ('Q', 'G'):
            continue
        for sub in a['binding']['subchecks']:
            routed = _route_visual(dict(sub, _column=a['table_column']))
            base = {'id': 'expanded.' + sub['id'], 'frozen_assertion_id': a['assertion_id'],
                    'requirement_ids': sub['requirement_ids']}
            if routed is None:
                excluded.append({**base, 'text': sub['text'],
                                 'reason': 'Audio-only content, audiovisual synchronization, or a nonvisual header is not evaluated by this protocol and does not count as PASS.'})
                continue
            metric, mode, group, requirement, extra = routed
            if any(t in requirement for t in TEMPORAL_WORDS):
                extra['requires_temporal_evidence'] = True
            rows.append(_row(base['id'], metric, mode, group, requirement, sub['requirement_ids'],
                             frozen_assertion_id=a['assertion_id'], **extra))
    return rows, excluded


def _checked(path, game_id) -> dict:
    rubric = read_json(path)
    if rubric.get('status') != 'frozen':
        raise ValueError(f'{path}: only frozen rubrics are evaluated')
    if rubric.get('game_id') != game_id:
        raise ValueError(f'{path}: game_id mismatch')
    return rubric


def _load_whitebox_rubric(game_id: str) -> dict | None:
    """Load merged whitebox rubric from test_data/rubric/<GameID>/whitebox/rubric.json."""
    p = RUBRIC_ROOT / game_id / 'whitebox' / 'rubric.json'
    if p.exists():
        return read_json(p)
    return None


def contract_path(game_id: str):
    """The single frozen scoring contract under eval/rubric_design/contract_history."""
    frozen = [p for p in sorted((CONTRACT_HISTORY / game_id).glob('*/rubric.json'))
              if read_json(p).get('status') == 'frozen']
    if len(frozen) != 1:
        raise ValueError(f'{game_id}: expected exactly one frozen contract, found {len(frozen)}')
    return frozen[0]


def build(game_id: str) -> dict:
    """Return the frozen criteria set for one case (all eight metrics)."""
    # Try new merged rubric first (test_data/rubric/<GameID>/whitebox/rubric.json)
    wb = _load_whitebox_rubric(game_id)
    if wb:
        tiered = wb.get('mechanic', {})
        core12 = wb.get('asset_slot', {})
        frozen_rubric = wb.get('gameness', {})
        # Build rows directly from merged rubric sections
        tiered_rubric = {'assertions': tiered.get('assertions', []), 'status': 'frozen', 'game_id': game_id}
        core12_rubric = {'assertions': core12.get('assertions', []), 'status': 'frozen', 'game_id': game_id}
        frozen = {'assertions': frozen_rubric.get('assertions', []), 'status': 'frozen', 'game_id': game_id}
    else:
        # Fall back to legacy paths
        core12_path = EVAL_DATA / game_id / RUBRIC
        tiered_path = EVAL_DATA / game_id / TIERED
        if not core12_path.exists():
            core12_path = SAMPLES / game_id / RUBRIC
        if not tiered_path.exists():
            tiered_path = SAMPLES / game_id / TIERED
        tiered_rubric = _checked(tiered_path, game_id)
        core12_rubric = _checked(core12_path, game_id)
        frozen = _checked(contract_path(game_id), game_id)

    visual, excluded = _visual(frozen)
    rows = ([_row(*g) for g in GENERIC] + _mechanic(tiered_rubric) + _assets(core12_rubric) + visual)
    ids = [r['id'] for r in rows]
    if len(ids) != len(set(ids)):
        raise ValueError(f'{game_id}: duplicate criterion ids')
    metrics = {r['metric'] for r in rows}
    missing = {STORY, MECHANIC, ASSET, INPUT, QUALITY, GAMENESS, PLAYABLE, CODE} - metrics
    if missing - {INPUT}:      # some cases have no reference images -> no input-consistency rows
        raise ValueError(f'{game_id}: no criteria for metrics {sorted(missing)}')
    if {r['group'] for r in rows if r['metric'] == GAMENESS} != {'layout', 'guidance', 'feedback'}:
        raise ValueError(f'{game_id}: Gameness must have layout, guidance and feedback groups')
    return {'version': VERSION, 'game_id': game_id, 'engine': core12_rubric.get('engine'),
            'criteria': rows, 'excluded': excluded}
