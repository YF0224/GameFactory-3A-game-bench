"""Read-only asset probing; unavailable tools are reported explicitly."""
from __future__ import annotations

import json
import math
import struct
import subprocess
from pathlib import Path
from typing import Any

def probe_glb(path: str | Path) -> dict[str, Any]:
    """Structure/geometry probe for one GLB file (pure-python chunk parse).

    Facts: mesh/material/texture counts, referenced-but-missing external
    textures, degenerate-triangle ratio (zero-area, bbox-normalized),
    vertex/triangle totals. No renderer is involved — view rendering is a
    separate, explicitly-reported capability.
    """
    path = Path(path)
    if not path.is_file():
        return {"delivered": False, "decode_error": "file not found"}
    data = path.read_bytes()
    if len(data) < 12 or data[:4] != b"glTF":
        return {"delivered": False, "decode_error": "not a GLB container"}
    version, total = struct.unpack("<II", data[4:12])
    if version != 2:
        return {"delivered": False, "decode_error": f"unsupported GLB version {version}"}
    offset = 12
    json_bytes = b""
    bin_bytes = b""
    while offset + 8 <= min(len(data), total):
        length, ctype = struct.unpack("<II", data[offset:offset + 8])
        offset += 8
        chunk = data[offset:offset + length]
        offset += length
        if ctype == 0x4E4F534A:
            json_bytes = chunk
        elif ctype == 0x004E4942:
            bin_bytes = chunk
    try:
        doc = json.loads(json_bytes.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        return {"delivered": False, "decode_error": f"invalid GLB JSON chunk: {exc}"}

    def _accessor_data(index: int) -> bytes | None:
        accessor = (doc.get("accessors") or [])[index]
        view_index = accessor.get("bufferView")
        views = doc.get("bufferViews") or []
        if view_index is None or view_index >= len(views) or accessor.get('sparse'):
            return None  # Sparse/compressed/external accessors need a capable loader.
        view = views[view_index]
        if view.get('buffer',0) != 0:
            return None
        count = int(accessor.get("count") or 0)
        width = {5120:1,5121:1,5122:2,5123:2,5125:4,5126:4}.get(accessor.get('componentType'))
        components = {"VEC3":3,"SCALAR":1,"VEC2":2,"VEC4":4}.get(accessor.get('type'))
        if width is None or components is None:
            return None
        packed = width * components
        stride = int(view.get('byteStride') or packed)
        offset_in_view = int(accessor.get('byteOffset') or 0)
        start = int(view.get('byteOffset') or 0) + offset_in_view
        end = start + ((count-1)*stride+packed if count else 0)
        if stride < packed or start < 0 or count < 0 or end > len(bin_bytes) or end > int(view.get('byteOffset') or 0)+int(view.get('byteLength') or 0):
            raise ValueError('accessor data exceeds declared buffer view')
        return b''.join(bin_bytes[start+i*stride:start+i*stride+packed] for i in range(count))

    meshes = doc.get("meshes") or []
    materials = doc.get("materials") or []
    images = doc.get("images") or []
    textures = doc.get("textures") or []
    nodes = doc.get("nodes") or []
    missing_textures = []
    missing_buffers = []
    dependency_errors = []
    for buffer in doc.get('buffers',[]):
        uri=str(buffer.get('uri') or '')
        if uri and not uri.startswith('data:'):
            dependency=(path.parent/uri).resolve()
            if not dependency.is_relative_to(path.parent.resolve()):dependency_errors.append('buffer path outside asset directory: '+uri)
            elif not dependency.is_file():missing_buffers.append(uri)
    embedded_textures = 0
    for image in images:
        if image.get("bufferView") is not None:
            embedded_textures += 1
            continue
        uri = str(image.get("uri") or "")
        if uri and not uri.startswith("data:"):
            dependency=(path.parent/uri).resolve()
            if not dependency.is_relative_to(path.parent.resolve()):dependency_errors.append('image path outside asset directory: '+uri)
            elif not dependency.is_file():missing_textures.append(uri)
    triangles = 0
    degenerate = 0
    bbox_min = [float("inf")] * 3
    bbox_max = [float("-inf")] * 3
    vertices = 0
    for mesh in meshes:
        for primitive in mesh.get("primitives") or []:
            attrs = primitive.get("attributes") or {}
            pos_index = attrs.get("POSITION")
            idx_index = primitive.get("indices")
            if pos_index is None:
                continue
            pos_data = _accessor_data(pos_index)
            if not pos_data:
                continue
            if (doc.get('accessors') or [])[pos_index].get('componentType') != 5126:
                continue  # Quantized POSITION is unsupported by this lightweight probe.
            positions = struct.unpack(f"<{len(pos_data) // 4}f", pos_data)
            vertices += len(positions) // 3
            for i in range(0, len(positions), 3):
                for axis in range(3):
                    value = positions[i + axis]
                    bbox_min[axis] = min(bbox_min[axis], value)
                    bbox_max[axis] = max(bbox_max[axis], value)
            if idx_index is None:
                continue
            idx_data = _accessor_data(idx_index)
            if not idx_data:
                continue
            fmt = {5121:'<B',5123:'<H',5125:'<I'}.get((doc.get("accessors") or [])[idx_index].get("componentType"))
            if fmt is None:
                raise ValueError('unsupported triangle index component type')
            width = struct.calcsize(fmt)
            indices = struct.unpack(f"<{len(idx_data) // width}{fmt[1]}", idx_data)
            diag = max(
                [bbox_max[a] - bbox_min[a] for a in range(3)] + [1e-9])
            for i in range(0, len(indices) - 2, 3):
                a, b, c = (indices[i], indices[i + 1], indices[i + 2])
                if max(a,b,c) >= len(positions)//3:
                    raise ValueError('triangle index outside vertex accessor')
                pa = positions[a * 3:a * 3 + 3]
                pb = positions[b * 3:b * 3 + 3]
                pc = positions[c * 3:c * 3 + 3]
                ab = [pb[k] - pa[k] for k in range(3)]
                ac = [pc[k] - pa[k] for k in range(3)]
                cross = [ab[1] * ac[2] - ab[2] * ac[1],
                         ab[2] * ac[0] - ab[0] * ac[2],
                         ab[0] * ac[1] - ab[1] * ac[0]]
                area2 = sum(v * v for v in cross) ** 0.5
                triangles += 1
                if area2 <= 1e-12 * diag * diag:
                    degenerate += 1
    return {
        "delivered": True,
        "kind_specific": "glb",
        "meshes": len(meshes), "materials": len(materials),
        "textures": len(textures), "nodes": len(nodes),
        "mesh_names": [str(m.get("name") or "") for m in meshes][:20],
        "material_names": [str(m.get("name") or "") for m in materials][:20],
        "missing_textures": missing_textures,"missing_buffers":missing_buffers,"dependency_errors":dependency_errors,
        "embedded_textures": embedded_textures,
        "vertices": vertices, "triangles": triangles,
        "degenerate_triangle_ratio": (degenerate / triangles) if triangles else None,
        "bbox": [bbox_min, bbox_max] if triangles or vertices else None,
    }
