from __future__ import annotations
from pathlib import Path
from PIL import Image
import numpy as np


from operators.gen_3d_object.metrics.image import rgb_composite


def edge_median(im):
    arr = np.asarray(im.convert('RGB'))
    border = np.concatenate([arr[0], arr[-1], arr[1:-1, 0], arr[1:-1, -1]])
    return tuple(int(x) for x in np.median(border, axis=0))


def image_consistency(reference, views):
    """Score input image consistency using Qwen VL (qwen3.7-plus).

    Sends reference image + rendered views to Qwen VL and scores visual fidelity
    on four dimensions (subject, layout, appearance, details), each 0-4.
    Returns 0-1 normalized score (25 * mean / 100) in dinov2_cosine_max for
    downstream compatibility. Requires QWEN_API_KEY to be set.
    """
    from ..judges.qwen import judge_visual_fidelity
    ref_path = Path(reference)
    view_paths = [Path(v['path']) for v in views]
    result = judge_visual_fidelity(ref_path, view_paths)
    score = result.get('score')
    score_01 = score / 100.0 if score is not None else None
    return {
        'score': score,
        'metric': 'qwen_reference_visual_fidelity',
        'dinov2_cosine_max': score_01,
        'legacy_field_note': 'dinov2_cosine_max is a deprecated compatibility alias for Qwen score/100, not an embedding cosine.',
        'best_view': None,
        'per_view': {},
        'reference_path': str(reference),
        'qwen_fidelity': result,
        'backend': 'qwen_vl',
    }
