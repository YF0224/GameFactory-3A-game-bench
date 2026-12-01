"""Stage-3 media helpers. Full judging intentionally gated behind stage-1/2.

No video evaluation has been executed or validated merely by importing this file.
"""
from __future__ import annotations
from pathlib import Path
import json
from ..support.common import tool, dump


def probe_video(path):
    from ..support.resources import assert_metrics_idle
    assert_metrics_idle()
    d = json.loads(tool(['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', path]).stdout)
    v = next(s for s in d['streams'] if s['codec_type'] == 'video')
    a, b = map(int, v.get('avg_frame_rate', '0/1').split('/'))
    return {'width': v['width'], 'height': v['height'], 'fps': a / b if b else None,
            'duration_sec': float(v.get('duration', d['format']['duration'])), 'raw': d}


def sample_frames(path, out, count=16):
    """Uniform 16 frames including true first frame (no midpoint substitution)."""
    from ..support.common import validate_out
    from ..support.resources import assert_metrics_idle
    if not 2 <= count <= 16:
        raise ValueError('Small pilot supports 2..16 frames')
    out = validate_out(out)
    info = probe_video(path)
    last = max(0., info['duration_sec'] - 1 / (info['fps'] or 25))
    frames = []
    for i in range(count):
        assert_metrics_idle()
        t = last * i / (count - 1)
        p = out / f'F{i + 1:02d}.png'
        tool(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-threads', '1', '-ss', f'{t:.6f}', '-i', path,
              '-filter_threads', '1', '-threads', '1', '-frames:v', '1', '-vf', 'scale=960:960:force_original_aspect_ratio=decrease', p])
        if not p.exists():
            raise ValueError(f'Frame decode missing at {t}')
        frames.append({'id': f'F{i + 1:02d}', 'timestamp_sec': float(t), 'path': str(p.resolve())})
    dump(out / 'manifest.json', {'probe': info, 'frames': frames})
    return info, frames


def character_schema(frame_ids, reference_ids):
    from pipeline.eval.assets.judges.codex import obj, evidence_schema
    bbox = {'type': 'array', 'items': {'type': 'number', 'minimum': 0, 'maximum': 1}, 'minItems': 4, 'maxItems': 4}
    return obj({'verdict': {'type': 'string', 'enum': ['YES', 'NO', 'UNVERIFIED']},
                'reference_id': {'type': ['string', 'null'], 'enum': reference_ids + [None]},
                'detections': {'type': 'array', 'items': obj({'frame_id': {'type': 'string', 'enum': frame_ids},
                    'bbox_xyxy_normalized': bbox, 'region_description': {'type': 'string'}})},
                'evidence_frames': evidence_schema(frame_ids), 'reason': {'type': 'string'}})


def validated_crop(frame, bbox, out):
    from ..support.common import validate_out
    from ..support.resources import assert_metrics_idle
    assert_metrics_idle()
    out = Path(out)
    validate_out(out.parent)
    from PIL import Image
    x1, y1, x2, y2 = bbox
    if not 0 <= x1 < x2 <= 1 or not 0 <= y1 < y2 <= 1:
        raise ValueError('Invalid model bounding box; never repaired')
    im = Image.open(frame)
    bounds = (round(x1 * im.width), round(y1 * im.height), round(x2 * im.width), round(y2 * im.height))
    if bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
        raise ValueError('Empty model crop')
    im.crop(bounds).save(out)
    return out


STAGE_STATUS = 'G001 small-sample implementation; full expansion and full-stage acceptance disabled'


def labelled_frames(frames, out):
    """Attach stable IDs for sol; metric images remain the original frames."""
    from ..support.common import validate_out, sha
    from ..support.resources import assert_metrics_idle
    assert_metrics_idle()
    from PIL import Image, ImageDraw
    out = validate_out(out)
    result = []
    for frame in frames:
        assert_metrics_idle()
        im = Image.open(frame['path']).convert('RGB')
        label = Image.new('RGB', (im.width, im.height + 32), '#20242a')
        label.paste(im, (0, 32))
        ImageDraw.Draw(label).text((10, 8), f"{frame['id']} | t={frame['timestamp_sec']:.3f}s", fill='white')
        dest = out / (frame['id'] + '_labelled.png'); label.save(dest)
        result.append(dict(frame, judge_path=str(dest), sha256=sha(frame['path'])))
    return result


