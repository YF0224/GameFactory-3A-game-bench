#!/usr/bin/env python3
"""Report recorded dimension scores for stages 1, 2, and 3 without new model calls."""
import json
from collections import defaultdict
from contextlib import contextmanager
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
if __package__:
    from .common import collect, markdown, parser
else:
    from common import collect, markdown, parser


def asset_kind(row):
    """Group tables by modality so unrelated score columns never mix."""
    if any(k.startswith('motion.') for k in row['metrics']):
        return 'Motion'
    kind = {'3d_object': '3D Object', '3d_scene': '3D Scene', 'audio': 'Audio',
            'cg_video': 'CG Video', 'motion': 'Motion'}.get(row.get('kind'))
    if kind:
        return kind
    ident = row['asset'].lower()
    for token, label in (('_scene_', '3D Scene'), ('_obj_', '3D Object'),
                         ('_cg_', 'CG Video'), ('_sfx_', 'Audio'),
                         ('_bgm_', 'Audio'), ('_vo_', 'Audio'), ('_mot_', 'Motion')):
        if token in ident:
            return label
    return 'Other Assets'


def paper_metrics(row, kind):
    """Choose the requested main columns; keep other saved metrics diagnostic."""
    m = row['metrics']
    missing = {'score': None, 'status': 'UNVERIFIED'}
    if kind == 'Motion':
        return {label: m.get('motion.' + axis + ' (1–5)', missing)
                for axis, label in [('requirement_match', 'Req. (1–5)'),
                                    ('game_match', 'Game (1–5)'),
                                    ('aesthetic_plausibility', 'Nat. & Plaus. (1–5)')]}
    result = {'Req.': m.get('task_compliance', missing)}
    ref = m.get('task_reference_comparison')
    if isinstance(ref, dict) and ref.get('status') not in ('N/A', 'N_A'):
        result['Image Consistency'] = ref
    if kind != 'Audio':
        result['Style Consistency'] = m.get('game_consistency', missing)
    if kind in ('3D Object', '3D Scene'):
        result['Quality'] = m.get('MUSIQ (raw)', missing)
    elif kind == 'Audio':
        result['Quality'] = m.get('audiobox', missing)
    elif kind == 'CG Video':
        result['Quality'] = m.get('basic_quality', missing)
    return result


def document(rows, root):
    """Render separate stage tables using recorded values, without rescoring."""
    lines = ['# Evaluation Scores\n',
             'Updated from saved JSON results. Scores retain their original scales. '
             'null means unavailable; N/A means not applicable. Coverage and lower bounds '
             'must accompany partial scores. No new aggregate is calculated for Stages 2 or 3.\n']
    titles = {'1': 'Stage 1 — Whitebox', '2': 'Stage 2 — Assets', '3': 'Stage 3 — Refinement'}
    for stage in ('1', '2', '3'):
        selected = []
        for row in rows:
            if row['stage'] != stage:
                continue
            row = dict(row)
            row['run'] = os.path.relpath(row['run'], root)
            selected.append(row)
        if not selected:
            continue
        lines.append('## ' + titles[stage] + '\n')
        if stage == '2':
            lines.append('Stage 2 diagnostic results are not official benchmark totals. '
                         'Object/scene visual quality uses saved mean '
                         'MUSIQ; audio quality uses Audiobox PQ; CG quality uses the saved spatial/temporal '
                         'composite, with semantic continuity reported as Consistency. '
                         'Motion axes use 1–5. Supplementary tables expose saved individual measurements, '
                         'components, and composites; they do not rescore assets. ↑ means higher is '
                         'better; ↓ means lower is better. Raw values retain native scales; LUFS, '
                         'silence, and video specifications are diagnostics, not universal quality penalties. '
                         'Reference comparison does not prove '
                         'the generator consumed that reference.\n')
        if stage == '2':
            groups = defaultdict(list)
            for row in selected:
                groups[asset_kind(row)].append(row)
            for kind, assets in sorted(groups.items()):
                lines.append('### ' + kind + '\n')
                if kind == 'Audio':
                    assets = [dict(row, metrics={k: v for k, v in row['metrics'].items()
                                                if k != 'game_consistency'}) for row in assets]
                for row in assets:
                    lines.append('#### ' + row['asset'] + '\n')
                    main = dict(row, metrics=paper_metrics(row, kind))
                    lines.append(markdown([main], compact=True, preserve_columns=True))
                    lines.append('<details>\n<summary>Diagnostics</summary>\n')
                    lines.append(markdown([row], compact=True))
                    lines.append('</details>\n')
        elif stage == '3':
            main = []
            for row in selected:
                m = row['metrics']
                missing = {'S': None, 'Cov': 0}
                values = {'Gamefeel': m.get('gamefeel', missing),
                          'Mechanic': m.get('mechanic', missing),
                          'VFX': m.get('vfx', missing),
                          'Texture': m.get('judged_texture', missing),
                          'Import': m.get('judged_import', missing),
                          'Playability': m.get('playable', missing)}
                main.append(dict(row, metrics=values))
            lines.append(markdown(main, compact=True, preserve_columns=True))
        else:
            lines.append(markdown(selected, compact=True))
    if not rows:
        lines.append('No recorded scores found.\n')
    return '\n'.join(lines)


def _save(path, text):
    if path.is_file() and path.read_text(encoding='utf-8') == text:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix='.scores-', suffix='.tmp', delete=False) as f:
            temp = Path(f.name)
            f.write(text)
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


@contextmanager
def _locked(root):
    # Serialize collection and replacement so concurrent evaluators cannot
    # replace a newer aggregate with an older snapshot.
    import fcntl
    with (root / '.scores.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def update(root, stage='all'):
    """Refresh aggregate, batch, and individual-result scores.md files offline."""
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError(f'Evaluation directory does not exist: {root}')
    lock_root = next((p for p in (root, *root.parents) if p.name == 'eval_result'), root)
    with _locked(lock_root):
        rows = collect(SimpleNamespace(root=root, stage=stage, model=None, run_suffix=''))
        groups = defaultdict(list)
        stage_dirs = {'1': 'whitebox', '2': 'asset_eval', '3': 'refine'}
        for row in rows:
            folders = {Path(row['run']), Path(row['source']).parent}
            stage_root = root / stage_dirs[row['stage']]
            if stage_root.is_dir():
                folders.add(stage_root)
            for folder in folders:
                if folder != root and folder.is_relative_to(root):
                    groups[folder].append(row)
        groups[root] = rows
        for folder, records in groups.items():
            _save(folder / 'scores.md', document(records, folder))
    return len(rows)


def main(argv=None):
    p = parser(__doc__)
    p.add_argument('--output', type=Path, help='optionally save the report')
    p.add_argument('--format', choices=('markdown', 'json'), default='markdown')
    p.add_argument('--update', action='store_true',
                   help='refresh scores.md in root, batches and individual results; no model calls')
    args = p.parse_args(argv)
    if args.update:
        if args.output or args.model or args.run_suffix or args.format != 'markdown':
            p.error('--update cannot be combined with output, model/run filters or JSON format')
        try:
            count = update(args.root, args.stage)
        except (OSError, ValueError) as exc:
            p.error(str(exc))
        print(f'Updated scores.md for {count} recorded results under {args.root}')
        return 0
    try:
        rows = collect(args)
    except ValueError as exc:
        p.error(str(exc))
    text = json.dumps(rows, ensure_ascii=False, indent=2) + '\n' if args.format == 'json' else document(rows, args.root)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding='utf-8')
    print(text, end='')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
