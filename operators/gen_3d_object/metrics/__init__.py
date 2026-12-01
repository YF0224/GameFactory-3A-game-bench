"""3D object measurements; model dependencies are loaded on demand."""
from importlib import import_module
from .structural import probe_glb
from .preflight import glb_header

__all__ = ['probe_glb', 'glb_header', 'glb_texture_sizes', 'measure_geometry', 'ImageQuality']


def __getattr__(name):
    if name in {'glb_texture_sizes', 'measure_geometry', 'ImageQuality'}:
        value = getattr(import_module('.quality', __name__), name)
        globals()[name] = value
        return value
    raise AttributeError(name)
