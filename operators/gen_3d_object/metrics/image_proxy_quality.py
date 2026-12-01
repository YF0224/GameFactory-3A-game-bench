"""
A2-T08 · appearance.image_proxy_quality — MUSIQ proxy + human quality ratings.

Human part: imported 1–5 ratings (clarity/material/texture-fit), preserved
individually. Proxy part: a frozen-version MUSIQ run is adapter-required —
the manual ratings never stand in for the proxy or vice versa.
"""
from __future__ import annotations

from typing import Any, Mapping
import hashlib
import importlib.metadata
import inspect
from pathlib import Path
from urllib.parse import urlparse


from operators.gen_3d_object.metrics.catalog import CATALOG, PROTOCOL_VERSION


def row(task: Mapping[str, Any], context: mr.MetricContext) -> dict[str, Any]:
    """Unified row: imported manual part + adapter-required proxy part."""
    from pipeline.common import metric_result as mr
    ratings_path = mr.eval_input_path(task, "appearance_ratings")
    if ratings_path is not None and ratings_path.is_file():
        aggregate = mr.aggregate_manual_ratings(mr.load_rating_rows(ratings_path))
        spec = CATALOG["A2-T08"]
        return mr.make_result(
            measurement_id="A2-T08",
            metric_key=spec["metric_key"],
            context=context,
            dimension=spec["dimension"],
            inventory_role=spec["inventory_role"],
            status=mr.STATUS_EVIDENCE_MISSING,
            verdict=mr.VERDICT_UNKNOWN,
            raw={
                "manual_part": {
                    key: aggregate[key]
                    for key in aggregate
                    if key != "individual_ratings"
                },
                "individual_ratings": aggregate["individual_ratings"],
                "proxy_part": None,
            },
            errors=["manual ratings imported; MUSIQ proxy not run (adapter required)"],
            protocol_version=PROTOCOL_VERSION,
            tool_version="PIL",
        )
    return mr.adapter_required_result(
        measurement_id="A2-T08",
        metric_key=CATALOG["A2-T08"]["metric_key"],
        context=context,
        dimension=CATALOG["A2-T08"]["dimension"],
        what="frozen-version MUSIQ image proxy",
        adapter="musiq",
    )


class ImageQualityAdapter:
    """Local, frozen MUSIQ/BRISQUE/NIQE execution shared by asset probes.

    This is the A2-T08 adapter, not a semantic judge. BRISQUE and NIQE retain
    their native no-reference scores; MUSIQ is a separate learned MOS proxy.
    Import heavy dependencies only when explicitly running the quality phase.
    """

    PACKAGE_VERSION = '0.1.14.1'
    NAMES = ('musiq', 'brisque', 'niqe')

    def __init__(self):
        import torch
        import pyiqa
        import platform
        from pyiqa.default_model_configs import DEFAULT_CONFIGS
        from pyiqa.archs.musiq_arch import default_model_urls as musiq_urls
        from pyiqa.archs.brisque_arch import default_model_urls as brisque_urls
        from pyiqa.archs.niqe_arch import default_model_urls as niqe_urls

        if importlib.metadata.version('pyiqa') != self.PACKAGE_VERSION:
            raise RuntimeError('quality protocol requires pyiqa==' + self.PACKAGE_VERSION)
        torch.manual_seed(0)
        torch.set_num_threads(4)
        torch.use_deterministic_algorithms(True)
        self.torch = torch
        self.models = {name: pyiqa.create_metric(name, device='cpu').eval() for name in self.NAMES}
        weight_urls = {
            'musiq': musiq_urls['koniq10k'],
            'brisque': brisque_urls['url'],
            'niqe': niqe_urls['url'],
        }
        weight_dir = Path(torch.hub.get_dir()) / 'pyiqa'
        self.identity = {
            'adapter': 'A2-T08.local-spatial-iqa.v2', 'device': 'cpu', 'seed': 0,
            'python': platform.python_version(),
            'packages': {key: importlib.metadata.version(key) for key in ('torch', 'torchvision', 'pyiqa', 'Pillow', 'numpy', 'scipy')},
            'preprocessing': 'pyiqa decodes RGB float [0,1] at original sample resolution; caller does no crop/resample/collage; native metric preprocessing applies (including MUSIQ multiscale patches and BRISQUE/NIQE luma conversion)',
            'metrics': {},
        }
        for name, model in self.models.items():
            weight_url = weight_urls[name]
            weight_path = weight_dir / Path(urlparse(weight_url).path).name
            if not weight_path.is_file():
                raise RuntimeError(f'official {name} checkpoint not found after model load: {weight_path}')
            # Include unregistered NSS/SVM tensors and numpy statistics too:
            # state_dict alone can be empty for statistical IQA models.
            h = hashlib.sha256()
            loaded_arrays = {}
            for key, value in sorted(model.state_dict().items()):
                loaded_arrays['state.' + key] = value.detach().cpu().contiguous().numpy()
            sources = {}
            import numpy as np
            for module_name, module in model.named_modules():
                filename = inspect.getsourcefile(type(module))
                if filename and Path(filename).is_file():
                    sources[str(Path(filename).resolve())] = hashlib.sha256(Path(filename).read_bytes()).hexdigest()
                for attribute, value in vars(module).items():
                    if isinstance(value, torch.Tensor):
                        loaded_arrays[f'{module_name}.{attribute}'] = value.detach().cpu().contiguous().numpy()
                    elif isinstance(value, np.ndarray):
                        loaded_arrays[f'{module_name}.{attribute}'] = value
            for key, array in sorted(loaded_arrays.items()):
                h.update(key.encode())
                h.update(str((str(array.dtype), tuple(array.shape))).encode())
                h.update(array.tobytes())
            lower_better = bool(model.lower_better)
            self.identity['metrics'][name] = {
                'config': DEFAULT_CONFIGS[name],
                'weight_source': weight_url,
                'checkpoint_file': weight_path.name,
                'checkpoint_sha256': hashlib.sha256(weight_path.read_bytes()).hexdigest(),
                'loaded_array_sha256': h.hexdigest(),
                'loaded_array_count': len(loaded_arrays),
                'implementation_sha256': sources,
                'lower_better': lower_better,
                'nominal_range': [0, 100] if name == 'musiq' else None,
                'meaning': {
                    'musiq': 'KONIQ no-reference spatial MOS prediction',
                    'brisque': 'NSS/SVM no-reference distortion score',
                    'niqe': 'natural-scene-statistics no-reference quality score',
                }[name],
            }

    def measure(self, path: Path) -> dict[str, float]:
        return {name: self.measure_one(path, name) for name in self.NAMES}

    def measure_one(self, path: Path, name: str) -> float:
        with self.torch.inference_mode():
            return float(self.models[name](str(path)).item())


__all__ = ["row", "ImageQualityAdapter"]
