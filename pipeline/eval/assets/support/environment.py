"""Lightweight environment identity for asset evaluation reports."""
import importlib.metadata
import shutil
import sys

PINNED = {'torch': '2.5.1', 'torchvision': '0.20.1', 'transformers': '4.37.2',
          'pyiqa': '0.1.13', 'trimesh': '4.5.3', 'scikit-image': '0.24.0',
          'scikit-learn': '1.5.2', 'pillow': '10.4.0'}


def environment_versions():
    versions = {}; mismatches = []
    for package, wanted in PINNED.items():
        try:
            actual = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            actual = None
        versions[package] = actual
        if actual != wanted:
            mismatches.append(f'{package}: required={wanted}, installed={actual}')
    return {'python_executable': sys.executable, 'python_version': sys.version,
            'prefix': sys.prefix, 'package_versions': versions, 'version_mismatches': mismatches,
            'package_imports_verified': False,
            'note': 'Distribution metadata only; no torch/NumPy/model import in preflight.',
            'ffmpeg': shutil.which('ffmpeg'), 'ffprobe': shutil.which('ffprobe')}

