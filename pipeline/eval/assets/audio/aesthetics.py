"""Audiobox PQ from the delivered quality_worker.py protocol, on full audio."""
from pathlib import Path
import importlib.metadata
import math
import os

from ..support.common import sha

CHECKPOINT_URL = 'https://dl.fbaipublicfiles.com/audiobox-aesthetics/checkpoint.pt'
CHECKPOINT_BYTES = 415520834


def checkpoint_path():
    import requests
    path = Path(os.environ.get('AUDIOBOX_CHECKPOINT',
                str(Path.home() / '.cache/GameFactory/audiobox-aesthetics/checkpoint.pt')))
    if path.is_file() and path.stat().st_size == CHECKPOINT_BYTES:
        return path
    if 'AUDIOBOX_CHECKPOINT' in os.environ:
        raise ValueError('Explicit Audiobox checkpoint missing or incomplete')
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.part')
    with requests.get(CHECKPOINT_URL, stream=True, timeout=(20, 60)) as response:
        response.raise_for_status()
        with temporary.open('wb') as stream:
            for block in response.iter_content(1024 * 1024):
                stream.write(block)
    if temporary.stat().st_size != CHECKPOINT_BYTES:
        raise ValueError('Incomplete Audiobox checkpoint')
    temporary.replace(path)
    return path


def score_audio(source):
    import torch
    torch.set_num_threads(2)
    torch.manual_seed(0)
    import torchaudio
    from audiobox_aesthetics.infer import initialize_predictor
    checkpoint = checkpoint_path()
    predictor = initialize_predictor(str(checkpoint))
    # The handoff used CPU. The library otherwise auto-selects MPS on macOS.
    predictor.device = torch.device('cpu')
    predictor.model.to(predictor.device)
    waveform, rate = torchaudio.load(str(source))
    if not waveform.numel() or not torch.isfinite(waveform).all():
        raise ValueError('Empty or nonfinite audio')
    axes = predictor.forward([{'path': waveform, 'sample_rate': rate}])[0]
    if set(axes) != {'CE', 'CU', 'PC', 'PQ'} or not all(math.isfinite(v) for v in axes.values()):
        raise ValueError('Invalid Audiobox output')
    return dict(status='OK', raw_axes=axes,
                score=100 * max(0, min(1, (axes['PQ'] - 1) / 9)),
                formula='100 * clip((PQ - 1) / 9, 0, 1)',
                duration_sec=waveform.shape[-1] / rate, source_sha256=sha(Path(source)),
                checkpoint_sha256=sha(checkpoint), checkpoint_source=CHECKPOINT_URL,
                implementation='audiobox_aesthetics.infer.initialize_predictor.forward',
                packages={name: importlib.metadata.version(name) for name in
                          ('audiobox-aesthetics', 'torchaudio', 'torch')},
                device='cpu', scope='Full waveform; upstream mono16k, 10s windows, duration-weighted reduction; short clips padded/masked upstream.',
                auxiliary_axes='CE/CU/PC are retained separately, not averaged into quality.')