def judge_input(root, task, frames, rubric=None):
    from pipeline.eval.assets.judges.codex import obj, evidence_schema
    from pipeline.eval.assets.judges.sol.codex import invoke
    ids = [f['id'] for f in frames]
    verdict = obj({'verdict': {'type': 'string', 'enum': ['PASS', 'FAIL', 'UNVERIFIED']},
                   'evidence_frames': evidence_schema(ids), 'reason': {'type': 'string', 'minLength': 1}})
    dimensions = rubric.get('dimensions', []) if rubric else []
    requirements = next((d for d in dimensions if d['id'] == 'requirement_compliance'), None)
    if rubric is not None and not requirements:
        return {'score': None, 'failure_label': 'rubric_dimension_missing', 'model_output': None,
                'notes': ['Existing video rubric has no requirement_compliance dimension; no prompt-only fallback.']}
    if requirements:
        schema = obj({'checks': obj({c['id']: verdict for c in requirements['checks']}),
                      'limitations': {'type': 'array', 'items': {'type': 'string'}}})
        instruction = ('Judge each requirement_compliance check individually, keyed by its original check ID. '
                       'PASS requires all targets satisfied; FAIL requires visible counterevidence for at least one target; insufficient evidence is UNVERIFIED. '
                       'Do not use PARTIAL or evaluate G/Q dimensions; do not mix game style or quality into input adherence.')
    else:
        schema = obj({'checks': {'type': 'array', 'minItems': 1, 'items': obj({
            'prompt_quote': {'type': 'string', 'minLength': 1}, **verdict['properties']})},
            'limitations': {'type': 'array', 'items': {'type': 'string'}}})
        instruction = ('Judge every independent prompt requirement separately. prompt_quote must be a contiguous verbatim prompt excerpt, '
                       'without joining separate passages, paraphrasing, or adding requirements absent from the prompt.')
    prompt = ('Evaluate consistency between actual game CG and input requirements. Inputs are 16 actual video frames sampled uniformly over time, with IDs at the top. '
              'Cite actual frame IDs and visible evidence for every item. Still frames cannot establish soundtrack, interaction, complete actions between samples, or precise timing; '
              'unobservable items are UNVERIFIED. Do not invent events from otherwise normal frames.' + instruction
              + '\nOriginal task: ' + json.dumps(task, ensure_ascii=False)
              + '\nOriginal rubric: ' + json.dumps(rubric, ensure_ascii=False)
              + '\nFrame order: ' + json.dumps(ids))
    result, error = invoke(root, 'judge_video_input_v2', prompt, schema, [f['judge_path'] for f in frames])
    if result is None:
        return {'score': None, 'failure_label': error.split(':')[0], 'notes': [error], 'model_output': None}
    if requirements:
        checks = list(result['checks'].values())
    else:
        checks = result['checks']; quotes = [c['prompt_quote'] for c in checks]
        if len(set(quotes)) != len(quotes) or any(q not in task.get('prompt', '') for q in quotes):
            return {'score': None, 'failure_label': 'sol_invalid_prompt_quotation', 'model_output': result,
                    'notes': ['Quote absent from prompt or duplicate check; no code repair.']}
    counts = {v: sum(c['verdict'] == v for c in checks) for v in ('PASS', 'FAIL', 'UNVERIFIED')}
    n = counts['PASS'] + counts['FAIL']
    return {'score': counts['PASS'] / n if n else None, 'counts': counts,
            'protocol': 'video_input/v2_fixed_rubric_ids', 'model_output': result, 'failure_label': None,
            'notes': result['limitations'], 'formula': 'requirement_compliance PASS/(PASS+FAIL); UNVERIFIED excluded; zero denominator -> null'}


