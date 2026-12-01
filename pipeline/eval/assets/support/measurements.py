"""Raw intrinsic-quality diagnostics. No normalization, weighting or total score."""
from __future__ import annotations
import importlib.metadata
import hashlib
import math
from .common import FRAMEWORK


def summarize_image_quality(samples: list[dict], expected_count: int) -> dict:
    """Strict fixed-budget mean, never replace missing scores with gate/PASS.

    A failed sample leaves the main score null, rather than selecting the
    successful (possibly prettier) subset. Raw successful values stay visible.
    Native BRISQUE scores may exceed their nominal range; never clip/rescale.
    """
    if expected_count < 1 or len(samples) > expected_count:
        raise ValueError('invalid fixed sample budget')
    ids = [s['id'] for s in samples]
    if len(set(ids)) != len(ids):
        raise ValueError('duplicate sample IDs')
    metrics = {}
    specs = {
        'musiq': (False, [0, 100]),
        'brisque': (True, None),
        'niqe': (True, None),
    }
    for name, (lower_better, nominal_range) in specs.items():
        values = [s.get('scores', {}).get(name) for s in samples]
        valid = [v for s, v in zip(samples, values)
                 if not s.get('error') and not s.get('metric_errors', {}).get(name)
                 and type(v) in (int, float) and math.isfinite(v)]
        complete = len(valid) == expected_count
        metrics[name] = dict(
            score=math.fsum(valid) / expected_count if complete else None,
            status='OK' if complete else 'UNVERIFIED',
            computed_samples=len(valid), expected_samples=expected_count,
            lower_better=lower_better, nominal_range=nominal_range,
            missing_reason=None if complete else 'incomplete_or_invalid_fixed_sample_measurements',
            min=min(valid) if valid else None, max=max(valid) if valid else None,
        )
    return dict(protocol='traditional-spatial-quality.v1', score=None,
                primary_metric=None, metrics=metrics,
                aggregation='equal mean of ALL frozen views/frames; missing keeps score null; no gate/rating substitution',
                temporal_quality_score=None, temporal_missing_reason='spatial IQA does not measure motion/continuity/audio')


def quality_measurements(kind: str, facts: dict, *, evaluation_error: str | None = None, unavailable_reason: str | None = None) -> dict:
    rows = []
    framework=FRAMEWORK
    def source_version(relative):
        path=framework/relative
        return 'source-sha256:'+hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else 'unavailable'
    def add(name, value, unit, tool, *, applicable=True, reason=None, direction='diagnostic_only', version=None, error=False):
        if isinstance(value, float) and not math.isfinite(value):
            value, error, reason = None, True, 'nonfinite_measurement'
        status = 'N/A' if not applicable else 'ERROR' if error else 'OK' if value is not None else 'UNKNOWN'
        rows.append(dict(id=name, value=value, unit=unit, direction=direction, status=status,
            applicability='applicable' if applicable else 'not_applicable', tool=tool, tool_version=version or 'unrecorded',
            missing_reason=None if status=='OK' else evaluation_error or unavailable_reason or reason or 'not_computed',
            scoring_role='diagnostic_only', weight=0))
    if kind=='3d_object':
        for key in ('triangles','vertices','meshes','materials','textures'):
            add(key, facts.get(key), 'count', 'Three.js GLTFLoader', version=facts.get('three_revision'),error=bool(evaluation_error))
        probe = facts.get('structure', {})
        missing_textures = probe.get('missing_textures')
        invalid_count = missing_textures is not None and not (isinstance(missing_textures, list) or type(missing_textures) is int and missing_textures >= 0)
        missing_count = len(missing_textures) if isinstance(missing_textures, list) else None if invalid_count else missing_textures
        add('missing_textures', missing_count, 'count', 'native structural probe',version=source_version('operators/gen_3d_object/metrics/structural.py'),
            reason='invalid_missing_texture_measurement' if invalid_count else probe.get('error') or 'optional probe unavailable; not a verified topology test',
            error=invalid_count or bool(probe.get('decode_error') or probe.get('error')) or bool(evaluation_error))
        if isinstance(missing_textures, list):
            rows[-1]['details'] = missing_textures
        add('manifold_self_intersection', None, 'defects', 'not implemented', reason='no reliable native geometry measurement available')
    elif kind=='audio':
        raw = facts.get('raw', {})
        try: version=importlib.metadata.version('numpy')
        except importlib.metadata.PackageNotFoundError: version='unavailable'
        try: scipy_version=importlib.metadata.version('scipy')
        except importlib.metadata.PackageNotFoundError: scipy_version='unavailable'
        version=f'numpy={version}; scipy={scipy_version}; '+source_version('operators/gen_audio/metrics/signal.py')
        for key,unit in [('clipping_sample_ratio','ratio'),('peak_dbfs','dBFS'),('dc_offset','linear'),
                         ('integrated_lufs','LUFS'),('duration_sec','s'),('sample_rate','Hz'),('channels','count')]:
            value = raw.get(key)
            add(key,value,unit,'operators.gen_audio.metrics.signal / numpy',version=version,
                reason='; '.join(map(str,facts.get('errors',[]))) or ('gated_silence_or_unavailable_LUFS_implementation' if key=='integrated_lufs' else 'silence_has_no_finite_peak_dbfs' if key=='peak_dbfs' else None),
                error=bool(evaluation_error) or bool(facts.get('errors') and value is None))
        add('speech_cer',facts.get('text_error',{}).get('raw',{}).get('cer'),'ratio','reference-blind ASR + edit distance',
            applicable=facts.get('audio_type')!='sound_effect', reason='speech-only metric' if facts.get('audio_type')=='sound_effect' else 'ASR/reference missing',
            error=bool(facts.get('text_error',{}).get('errors')))
        rows[-1]['scoring_role']='content_diagnostic_no_additional_weight'
    elif kind=='cg_video':
        for key,unit in [('width','px'),('height','px'),('fps','frames/s'),('duration_sec','s'),('frame_count','count')]:
            add(key,facts.get(key),unit,'ffprobe',version=facts.get('ffprobe_version'),error=bool(evaluation_error))
        add('temporal_stability',None,'unmapped','still-frame adapter',reason='continuous video is not supplied by current judge adapter')
    applicable=[r for r in rows if r['status']!='N/A']
    return dict(protocol='intrinsic-diagnostics-v1',dimension='intrinsic_quality', score=None, normalization=None,
        aggregation='raw diagnostics only; no conversion or double weighting', measurements=rows,
        coverage=dict(computed=sum(r['status']=='OK' for r in applicable), applicable=len(applicable),
            errors=sum(r['status']=='ERROR' for r in applicable), not_applicable=sum(r['status']=='N/A' for r in rows)))
