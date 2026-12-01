"""Stage3 refine criteria: one check per refine task of the game.

Original task inputs: ``test_data/eval_data/refinement/task/<GameID>/``
(``mechanic_gamefeel.json``, ``vfx.json``, ``import.json``, 
``initgame.json``). Fixed evaluation checks live separately at
``test_data/rubric/<GameID>/refinement/criteria.json``.
Legacy import acceptance details use ``game_refine/repair_import_collect.json``.

Dimensions (metric keys): ``mechanic``, ``gamefeel``, ``vfx``, ``import``, ``texture``.
Check id = ``selection_id`` (mechanic / gamefeel / vfx), ``import_id``, or
``<import_id>.texture`` (close-view texture check for at most MAX_TEXTURE_CHECKS representative
3D assets per game: scene first, then character-like objects, then task order).
Nothing is game-specific: every game is built by the same rules.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from ..whitebox.core.paths import OUTPUTS, STAGE3_INPUTS, read_json, sha256

VERSION = 'stage3-criteria.v4'          # English fallback text; fixed rubric files retain their own version.
INPUTS = STAGE3_INPUTS
IMPORT_DETAIL = OUTPUTS / 'game_refine' / 'repair_import_collect.json'
FILES = ('mechanic_gamefeel.json', 'vfx.json', 'import.json')
TEXTURED_KINDS = ('3d_object', '3d_scene')          # get a separate close-view texture check
FIXED_RUBRIC = Path(__file__).parents[3] / 'test_data' / 'rubric'


def games() -> list[str]:
    """Discover migrated rubrics and legacy task directories without a legacy dependency."""
    found = {p.parents[1].name for p in FIXED_RUBRIC.glob('*/refinement/criteria.json')}
    if INPUTS.is_dir():
        found.update(p.name for p in INPUTS.iterdir() if p.is_dir() and p.name.startswith('G'))
    return sorted(found)


def _row(ident, metric, mode, group, requirement, **extra):
    return {'id': ident, 'metric': metric, 'mode': mode, 'group': group,
            'requirement': requirement, 'requirement_ids': [], **extra}


def _lines(*pairs) -> str:
    out = []
    for label, value in pairs:
        if value in (None, '', [], {}):
            continue
        if isinstance(value, list):
            value = '\n' + '\n'.join(f'- {v}' for v in value)
        elif isinstance(value, dict):
            value = json.dumps(value, ensure_ascii=False)
        out.append(f'{label}: {value}')
    return '\n'.join(out)


def _import_details() -> dict:
    if not IMPORT_DETAIL.is_file():
        return {}
    rows = [json.loads(line) for line in IMPORT_DETAIL.read_text(encoding='utf-8').splitlines() if line.strip()]
    return {r['import_id']: r for r in rows if r.get('import_id')}


MAX_TEXTURE_CHECKS = 3      # per game: close views are costly; keep it within what a take can actually verify
TEXTURE_ROLES = ('player', 'hero', 'protagonist', 'character', 'enemy', 'boss', 'npc', 'creature')


def texture_targets(imports: list[dict]) -> set:
    """Deterministic, model-independent choice of the few 3D assets that get a texture check:
    the 3D scene(s) first, then character-like objects (player / enemy / NPC ...), then task order."""
    candidates = [t for t in imports if t['asset_kind'] in TEXTURED_KINDS]

    def rank(t):
        target = json.dumps(t.get('target') or {}, ensure_ascii=False).lower() + ' ' + str(t.get('asset_name', '')).lower()
        if t['asset_kind'] == '3d_scene':
            return 0
        return 1 if any(role in target for role in TEXTURE_ROLES) else 2

    ordered = sorted(enumerate(candidates), key=lambda it: (rank(it[1]), it[0]))
    return {t['import_id'] for _, t in ordered[:MAX_TEXTURE_CHECKS]}


def build(game_id: str) -> dict:
    # Prefer fixed rubric if it exists — this is the canonical source for stage3 evaluation
    fixed = FIXED_RUBRIC / game_id / 'refinement' / 'criteria.json'
    if fixed.is_file():
        return read_json(fixed)

    folder = INPUTS / game_id
    if not folder.is_dir():
        raise ValueError(f'{game_id}: no stage3 refine inputs at {folder}')
    rows = []
    for t in read_json(folder / 'mechanic_gamefeel.json'):
        if t['game_id'] != game_id:
            raise ValueError(f'{t["selection_id"]}: belongs to another game')
        mechanic = t['selection_kind'] == 'mechanic'
        rows.append(_row(t['selection_id'], 'mechanic' if mechanic else 'gamefeel',
                         'runtime' if mechanic else 'visual',
                         'mechanic' if mechanic else (t.get('category') or 'gamefeel'),
                         _lines(('Repair goal', t['repair_goal']), ('Test action', t['test_action']),
                                ('Pass condition', t['pass_condition'])),
                         **({} if mechanic else {'requires_temporal_evidence': True})))
    for t in read_json(folder / 'vfx.json'):
        rows.append(_row(t['gamefeel_id'] if 'selection_id' not in t else t['selection_id'], 'vfx', 'visual',
                         t.get('effect_type') or 'vfx',
                         _lines(('Effect goal', t['repair_goal']), ('Acceptance criteria', t.get('acceptance_criteria')),
                                ('Particle system required', t.get('particle_system_required'))),
                         requires_temporal_evidence=True))
    details = _import_details()
    imports = read_json(folder / 'import.json')
    texture_ids = texture_targets(imports)
    for t in imports:
        d = details.get(t['import_id'], {})
        refs = [Path(r if isinstance(r, str) else r.get('path', '')).name for r in t.get('reference_images') or []]
        asset_id = Path(t.get('asset_path') or t['import_id']).name
        rows.append(_row(t['import_id'], 'import', 'visual', t['asset_kind'],
                         _lines(('Import goal', t['import_goal']), ('Asset', f'{t.get("asset_name")} ({t.get("name_zh", "")})'),
                                ('Description', t.get('description')), ('Target attachment', t.get('target')),
                                ('Asset requirements', t.get('asset_requirements')),
                                ('Acceptance criteria', d.get('acceptance_criteria')),
                                ('Trigger contract', d.get('trigger_contract')), ('Motion contract', d.get('motion_contract')),
                                ('Reference images (REF:*_<filename>)', refs)),
                         asset_kind=t['asset_kind'], reference_images=refs, asset_id=asset_id,
                         requires_temporal_evidence=t['asset_kind'] in ('motion', 'audio', 'cg_video'),
                         **({'needs_motion_strip': True} if t['asset_kind'] == 'motion' else {})))
        if t['import_id'] in texture_ids:
            rows.append(_row(t['import_id'] + '.texture', 'texture', 'visual', t['asset_kind'],
                             _lines(('Texture goal', f'After import, {t.get("asset_name")} ({t.get("name_zh", "")}) has correct surface textures and materials'),
                                    ('Description', t.get('description')), ('Asset requirements', t.get('asset_requirements')),
                                    ('Reference images (REF:*_<filename>)', refs),
                                    ('Scope', 'Textures/materials: main color regions, surface patterns, and material appearance match the references and description; '
                                            'no missing textures (plain gray/white/pink default materials), textures on the wrong object, or obvious UV corruption. '
                                            'Slot integration and position are assessed by import checks, not here.')),
                             asset_kind=t['asset_kind'], reference_images=refs, import_id=t['import_id'],
                             asset_id=asset_id))
    # Optional dimension subset for a run (e.g. A3GAME_STAGE3_DIMENSIONS=mechanic,gamefeel,import,texture).
    wanted = [d.strip() for d in os.environ.get('A3GAME_STAGE3_DIMENSIONS', '').split(',') if d.strip()]
    excluded = []
    if wanted:
        excluded = [{'id': r['id'], 'metric': r['metric'], 'reason': 'dimension not in this run'}
                    for r in rows if r['metric'] not in wanted]
        rows = [r for r in rows if r['metric'] in wanted]
    ids = [r['id'] for r in rows]
    if len(ids) != len(set(ids)):
        raise ValueError(f'{game_id}: duplicate refine task ids')
    sources = {f: {'path': str(folder / f), 'sha256': sha256(folder / f)} for f in FILES}
    if IMPORT_DETAIL.is_file():
        sources['import_detail'] = {'path': str(IMPORT_DETAIL), 'sha256': sha256(IMPORT_DETAIL)}
    return {'version': VERSION, 'game_id': game_id, 'criteria': rows, 'excluded': excluded,
            'dimensions': wanted or None, 'sources': sources}


def evaluation_criteria(game_id: str, frozen: dict | None = None) -> dict:
    """Read evaluation checks from the rubric or its frozen run snapshot only."""
    data = frozen if frozen is not None else read_json(FIXED_RUBRIC / game_id / 'refinement' / 'criteria.json')
    if data.get('game_id') != game_id:
        raise ValueError(f'{game_id}: evaluation rubric belongs to another game')
    rows = data['criteria']
    if not isinstance(rows, list) or not rows:
        raise ValueError(f'{game_id}: evaluation rubric has no checks')
    seen = set()
    for row in rows:
        ident = row['id']
        if not isinstance(ident, str) or not ident or ident in seen:
            raise ValueError(f'{game_id}: missing or duplicate rubric check id: {ident}')
        seen.add(ident)
        if row['metric'] not in ('mechanic', 'gamefeel', 'vfx', 'import', 'texture'):
            raise ValueError(f'{game_id}: unsupported rubric metric: {row["metric"]}')
        if not isinstance(row.get('requirement'), str) or not row['requirement'].strip():
            raise ValueError(f'{game_id}: missing requirement for {ident}')
    import_assets(data)
    return data


def import_assets(data: dict) -> dict[str, str]:
    """Required asset identity/kind comes from import checks, never texture checks."""
    required = {}
    for row in data['criteria']:
        if row['metric'] != 'import':
            continue
        asset, kind = row.get('asset_id'), row.get('asset_kind')
        if not isinstance(asset, str) or not asset or Path(asset).name != asset or '\\' in asset:
            raise ValueError(f'{row["id"]}: missing or invalid rubric asset_id')
        if not isinstance(kind, str) or not kind:
            raise ValueError(f'{row["id"]}: missing rubric asset_kind')
        if asset in required and required[asset] != kind:
            raise ValueError(f'{asset}: conflicting rubric asset kinds')
        required[asset] = kind
    return required
