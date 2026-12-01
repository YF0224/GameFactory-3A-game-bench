"""Apply the motion judge prompt to time-ordered frames using Codex or Qwen."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import subprocess
import os

from .common import read_object, write_json
from .pipeline import validate_judgment
from ..judges import qwen


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prompt', type=Path, required=True)
    parser.add_argument('--request', type=Path, required=True)
    parser.add_argument('--response', type=Path, required=True)
    parser.add_argument('--provider', choices=('codex', 'qwen'), default='qwen')
    parser.add_argument('--model', default=None)
    args = parser.parse_args(argv)
    request = read_object(args.request)
    images, labels = [], []
    for ident, item in request['evidence'].items():
        if item['kind'] not in ('source_preview', 'retarget_preview'):
            continue
        source = Path(item['path'])
        if source.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp'):
            images.append(source)
            labels.append({'evidence_id': ident, 'frame': 'single image; temporal claims unsupported'})
            continue
        probe = subprocess.run(['ffprobe', '-v', 'error', '-show_format', '-of', 'json', str(source)],
                               capture_output=True, text=True, check=True, timeout=30)
        duration = float(json.loads(probe.stdout)['format']['duration'])
        folder = args.response.parent / ('frames_' + ident)
        folder.mkdir()
        for index in range(16):
            time = max(0, duration - min(.15, duration / 4)) * index / 15
            image = folder / f'{index:02d}.png'
            subprocess.run(['ffmpeg', '-v', 'error', '-ss', str(time), '-i', str(source),
                            '-frames:v', '1', '-vf', 'scale=640:-2', str(image)],
                           capture_output=True, check=True, timeout=30)
            if not image.is_file() or not image.stat().st_size:
                raise ValueError(f'Preview frame decoding failed at {time}s: {source}')
            images.append(image)
            labels.append({'evidence_id': ident, 'timestamp_sec': time})
    if not images:
        raise ValueError('No inspectable preview evidence')
    prompt = args.prompt.read_text() + '\nThe attached images are sampled in temporal order. ' \
        'Use only visible evidence; sampling cannot prove unsampled events. ' \
        'Cite the parent evidence_id, not filenames. Return the response JSON directly.\n' \
        + json.dumps({'request': request, 'attached_frames': labels}, ensure_ascii=False)
    if args.provider == 'qwen':
        reply = qwen._call_json(args.model or qwen.VL_MODEL, prompt, images=images, retries=1)
    else:
        from ..judges.codex import call_codex
        axis = {'type': 'object', 'additionalProperties': False,
                'required': ['status', 'score', 'reasons', 'evidence'],
                'properties': {'status': {'type': 'string', 'enum': ['SCORED', 'EVIDENCE_MISSING']},
                    'score': {'type': ['number', 'null'], 'minimum': 1, 'maximum': 5},
                    'reasons': {'type': 'array', 'minItems': 1, 'items': {'type': 'string'}},
                    'evidence': {'type': 'array', 'items': {'type': 'string'}}}}
        axes = {'type': 'object', 'additionalProperties': False,
                'required': request['available_axes'],
                'properties': {name: axis for name in request['available_axes']}}
        schema = {'type': 'object', 'additionalProperties': False, 'required': ['axes'],
                  'properties': {'axes': axes}}
        os.environ.setdefault('CODEX_HOME', str(Path.home() / '.codex'))
        os.environ.setdefault('A3GAME_CODEX_CWD', str(Path(__file__).resolve().parents[4]))
        reply = call_codex(args.response.parent, name='motion_judge', prompt=prompt,
                           schema=schema, model=args.model or 'gpt-6.1-sol', images=images)
    validate_judgment(reply, request['available_axes'], request['evidence'])
    write_json(args.response, reply)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
