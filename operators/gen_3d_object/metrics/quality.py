"""Raw mesh/texture measurements and perceptual image model inference.

Benchmark scoring and resource scheduling belong to pipeline.eval.assets.
Optional model dependencies are imported only when inference is requested.
"""
from __future__ import annotations
import io
import json
import math
import struct
from pathlib import Path
import numpy as np
from PIL import Image
from .image import rgb_composite


def finite(value):
    x = float(value)
    if not math.isfinite(x):
        raise ValueError(f'non-finite metric: {x}')
    return x


def glb_texture_sizes(path):
    data = Path(path).read_bytes()
    if data[:4] != b'glTF' or struct.unpack_from('<I', data, 4)[0] != 2:
        raise ValueError('Not a GLB v2')
    offset = 12; document = None; binary = None
    while offset + 8 <= len(data):
        length, kind = struct.unpack_from('<II', data, offset); offset += 8
        chunk = data[offset:offset + length]; offset += length
        if kind == 0x4E4F534A:
            document = json.loads(chunk)
        elif kind == 0x004E4942:
            binary = chunk
    if document is None:
        raise ValueError('GLB JSON missing')
    sizes = []; errors = []
    # Count images referenced by textures, not unused embedded thumbnails.
    ids = set()
    for texture in document.get('textures', []):
        source = texture.get('source', texture.get('extensions', {}).get('KHR_texture_basisu', {}).get('source'))
        if source is not None:
            ids.add(source)
    for i in sorted(ids):
        try:
            im = document['images'][i]
            if 'bufferView' in im:
                view = document['bufferViews'][im['bufferView']]
                if view.get('buffer', 0) != 0 or binary is None:
                    raise ValueError('external GLB buffer unsupported')
                start = view.get('byteOffset', 0); raw = binary[start:start + view['byteLength']]
            else:
                uri = im['uri']
                if uri.startswith('data:'):
                    import base64
                    raw = base64.b64decode(uri.split(',', 1)[1])
                else:
                    p = (Path(path).parent / uri).resolve()
                    if not p.is_relative_to(Path(path).parent.resolve()):
                        raise ValueError('external texture path escapes delivery')
                    raw = p.read_bytes()
            with Image.open(io.BytesIO(raw)) as image:
                sizes.append({'image_index': i, 'width': image.width, 'height': image.height})
        except Exception as e:
            errors.append(f'image {i}: {type(e).__name__}: {e}')
    return sizes, errors


def measure_geometry(path, task):
    import trimesh
    notes = []; raw = {'load_ok': False, 'degenerate_face_ratio': None, 'nonmanifold_edge_ratio': None,
                       'triangles': None, 'triangle_target': task.get('decimation_target'),
                       'triangle_relative_deviation': None, 'texture_target': task.get('texture_size'),
                       'texture_match_fraction': None, 'texture_sizes': None}
    try:
        scene = trimesh.load(str(path), force='scene', process=False)
        meshes = [m for m in scene.geometry.values() if isinstance(m, trimesh.Trimesh)]
        if not meshes or not all(np.isfinite(m.vertices).all() for m in meshes):
            raise ValueError('No finite triangle meshes')
        # apply node transforms and count instances, not just unique buffers
        instance_meshes = []
        for node in scene.graph.nodes_geometry:
            transform, geometry = scene.graph[node]
            mesh = scene.geometry[geometry].copy(); mesh.apply_transform(transform); instance_meshes.append(mesh)
        meshes = instance_meshes
        tri = sum(len(m.faces) for m in meshes)
        if tri == 0:
            raise ValueError('No triangle faces')
        deg = 0; bad_edges = 0; boundary = 0; unique_edges = 0
        for mesh in meshes:
            vertices = np.asarray(mesh.vertices); faces = np.asarray(mesh.faces)
            extent = max(float(np.ptp(vertices, axis=0).max()), 1e-12)
            deg += int(np.count_nonzero(mesh.area_faces <= (extent * 1e-8) ** 2))
            # Weld coincident positions for topology only, never modify delivery.
            _, inverse = np.unique(np.round(vertices / extent, 10), axis=0, return_inverse=True)
            f = inverse[faces]
            edges = np.sort(np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), axis=1)
            _, counts = np.unique(edges, axis=0, return_counts=True)
            bad_edges += int(np.count_nonzero(counts != 2)); boundary += int(np.count_nonzero(counts == 1)); unique_edges += len(counts)
        raw.update(load_ok=True, triangles=tri, degenerate_face_ratio=deg / tri,
                   nonmanifold_edge_ratio=bad_edges / unique_edges, boundary_edge_count=boundary,
                   nonmanifold_definition='edge face incidence !=2, including boundaries; coincident seam vertices welded at relative 1e-10 for diagnostics only')
    except Exception as e:
        return {'raw': raw,
                'notes': [f'GLB decode/geometry unavailable: {type(e).__name__}: {e}',
                          'No zero assigned: decoder support failure cannot prove an invalid asset.']}
    try:
        sizes, errors = glb_texture_sizes(path); raw['texture_sizes'] = sizes; notes.extend(errors)
        target = task.get('texture_size')
        if target is not None and not errors:
            raw['texture_match_fraction'] = sum(s['width'] == target and s['height'] == target for s in sizes) / len(sizes) if sizes else 0.
    except Exception as e:
        notes.append('Texture dimensions unavailable: ' + str(e))
    target = task.get('decimation_target')
    if raw.get('triangles') is not None and target and target > 0:
        raw['triangle_relative_deviation'] = abs(raw['triangles'] - target) / target
    return {'raw': raw, 'notes': notes}


class ImageQuality:
    def __init__(self):
        import torch
        self.device = 'mps' if torch.backends.mps.is_available() else 'cpu'
        self.models = {}; self.errors = {}; self.fallbacks = {}

    def score(self, name, image):
        import torch
        import pyiqa
        if name in self.errors:
            raise RuntimeError(self.errors[name])
        device = 'cpu' if name == 'niqe' else self.device  # NIQE uses float64
        if name not in self.models:
            try:
                self.models[name] = pyiqa.create_metric(name, device=device)
            except Exception as e:
                self.errors[name] = f'{type(e).__name__}: {e}'
                raise
        model = self.models[name]
        x = torch.from_numpy(np.asarray(rgb_composite(image)).copy()).permute(2, 0, 1).unsqueeze(0).float() / 255.
        # pyiqa 0.1.13 BRISQUE transposes its unregistered support vectors in-place.
        # Preserve the checkpoint orientation so every view receives the same model.
        net = getattr(model, 'net', None)
        support_vectors = net.sv.clone() if name == 'brisque' and hasattr(net, 'sv') else None
        try:
            try:
                with torch.inference_mode():
                    return finite(model(x.to(model.device)).item())
            except (RuntimeError, NotImplementedError) as e:
                if str(model.device) == 'cpu':
                    raise
                if support_vectors is not None:
                    net.sv = support_vectors.clone()
                self.fallbacks[name] = str(e); model.to('cpu'); model.device = torch.device('cpu')
                with torch.inference_mode():
                    return finite(model(x).item())
        finally:
            if support_vectors is not None:
                net.sv = support_vectors
