"""Attest recorder photographs of existing 3D-object instances, not preview copies."""
from pathlib import Path

POLICY = 'object-scene-capture.20261201'


def scene_view_id(asset_id):
    return 'VIEW:SCENE:' + asset_id


def verified_capture(shot, folder):
    """Require exact resource provenance and four valid, nonblank recorder views."""
    from PIL import Image, ImageStat
    if (shot.get('error') or shot.get('view_mode') != 'game'
            or shot.get('spawned') is not False or shot.get('placed_components', 0) <= 0
            or shot.get('identity_basis') not in ('asset_path', 'package_path')
            or not shot.get('matched_resource_paths')):
        return False
    folder = Path(folder).resolve()
    images = []
    try:
        for entry in shot.get('files', []):
            if not entry.get('ok'):
                continue
            image = (folder / entry['file']).resolve()
            if not image.is_relative_to(folder) or image in images:
                return False
            with Image.open(image) as im:
                if ImageStat.Stat(im.convert('L')).stddev[0] < 1.0:
                    return False
            images.append(image)
    except (OSError, ValueError, KeyError, SyntaxError):
        return False
    return len(images) >= 4


def attach_proof(row, verdict, items):
    """Attach evaluator-owned proof; model assertions and VIEW names are insufficient."""
    verdict.pop('_object_scene_evidence_ids', None)
    verdict.pop('_object_texture_evidence_ids', None)
    if row.get('asset_kind') != '3d_object' or row.get('metric') not in ('import', 'texture'):
        return verdict
    expected = scene_view_id(row.get('asset_id', ''))
    valid = [item for item in items if item.get('id') == expected
             and item.get('asset_id') == row.get('asset_id')
             and item.get('object_capture_policy') == POLICY
             and item.get('scene_instance_verified') is True]
    verdict['_object_scene_evidence_ids'] = [item['id'] for item in valid]
    verdict['_object_texture_evidence_ids'] = [item['id'] for item in valid
                                               if item.get('textures_fully_streamed') is True]
    return verdict
