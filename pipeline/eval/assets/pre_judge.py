"""Prepare native asset evidence and local measurements before judge evaluation."""
from __future__ import annotations

import argparse
import importlib.metadata
import os
from pathlib import Path

from .support.common import dump, read, sha, validate_out
from .support.measurements import summarize_image_quality


def run(manifest_path, output):
    from .support.resources import assert_metrics_idle
    assert_metrics_idle()
    from .obj.inventory import style_context

    manifest = read(manifest_path)
    kinds = {row['kind'] for row in manifest['assets']}
    visual = bool(kinds & {'3d_object', '3d_scene', 'cg_video'})
    iqa = None
    packages = {'numpy'} if kinds else set()
    if visual:
        import torch
        torch.set_num_threads(2)
        torch.manual_seed(0)
        from .obj.quality import ImageQuality
        iqa = ImageQuality()
        iqa.device = 'cpu'
        packages.update(('torch', 'torchvision', 'pyiqa', 'Pillow'))
    if kinds & {'3d_object', '3d_scene'}:
        from .obj.quality import geometry_quality, scene_geometry_quality
        from .obj.render import configured_renderer, render_glb, standard_views, ring_views
        from .obj.style import palette_metric
        packages.add('trimesh')
    if 'cg_video' in kinds:
        from .cg.probe import sample_frames, specification
        from .cg.temporal_quality import measure_video
    if 'audio' in kinds:
        from .audio.quality import prepare_audio

    out = validate_out(output)
    context = style_context(Path(manifest['case_dir']))
    dump(out / 'game_context.json', context)
    identity = {name: importlib.metadata.version(name) for name in sorted(packages)}
    dump(out / 'environment.json', dict(packages=identity, device='cpu', threads=2,
         iqa_implementation='operators.gen_3d_object.metrics.quality.ImageQuality' if visual else None,
         quality_policy='Existing geometry/MUSIQ formula; native BRISQUE/NIQE separate.'))
    results = []
    for row in manifest['assets']:
        path = Path(row['path'])
        if sha(path) != row['sha256']:
            raise ValueError('asset hash mismatch: ' + row['asset_id'])
        folder = out / row['asset_id']
        folder.mkdir(exist_ok=True)
        # An immutable completed record makes local/API phases independently resumable.
        if (folder / 'local.json').exists():
            previous = read(folder / 'local.json')
            if previous['artifact_sha256'] != row['sha256']:
                raise ValueError('local cache identity mismatch')
            failed_samples = [s for s in previous['metrics'].get('spatial_samples', []) if s.get('metric_errors')]
            if previous.get('failures') or failed_samples:
                audit = folder / 'local.before_metric_repair.json'
                if not audit.exists():
                    dump(audit, previous)
            if not previous.get('failures'):
                for sample in failed_samples:
                    for name in list(sample['metric_errors']):
                        try:
                            sample['scores'][name] = iqa.score(name, sample['path'])
                            del sample['metric_errors'][name]
                        except Exception as exc:
                            sample['metric_errors'][name] = type(exc).__name__ + ': ' + str(exc)
                if failed_samples:
                    samples = previous['metrics']['spatial_samples']
                    previous['metrics']['spatial'] = summarize_image_quality(samples, len(samples))
                    previous['repair_note'] = 'Only failed measurements retried after fixing BRISQUE support-vector mutation; pre-repair records preserved.'
                    dump(folder / 'local.json', previous)
                results.append(previous)
                continue
        result = dict(asset_id=row['asset_id'], kind=row['kind'], artifact_sha256=row['sha256'],
                      metrics={}, failures=[])
        samples = []
        try:
            if row['kind'] in ('3d_object', '3d_scene'):
                scope = 'scene' if row['kind'] == '3d_scene' else 'obj'
                geometry = geometry_quality(path, row['task'])
                if scope == 'scene':
                    geometry['scene_geometry'] = scene_geometry_quality(path, row['task'], geometry)
                    geometry['geometry_subscore'] = geometry['scene_geometry']['score']
                result['metrics']['geometry'] = geometry
                adapter = configured_renderer(folder / 'renderer', scope=scope)
                rendered = render_glb(path, folder / 'renders', adapter,
                    Path(manifest['playwright_root']), manifest.get('browser'), scope=scope)
                views = standard_views(rendered)
                if len(views) != 6 or len(ring_views(rendered)) != 12:
                    raise ValueError('expected all six standard and twelve ring views')
                result['views'] = views
                result['ring_views'] = ring_views(rendered)
                result['metrics']['palette'] = palette_metric([v['path'] for v in views], context['palette_hex'])
                samples = [dict(id=v['id'], path=v['path'], sha256=sha(v['path'])) for v in views]
            elif row['kind'] == 'cg_video':
                info, frames = sample_frames(path, folder / 'frames', 16)
                result['views'] = frames
                result['metrics']['specification'] = specification(info, row['task'])
                result['metrics']['temporal'] = measure_video(path, folder / 'temporal')
                samples = [dict(id=f['id'], path=f['path'], sha256=sha(f['path'])) for f in frames]
            elif row['kind'] == 'audio':
                result['metrics']['audio'] = prepare_audio(path, folder / 'audio')
                if (folder / 'local.before_metric_repair.json').exists():
                    before = read(folder / 'local.before_metric_repair.json')
                    if 'clap' in before['metrics']:
                        result['metrics']['clap'] = before['metrics']['clap']
                speech = bool(row['task'].get('text')) or row['task'].get('audio_type') == 'dialogue'
                result['metrics']['speech_quality'] = dict(
                    status='UNVERIFIED' if speech else 'N/A',
                    reason='Dedicated speech quality model not run' if speech else 'source task is not speech')
        except Exception as exc:
            result['failures'].append(dict(phase='evidence', type=type(exc).__name__, reason=str(exc)))
        if samples:
            for sample in samples:
                sample['scores'] = {}
                sample['metric_errors'] = {}
                for name in ('brisque', 'niqe', 'musiq'):
                    try:
                        sample['scores'][name] = iqa.score(name, sample['path'])
                    except Exception as exc:
                        sample['metric_errors'][name] = type(exc).__name__ + ': ' + str(exc)
                print(row['asset_id'], sample['id'], sample['scores'], flush=True)
                dump(folder / 'spatial_progress.json', samples)
            result['metrics']['spatial'] = summarize_image_quality(samples, len(samples))
            result['metrics']['spatial_samples'] = samples
            if row['kind'] in ('3d_object', '3d_scene'):
                musiq = result['metrics']['spatial']['metrics']['musiq']['score']
                geometry = result['metrics']['geometry']['geometry_subscore']
                result['metrics']['existing_quality_index'] = dict(
                    score=.5*musiq+.5*geometry if musiq is not None and geometry is not None else None,
                    formula='0.5*MUSIQ + 0.5*geometry_subscore; existing obj.quality formula')
        dump(folder / 'local.json', result)
        results.append(result)
        dump(out / 'local_summary.json', dict(manifest=str(Path(manifest_path).resolve()),
             manifest_sha256=sha(Path(manifest_path)), results=results))
        print('Local metrics complete:', row['asset_id'], flush=True)
    # Audiobox is the delivered audio quality model; signal/listening stay diagnostics.
    for row, result in zip(manifest['assets'], results):
        if row['kind'] != 'audio' or result['metrics'].get('audiobox', {}).get('status') == 'OK':
            continue
        try:
            from .audio.aesthetics import score_audio
            result['metrics']['audiobox'] = score_audio(Path(row['path']))
        except Exception as exc:
            result['metrics']['audiobox'] = dict(status='ERROR', score=None,
                error_type=type(exc).__name__, message=str(exc)[:1600])
        dump(out / row['asset_id'] / 'local.json', result)
        print('Audiobox:', row['asset_id'], result['metrics']['audiobox']['status'], flush=True)
    # CLAP is independent of the spatial/video results and may need official model weights.
    for row, result in zip(manifest['assets'], results):
        if row['kind'] != 'audio' or 'clap' in result['metrics']:
            continue
        try:
            from .audio.signal import Clap, waveform_48k
            clap = Clap(cache=os.environ.get('A3GAME_CLAP_CACHE'))
            value = clap.similarity(waveform_48k(row['path']), row['task']['prompt'])
            result['metrics']['clap'] = dict(status='OK', cosine=value, model=clap.info())
        except Exception as exc:
            result['metrics']['clap'] = dict(status='UNVERIFIED', cosine=None, reason=str(exc))
        dump(out / row['asset_id'] / 'local.json', result)
    dump(out / 'local_summary.json', dict(manifest=str(Path(manifest_path).resolve()),
         manifest_sha256=sha(Path(manifest_path)), results=results))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    run(args.manifest, args.output)
