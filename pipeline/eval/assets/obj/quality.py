"""Benchmark quality policies over operator-owned measurements."""
from __future__ import annotations
import numpy as np
from operators.gen_3d_object.metrics.quality import (
    ImageQuality as RawImageQuality, measure_geometry,
)
from ..support.common import finite
from ..support.resources import MetricsDeferred, assert_metrics_idle
from ..judges.constants import GEOMETRY_FORMULA, QUALITY_FORMULA


def geometry_quality(path, task):
    assert_metrics_idle()
    measurement = measure_geometry(path, task)
    raw, notes = measurement['raw'], measurement['notes']
    if not raw['load_ok']:
        return dict(geometry_subscore=None, raw=raw, notes=notes, formula=GEOMETRY_FORMULA)
    required = [raw['degenerate_face_ratio'], raw['nonmanifold_edge_ratio'], raw['triangle_relative_deviation'], raw['texture_match_fraction']]
    if any(x is None for x in required):
        score = None; notes.append('Geometry subscore null: missing target or undecodable texture; weights not redistributed.')
    else:
        d, n, t, m = required
        score = 100 * (1 - .3 * min(d / .01, 1) - .3 * min(n / .1, 1) - .2 * min(t, 1) - .2 * (1 - m))
    return {'geometry_subscore': score, 'raw': raw, 'notes': notes, 'formula': GEOMETRY_FORMULA}


class ImageQuality(RawImageQuality):
    def score(self, name, image):
        assert_metrics_idle()
        return super().score(name, image)

    def evaluate(self, views, geometry):
        raw = {}; notes = []
        for name in ('musiq', 'brisque', 'niqe'):
            values = []
            for v in views:
                try:
                    values.append(self.score(name, v['path']))
                except MetricsDeferred:
                    raise
                except Exception as e:
                    notes.append(f'{name} {v["id"]}: {type(e).__name__}: {e}'); values.append(None)
            valid = [x for x in values if x is not None]
            raw[name] = {'per_view': dict(zip([v['id'] for v in views], values)),
                         'mean': finite(np.mean(valid)) if len(valid) == len(views) and valid else None,
                         'known_views': len(valid), 'required_views': len(views)}
        m = raw['musiq']['mean']; g = geometry['geometry_subscore']
        if m is not None and not 0 <= m <= 100:
            notes.append('MUSIQ outside expected 0-100; quality index null, no silent clipping.'); m = None
        score = .5 * m + .5 * g if m is not None and g is not None else None
        if score is None:
            notes.append('Quality index null: required MUSIQ or geometry subscore unavailable; no weight redistribution.')
        return {'quality_index': score, 'musiq_normalized': m / 100 if m is not None else None,
                'image_metrics': raw, 'geometry': geometry, 'notes': notes, 'formula': QUALITY_FORMULA,
                'reference_only': ['brisque', 'niqe'], 'cpu_fallbacks': self.fallbacks.copy()}


def scene_geometry_quality(path, task, base_geometry):
    """Scene geometry score with the original target-face-count term removed.

    Remaining original component weights are proportionally renormalized; all
    thresholds and raw measurements come from geometry_quality. Object scoring
    remains unchanged.
    """
    from ..support.common import finite
    raw = base_geometry.get('raw', {})
    deg = raw.get('degenerate_face_ratio')
    nonmanifold = raw.get('nonmanifold_edge_ratio')
    texture = raw.get('texture_match_fraction')
    if any(x is None for x in (deg, nonmanifold, texture)):
        return {'schema':'scene_quality_target_free.v1','score':None,'components':{},'raw':raw,
                'reason':'required target-independent mesh/texture measurement unavailable'}
    d = min(max(float(deg) / 0.01, 0.0), 1.0)
    n = min(max(float(nonmanifold) / 0.10, 0.0), 1.0)
    m = min(max(float(texture), 0.0), 1.0)
    parts = {'degenerate_face_integrity':100*(1-d),
             'nonmanifold_edge_integrity':100*(1-n),
             'texture_target_match':100*m}
    score = 100 * (1 - 0.375*d - 0.375*n - 0.25*(1-m))
    return {'schema':'scene_quality_target_free.v1','score':finite(score),
            'formula':'100*(1 - 0.375*min(degenerate_face_ratio/0.01,1) - 0.375*min(nonmanifold_edge_ratio/0.10,1) - 0.25*(1-texture_match_fraction))',
            'components':parts,'raw':{'degenerate_face_ratio':deg,
             'nonmanifold_edge_ratio':nonmanifold,'triangle_relative_deviation_excluded':raw.get('triangle_relative_deviation'),
             'texture_match_fraction':texture,'texture_sizes':raw.get('texture_sizes'),
             'texture_target':raw.get('texture_target')},
            'policy':'Scene-only geometry score on 0-100: remove the original 0.20 triangle-target-deviation penalty and renormalize remaining original weights (degenerate faces 0.375, nonmanifold edges 0.375, texture mismatch 0.25). Original thresholds retained: degenerate ratio 0.01, nonmanifold ratio 0.10. Edge incidence !=2 includes boundary edges, matching geometry_quality raw definition. No decimation_target is read.'}
