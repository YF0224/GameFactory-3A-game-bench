"""Read recorded results without invoking evaluators or recalculating scores."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))
from pipeline.eval.whitebox.core.paths import MODEL_DIRS

DEFAULT_ROOT = REPO / 'test_data/outputs/eval_result'
EXCLUDED = {'runtime', 'input', 'takes', 'history', 'attempts', 'judge_versions',
            '_rescore_archive', '_script_errors', 'delivery'}


def read(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(value, dict):
            raise ValueError('expected a JSON object')
        return value
    except (OSError, ValueError) as exc:
        print(f'Cannot read {path}: {type(exc).__name__}', file=sys.stderr)
        return {'_report_error': type(exc).__name__}


def parser(description):
    p = argparse.ArgumentParser(description=description)
    p.add_argument('--stage', choices=('1', '2', '3', 'all'), default='all')
    p.add_argument('--root', type=Path, default=DEFAULT_ROOT,
                   help='evaluation tree, batch directory, or individual run')
    p.add_argument('--model', help='model short name, directory label, or asset provider')
    p.add_argument('--run-suffix', default='', help='filter the run directory name')
    return p


def files(root, names):
    import os
    for directory, dirs, leaves in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDED and not d.startswith('.'))
        for name in sorted(set(leaves) & set(names)):
            yield Path(directory) / name


def cell(value):
    if value is None:
        return 'null'
    if isinstance(value, dict):
        score = value.get('S', value.get('score', value.get('rating')))
        text = cell(score)
        coverage = value.get('Cov')
        if isinstance(coverage, (int, float)):
            text += f' (coverage {coverage:.0%})'
        elif isinstance(value.get('coverage'), (int, float)):
            text += f" (coverage {value['coverage']:.2f}%)"
        if value.get('lower_bound') is not None:
            text += f" (lower bound {cell(value['lower_bound'])})"
        if value.get('status'):
            text += f" [{value['status']}]"
        return text
    if isinstance(value, float):
        return f'{value:.6g}'
    return str(value)


def metrics(data):
    if 'dimensions' in data:
        result = dict(data['dimensions'])
        if data.get('integration_scoring_policy') == 'judge-only-10-50-100.20261201':
            for key in ('import', 'texture'):
                if key in result:
                    result['judged_' + key] = result.pop(key)
        if data.get('playable'):
            result['playable'] = data['playable']
        return result
    if 'axes' in data:
        return {'motion.' + k + ' (1–5)': v for k, v in data['axes'].items()}
    if 'columns' in data:
        return {'total': data.get('total'), **{'column.' + k: v for k, v in data['columns'].items()}}
    if 'judgment' in data:
        result = {}
        for key, value in data['judgment'].items():
            if isinstance(value, dict) and 'rating' in value:
                result['smoke.' + key + '.rating (1–5)'] = value['rating']
                if 'score' in value:
                    result['smoke.' + key + '.score (0–100)'] = value['score']
        return result
    # Preserve the stored metric names and scales; do not calculate a new total.
    recorded = data.get('metrics', {})
    result = {k: v for k, v in recorded.items()
              if k != 'input_reference_consistency' and isinstance(v, dict) and ('score' in v or 'S' in v)}
    # Expose saved quality components and native measurements, never recompute them.
    spatial = recorded.get('spatial', {})
    for name, item in spatial.get('metrics', {}).items():
        if isinstance(item, dict) and ('score' in item or 'mean' in item):
            result[name.upper() + ' (raw)'] = dict(item, score=item.get('score', item.get('mean')))
    geometry = recorded.get('geometry', {})
    if 'geometry_subscore' in geometry:
        result['Geometry quality'] = geometry['geometry_subscore']
    if 'cosine' in recorded.get('clap', {}):
        result['CLAP cosine (raw)'] = recorded['clap']['cosine']
    for key, label in [('spatial_quality_index', 'Spatial'),
                       ('temporal', 'Temporal'), ('audio', 'Audio')]:
        block = recorded.get(key, {})
        if key == 'temporal':
            block = block.get('quality', {})
        elif key == 'audio':
            block = block.get('signal_quality', {})
        if key != 'spatial_quality_index' and 'score' in block:
            result[label + ' quality index'] = block['score']
        for component, value in block.get('components', {}).items():
            result[label + '.' + component + ' (0–100)'] = value
    for key, label in [('warp_error', 'Warp error (raw)'), ('flicker', 'Flicker (raw)'),
                       ('duplicate_pair_ratio', 'Duplicate frame ratio (raw)')]:
        if key in recorded.get('temporal', {}):
            result[label] = recorded['temporal'][key]
    audio = recorded.get('audio', {}).get('raw_signal', {})
    for key, label in [('integrated_lufs', 'Loudness (LUFS)'),
                       ('peak_dbfs', 'Peak (dBFS)'), ('clipping_sample_ratio', 'Clipping ratio (raw)'),
                       ('max_channel_abs_dc', 'DC offset magnitude (raw)'),
                       ('silent_sample_ratio', 'Silence ratio (raw)')]:
        if key in audio:
            result[label] = audio[key]
    for axis, value in recorded.get('audiobox', {}).get('raw_axes', {}).items():
        result['Audiobox.' + axis + ' (raw)'] = value
    for key, value in geometry.get('scene_geometry', {}).get('components', {}).items():
        result['Scene geometry.' + key + ' (0–100)'] = value
    listening = recorded.get('audio_listening_quality', {}).get('response', {})
    for criterion in listening.get('criteria', []):
        if 'id' in criterion:
            result['Listening.' + criterion['id'] + ' (1–5)'] = dict(
                rating=criterion.get('rating'),
                status='N/A' if criterion.get('status') == 'N_A' else criterion.get('status'))
    for key in ('resolution_score', 'fps_score', 'duration_score'):
        if key in recorded.get('specification', {}):
            result['Video.' + key + ' (0–1)'] = recorded['specification'][key]
    return result


def collect(args):
    root = args.root.resolve()
    if not root.is_dir():
        raise ValueError(f'Evaluation directory does not exist: {root}')
    records = {}
    candidates = list(files(root, ('score.json', 'status.json', 'summary.json',
                                   'local_summary.json', 'motion_summary.json', 'metrics.json',
                                   'complete.json')))
    def add(folder, data, stage, source, official=None):
        identity = str(data.get('asset_id') or data.get('task_id') or '')
        key = (str(folder), identity)
        manifest = read(folder / 'manifest.json') if (folder / 'manifest.json').is_file() else {}
        status = read(folder / 'status.json') if (folder / 'status.json').is_file() else {}
        game = data.get('game_id') or data.get('game') or manifest.get('game_id')
        if not game:
            game = next((part for part in folder.parts if part != identity and re.match(r'G\d{3}_', part)), '')
        model = data.get('provider') or manifest.get('model') or next(
            (part for part in folder.parts if part in MODEL_DIRS.values()), '')
        state = status.get('state') or data.get('status') or ('COLLECTED' if data.get('metrics') else 'UNVERIFIED')
        if data.get('_report_error') or status.get('_report_error'):
            state = 'REPORT_ERROR'
        if data.get('provisional'):
            state += ' (provisional)'
        record = dict(stage=stage, game=game, model=model, asset=identity, run=str(folder),
                      kind=data.get('kind', ''), state=state, complete=data.get('complete', status.get('complete')), step=status.get('step', ''), error=status.get('error') or data.get('error_type') or '',
                      official=official, metrics=metrics(data), source=str(source),
                      coverage=read(folder / 'coverage.json') if (folder / 'coverage.json').is_file() else {},
                      takes=len(list(folder.glob('takes/[0-9]*/record/record_result.json'))))
        records[key] = record

    # Individual run results override status-only entries.
    priority = {'status.json': 0, 'score.json': 1, 'metrics.json': 1, 'complete.json': 2,
                'local_summary.json': 3, 'summary.json': 4, 'motion_summary.json': 4}
    for path in sorted(candidates, key=lambda p: priority[p.name]):
        data = read(path)
        folder = path.parent
        if path.name in ('score.json', 'status.json'):
            manifest = read(folder / 'manifest.json') if (folder / 'manifest.json').is_file() else {}
            suite = manifest.get('suite', '')
            if suite in ('whitebox', 'stage1') or 'whitebox' in folder.parts:
                stage = '1'
            elif suite in ('refinement', 'stage3') or 'refine' in folder.parts:
                stage = '3'
            elif 'dimensions' in data:
                stage = '3' if 'import' in data['dimensions'] else '1'
            elif 'asset_id' in data:
                stage = '2'
            else:
                continue
            add(folder, data, stage, path)
        elif path.name in ('summary.json', 'local_summary.json', 'motion_summary.json'):
            if path.name == 'local_summary.json' and (folder / 'summary.json').exists():
                continue
            binding = {}
            manifest_path = data.get('manifest')
            if manifest_path and Path(manifest_path).is_file():
                binding = read(Path(manifest_path))
            case = binding.get('case_dir', '')
            assets = {a.get('asset_id'): a for a in binding.get('assets', []) if isinstance(a, dict)}
            for item in data.get('results', []):
                if not isinstance(item, dict):
                    continue
                identity = item.get('asset_id') or item.get('task_id')
                if not identity:
                    continue  # Directory discovery summary, not an asset result.
                if path.name == 'motion_summary.json':
                    continue  # Read canonical motion metrics.json, not group copies.
                item = dict(item)
                if case:
                    item.setdefault('game_id', Path(case).name)
                if assets.get(identity, {}).get('provider'):
                    item.setdefault('provider', assets[identity]['provider'])
                add(folder / str(identity), item, '2', path, data.get('official_scores', False))
        elif path.name == 'complete.json':
            if not (folder.parent / 'summary.json').exists():
                add(folder, data, '2', path, False)
        elif data.get('schema_version') == 'motion_evaluation_v1':
            add(folder, data, '2', path)
    result = []
    for record in records.values():
        if args.stage != 'all' and record['stage'] != args.stage:
            continue
        if args.model and record['model'] != MODEL_DIRS.get(args.model, args.model):
            if record['model'] != args.model:
                continue
        if args.run_suffix and not any(part.endswith(args.run_suffix) for part in Path(record['run']).parts):
            continue
        result.append(record)
    return sorted(result, key=lambda r: (r['stage'], r['run'], r['asset']))


def markdown(rows, status_only=False, compact=False, preserve_columns=False):
    columns = ['Stage', 'Model/provider', 'Game', 'Asset', 'Run', 'State', 'Step', 'Takes', 'Attempt coverage', 'Evidence coverage', 'Complete', 'Official', 'Error']
    labels = {
        'total': 'Total', 'column.story': 'Story Completeness',
        'column.mechanic': 'Mechanic Completeness', 'column.asset_slot': 'Asset Reservation',
        'column.input_consistency': 'Reference Consistency', 'column.build_quality': 'White-box Quality',
        'column.gameness': 'Gameness', 'column.playable': 'Playability', 'column.code': 'Code Quality',
        'task_compliance': 'Requirement Compliance',
        'task_reference_comparison': 'Task Reference Comparison', 'game_consistency': 'Game Style Consistency',
        'game_reference_consistency': 'Game Reference Consistency', 'basic_quality': 'Basic Quality (composite)',
        'mechanic': 'Mechanic', 'gamefeel': 'Gamefeel', 'vfx': 'VFX',
        'judged_import': 'Import Judgment', 'import': 'Import Presence',
        'judged_texture': 'Texture Judgment', 'texture': 'In-game Texture Comparison',
        'playable': 'Playability', 'audio_listening_quality': 'Audio Listening Quality',
        'audiobox': 'Audiobox Quality', 'temporal_consistency': 'Temporal Consistency',
        'existing_quality_index': 'MUSIQ + Geometry Index',
        'signal_listening_quality_index': 'Signal + Listening Index',
        'spatial': 'Spatial Aggregate', 'spatial_quality_index': 'Spatial Quality Index',
        'specification': 'Video Specification (0–1)',
    }
    if compact:
        columns = ['Game', 'Asset', 'Run'] if any(r['stage'] == '2' for r in rows) else ['Game', 'Model/provider', 'Run']
    order = {key: i for i, key in enumerate(labels)}
    names = [] if status_only else sorted({k for r in rows for k in r['metrics']},
                                          key=lambda k: (order.get(k, len(order)), k))
    if preserve_columns:
        names = list(dict.fromkeys(k for row in rows for k in row['metrics']))
    if compact and not preserve_columns:
        names = [k for k in names if k != 'spatial' or any(
            isinstance(r['metrics'].get(k), dict) and r['metrics'][k].get('score') is not None for r in rows)]
        names = [k for k in names
                 if not all(k not in row['metrics'] or
                             (isinstance(row['metrics'][k], dict) and row['metrics'][k].get('status') == 'N/A')
                             for row in rows)]
    lines = ['| ' + ' | '.join(columns + [labels.get(k, k) + (' ↓' if k in {'BRISQUE (raw)', 'NIQE (raw)', 'Warp error (raw)', 'Flicker (raw)', 'Clipping ratio (raw)', 'DC offset magnitude (raw)'} else ' ↑' if k in {'MUSIQ (raw)', 'Geometry quality', 'CLAP cosine (raw)'} else '') for k in names]) + ' |',
             '| ' + ' | '.join(['---'] * (len(columns) + len(names))) + ' |']
    for row in rows:
        coverage = row['coverage']
        values = [row['stage'], row['model'], row['game'], row['asset'], row['run'], row['state'], row['step'],
                  row['takes'], coverage.get('attempt_coverage'), coverage.get('evidence_coverage'),
                  row.get('complete'), row['official'], row['error']] + [cell(row['metrics'].get(k)) for k in names]
        if compact:
            identity = [row['game'], row['asset'], row['run']] if row['stage'] == '2' else [row['game'], row['model'], row['run']]
            values = identity + [cell(row['metrics'].get(k)) for k in names]
        lines.append('| ' + ' | '.join(cell(v).replace('|', '\\|').replace('\n', ' ') for v in values) + ' |')
    return '\n'.join(lines) + '\n'
