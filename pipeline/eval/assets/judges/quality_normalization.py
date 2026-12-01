"""Frozen benchmark-specific score transforms, NOT calibrated MOS or paper metrics."""
from __future__ import annotations
import math

VERSION = 'priority-assets-basic-quality.v1'
POLICY = {
    'version': VERSION,
    'interpretation': 'Benchmark-defined bounded indices, not calibrated perceptual percentages; no cohort min/max or score-selected weights.',
    'spatial': {
        'brisque': '100 / (1 + max(raw, 0) / 50)',
        'niqe': '100 / (1 + max(raw, 0) / 5)',
        'aggregation': 'equal mean of the two transformed full fixed-sample means',
        'half_score_scales': {'brisque': 50.0, 'niqe': 5.0},
        'scale_basis': 'Explicit protocol design constants, not official metric bounds, human-MOS calibration, or fitted cohort statistics.',
        'musiq': 'auxiliary learned metric only; excluded from composite',
    },
    'temporal': {
        'warp_error': '100 / (1 + mean_motion_compensated_RGB_L1 / 0.05)',
        'flicker': '100 / (1 + mean_abs_second_difference_of_signed_compensated_luma_error / 0.02)',
        'aggregation': 'equal mean; ALL adjacent pairs and triples, including suspected cuts',
        'scale_basis': 'Fixed normalized-pixel half-score scales, benchmark choices, not a VBench implementation.',
    },
    'audio': {
        'signal': 'mean(100*(1-min(clipping_ratio/0.01,1)), 100/(1+max_channel_abs_DC/0.01))',
        'listening': '25*(mean of all applicable 1..5 quality ratings - 1); missing applicable item => null',
        'aggregation': '0.2*signal + 0.8*full_duration_listening',
        'exclusions': 'LUFS, silence, duration, sample rate, content, and game style are diagnostics or other columns, not quality penalties.',
    },
    'by_type': {'3d_object': 'spatial', '3d_scene': 'spatial', 'cg_video': '0.5*spatial+0.5*temporal', 'audio': '0.2*signal+0.8*listening'},
    'compliance': 'Text only: task score. Bound image: equal mean(task score, reference score). No image is N/A, not zero.',
    'overall': '(requirement_reference + game_consistency + basic_quality) / 3; any missing applicable column => null',
    'coverage': 'Reuse original verified scores, retain coverage and conservative bounds; any incomplete evidence makes overall PROVISIONAL, never count UNVERIFIED as PASS.',
}


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def mean_complete(values):
    values = list(values)
    return math.fsum(values) / len(values) if values and all(finite(x) for x in values) else None


def lower_index(raw, scale):
    if not finite(raw):
        return None
    if not finite(scale) or scale <= 0:
        raise ValueError('positive finite half-score scale required')
    return 100.0 / (1.0 + max(raw, 0.0) / scale)


def spatial_score(measurement):
    ms = measurement.get('metrics', {})
    parts = {}
    for name, scale in POLICY['spatial']['half_score_scales'].items():
        m = ms.get(name, {})
        parts[name] = lower_index(m.get('score'), scale) if m.get('status') == 'OK' and m.get('computed_samples') == m.get('expected_samples') and m.get('expected_samples', 0) > 0 else None
    return dict(score=mean_complete(parts.values()), components=parts, raw=measurement)


def temporal_score(warp_error, flicker):
    parts = dict(warp=lower_index(warp_error, 0.05), flicker=lower_index(flicker, 0.02))
    return dict(score=mean_complete(parts.values()), components=parts)


def signal_score(raw):
    clipping, dc = raw.get('clipping_sample_ratio'), raw.get('max_channel_abs_dc')
    clipping_score = 100 * (1 - min(clipping / 0.01, 1)) if finite(clipping) and 0 <= clipping <= 1 else None
    dc_score = lower_index(dc, 0.01) if finite(dc) and dc >= 0 else None
    if raw.get('format_valid') is not True:
        return dict(score=None, components=dict(clipping=None, dc=None))
    return dict(score=mean_complete([clipping_score, dc_score]), components=dict(clipping=clipping_score, dc=dc_score))


def combine_columns(dimensions, quality):
    task = dimensions['task_compliance']
    ref = dimensions['reference_fidelity']
    game = dimensions['game_consistency']
    applicable_ref = ref.get('applicability') != 'N_A'
    first_dims = [task, ref] if applicable_ref else [task]
    first = mean_complete(d.get('verified_score') for d in first_dims)
    lower_first = mean_complete(d.get('conservative_score') for d in first_dims)
    g = game.get('verified_score')
    total = mean_complete([first, g, quality])
    coverage = [d.get('coverage') for d in first_dims + [game]]
    provisional = total is not None and any(not finite(c) or c < 100 - 1e-8 for c in coverage)
    return dict(requirement_reference=first, game_consistency=g, basic_quality=quality, overall=total,
                overall_lower_bound=mean_complete([lower_first, game.get('conservative_score'), quality]),
                status='UNVERIFIED' if total is None else 'PROVISIONAL' if provisional else 'SCORED',
                task_score=task.get('verified_score'), task_coverage=task.get('coverage'),
                reference_score=ref.get('verified_score') if applicable_ref else None,
                reference_applicable=applicable_ref, reference_coverage=ref.get('coverage'), game_coverage=game.get('coverage'))
