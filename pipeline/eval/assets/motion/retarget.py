"""Adapt explicit NPZ motion to a frozen proxy skeleton and render evidence."""
from __future__ import annotations

import argparse
from pathlib import Path
import numpy as np

from operators.gen_motion.funcs.retarget_utils.npz import load_npz_clip, retarget_npz_clip
from operators.gen_motion.funcs.vibe_motion_utils.bvh import clip_to_bvh
from operators.gen_motion.funcs.vibe_motion_utils.motion_utils.skeleton_templates import SkeletonTemplate
from .common import read_object, sha256, write_json


def render_preview(clip, destination: Path) -> None:
    """Render every frame, with fixed cameras/ground and no trajectory correction."""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.animation import FFMpegWriter

    positions = clip.positions()
    low, high = positions.min(axis=(0, 1)), positions.max(axis=(0, 1))
    center = (low + high) / 2
    radius = max(float((high - low).max()) * .6, .25)
    ground = float(clip.template.rest[:, 1].min())
    figure = plt.figure(figsize=(10, 5))
    axes = [figure.add_subplot(1, 2, i + 1, projection='3d') for i in range(2)]
    lines = []
    for axis, azimuth in zip(axes, (35, 125)):
        axis.set(xlim=(center[0] - radius, center[0] + radius),
                 ylim=(center[2] - radius, center[2] + radius),
                 zlim=(min(ground - .1, low[1] - .1), max(high[1] + .1, ground + .5)),
                 xlabel='X (m)', ylabel='Z (m)', zlabel='Y (m)')
        axis.view_init(15, azimuth)
        axis.set_box_aspect((2 * radius, 2 * radius, max(high[1] + .2 - ground, .6)))
        x, z = np.meshgrid([center[0] - radius, center[0] + radius],
                           [center[2] - radius, center[2] + radius])
        axis.plot_surface(x, z, np.full_like(x, ground), color='gray', alpha=.15)
        view = []
        for joint, parent in enumerate(clip.template.parents):
            if parent >= 0:
                line, = axis.plot([], [], [], marker='o', markersize=3, linewidth=3,
                                  color='royalblue' if 'left' in clip.template.joint_names[joint] else 'darkorange')
                view.append((int(parent), joint, line))
        lines.extend(view)
    writer = FFMpegWriter(fps=clip.fps)
    try:
        with writer.saving(figure, str(destination), dpi=100):
            for frame, joints in enumerate(positions):
                for parent, joint, line in lines:
                    points = joints[[parent, joint]]
                    line.set_data_3d(points[:, 0], points[:, 2], points[:, 1])
                figure.suptitle(f'{clip.template.name} | {frame / clip.fps:.2f}s | fixed proxy; no mesh/fingers')
                writer.grab_frame()
    finally:
        plt.close(figure)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request', type=Path, required=True)
    parser.add_argument('--response', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    request = read_object(args.request)
    artifact = request['artifact']
    source_path = Path(artifact['motion_path'])
    if source_path.suffix.lower() != '.npz':
        raise ValueError('This proxy adapter accepts explicit NPZ only; use a BVH/FBX retarget adapter for other formats')
    if sha256(source_path) != artifact['motion_sha256']:
        raise ValueError('Source motion hash changed')
    source = load_npz_clip(source_path)
    if (source.fps, source.num_frames) != (artifact['fps'], artifact['frame_count']):
        raise ValueError('NPZ timing differs from source metadata')
    target_info = request['target_skeleton']
    target_path = Path(target_info['skeleton_path'])
    target_data = read_object(target_path)
    if (target_data.get('units'), target_data.get('up_axis')) != ('metres', 'Y'):
        raise ValueError('Target skeleton must use metres and Y-up coordinates')
    if target_data.get('representation') != target_info['representation']:
        raise ValueError('Target skeleton representation differs from runtime configuration')
    target = SkeletonTemplate(target_data['name'], target_data['joint_names'],
                              np.asarray(target_data['parents']), np.asarray(target_data['rest_joints']), {})
    if not np.isclose(target.rest[:, 1].min(), 0, atol=1e-6):
        raise ValueError('Target proxy rest feet must be on the world Y=0 ground plane')
    clip, scale = retarget_npz_clip(source, target)
    args.output.mkdir(parents=True, exist_ok=True)
    output = args.output.resolve()
    motion_path, preview_path = output / 'motion.bvh', output / 'preview.mp4'
    motion_path.write_text(clip_to_bvh(clip), encoding='utf-8')
    np.savez_compressed(output / 'motion.npz', joints=clip.positions(), parents=target.parents,
                        rest_joints=target.rest, joint_names=np.asarray(target.joint_names),
                        quats=clip.quats, transl=clip.trans, fps=clip.fps)
    write_json(output / 'provenance.json', {
        'method': 'compatible_rest_basis_fk', 'source_sha256': sha256(source_path),
        'target_skeleton_sha256': sha256(target_path), 'root_translation_scale': scale,
        'world_origin': 'Preserved from source motion; no extra rest-floor translation or contact correction.',
        'limitations': 'Fixed neutral proxy, not actual character shape. No mesh, fingers, facial animation, skinning, contact correction or smoothing.',
    })
    render_preview(clip, preview_path)
    write_json(args.response, {'motion_path': str(motion_path), 'preview_paths': [str(preview_path)],
                              'fps': source.fps, 'frame_count': source.num_frames,
                              'representation': target_info['representation']})
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