def judge_character(root, task, frames, references, context):
    """Identity is selected by sol against explicit task-linked references."""
    from pipeline.eval.assets.judges.sol.codex import invoke
    from ..support.resources import assert_metrics_idle
    from ..support.common import validate_out
    assert_metrics_idle()
    from PIL import Image, ImageDraw
    ids = [f['id'] for f in frames]; refs = {r['task_id']: r for r in references}
    if not refs:
        raise ValueError('No explicit game character references; stop video pilot, never infer identity')
    folder = validate_out(root / 'character_references')
    images = [f['judge_path'] for f in frames]
    for ident, r in refs.items():
        im = Image.open(r['path']).convert('RGB'); im.thumbnail((768, 768))
        labelled = Image.new('RGB', (im.width, im.height + 32), '#20242a'); labelled.paste(im, (0, 32))
        ImageDraw.Draw(labelled).text((10, 8), ident + ' | reference', fill='white')
        p = folder / (ident + '.png'); labelled.save(p); images.append(str(p))
    prompt = ('Evaluate whether the actual video protagonist matches the character identity in the game input reference images. Examine the 16 frames first, then the character images labeled reference. '
              'Select one major character actually present and the most relevant reference_id; do not infer identity from filenames. '
              'Box only the same subject throughout, with at most one bbox per visible frame. x1,y1,x2,y2 range from 0..1 relative to the original video image, '
              'excluding the 32-pixel label at the top. Provide boxes for each frame where possible; omit boxes when occluded, absent, or too small to recognize. '
              'verdict YES means confirmed same identity; NO means a clear visible appearance mismatch; UNVERIFIED means indeterminate. '
              'When no reliable match exists, return reference_id=null and detections=[]; do not invent boxes from textual descriptions. '
              'Cite frame IDs in reasons and compare clothing, body shape, silhouette, and face/head. \nTask: '
              + json.dumps(task, ensure_ascii=False) + '\nCharacter mapping: ' + json.dumps(references, ensure_ascii=False)
              + '\nVerbatim art direction: ' + context['art_direction_verbatim'] + '\nFrame order: ' + json.dumps(ids))
    result, error = invoke(root, 'judge_video_character', prompt, character_schema(ids, list(refs)), images)
    if result is None:
        return {'score': None, 'failure_label': error.split(':')[0], 'notes': [error], 'model_output': None}
    detections = result['detections']; unique = {d['frame_id'] for d in detections}
    if (len(unique) != len(detections) or (detections and result['reference_id'] is None)
            or (result['verdict'] != 'UNVERIFIED' and (not detections or result['reference_id'] is None))):
        return {'score': None, 'failure_label': 'sol_semantic_schema_failure', 'model_output': result,
                'notes': ['Duplicate frame or detections without reference; no repair of model output.']}
    lookup = {f['id']: f for f in frames}; crops = []; errors = []
    for d in detections:
        try:
            p = validated_crop(lookup[d['frame_id']]['path'], d['bbox_xyxy_normalized'], folder / (d['frame_id'] + '_crop.png'))
            crops.append({'id': d['frame_id'], 'path': str(p), 'bbox': d['bbox_xyxy_normalized']})
        except Exception as exc:
            errors.append(str(exc))
    if errors:
        return {'score': None, 'failure_label': 'sol_invalid_bbox', 'model_output': result,
                'notes': errors, 'crops': [], 'reference': None}
    return {'score': None, 'failure_label': None, 'model_output': result, 'crops': crops,
            'reference': refs.get(result['reference_id']), 'notes': ['Identity crops are sol rectangles, not segmentation masks.']}


def specification(info, task):
    """Preset continuous duration tolerance; do not invent unspecified targets."""
    res = str(task.get('resolution', '')).split('x')
    resolution = float((info['width'], info['height']) == tuple(map(int, res))) if len(res) == 2 and all(x.isdigit() for x in res) else None
    fps = float(abs(info['fps'] - float(task['fps'])) <= .05) if task.get('fps') is not None and info.get('fps') is not None else None
    target = task.get('duration_sec')
    duration = max(0., 1 - abs(info['duration_sec'] - target) / target) if isinstance(target, (float, int)) and target > 0 else None
    values = [resolution, fps, duration]
    return {'score': sum(values) / 3 if all(v is not None for v in values) else None,
            'resolution_score': resolution, 'fps_score': fps, 'duration_score': duration,
            'expected': {k: task.get(k) for k in ('resolution', 'fps', 'duration_sec')},
            'formula': 'S=mean(exact_resolution_match, abs(fps-target)<=0.05, max(0,1-abs(duration-target)/target)); any missing -> null'}


def temporal_flicker(frames):
    """Conservative static-pixel proxy on uniform samples, not optical flow."""
    from ..support.resources import assert_metrics_idle
    assert_metrics_idle()
    import numpy as np
    from PIL import Image
    arrays = [np.asarray(Image.open(f['path']).convert('RGB').resize((256, 144)), dtype=np.float32) / 255 for f in frames]
    x = np.stack(arrays); diff = np.abs(np.diff(x, axis=0)).mean(axis=3)
    # The time median tolerates isolated flashes; moving camera often yields no mask.
    mask = np.median(diff, axis=0) < .02
    coverage = float(mask.mean())
    value = float(np.abs(np.diff(x, n=2, axis=0)).mean(axis=3)[:, mask].mean() / 2) if coverage >= .05 else None
    return {'mean_second_difference': value, 'static_pixel_fraction': coverage,
            'normalized_quality': max(0., 1 - value / .10) if value is not None else None,
            'method': '256x144 RGB, median consecutive L1<0.02 static pixels; mean abs second temporal difference/2; <5% static -> null',
            'notes': ['Sparse uniform-frame proxy only; no camera compensation and not a full-frame-rate flicker benchmark.']}


VIDEO_QUALITY_FORMULA = ('Qv=100*(0.35*C+0.20*F+0.30*M+0.15*S); '
    'C=clip(mean(subject adjacent cosine, subject vs F01 cosine),0,1), all 16 subject crops required; '
    'F=max(0,1-static_second_difference/0.10); M=MUSIQ_mean/100; S=spec compliance; any missing -> null')


def quality_index(subject, flicker, musiq, spec):
    values = [subject, flicker, musiq / 100 if musiq is not None and 0 <= musiq <= 100 else None, spec]
    if any(v is None for v in values):
        return None
    # Only the index maps cosine to [0,1]; raw cosine is never clipped/replaced.
    c, f, m, s = values
    return 100 * (.35 * max(0., min(1., c)) + .20 * f + .30 * m + .15 * s)
