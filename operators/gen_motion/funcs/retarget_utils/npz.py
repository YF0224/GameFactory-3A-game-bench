"""Transfer explicit Y-up NPZ rotations onto a fixed, compatible rest skeleton.

This lightweight path reuses the motion operator's forward kinematics. It does
not infer missing rotations, fit a skeleton, smooth motion, or correct contacts.
BVH/FBX mesh retargeting remains available through retarget_motion.py.
"""
from __future__ import annotations

from pathlib import Path
import numpy as np

from ..vibe_motion_utils.motion_utils.skeleton_templates import (
    MotionClip, SkeletonTemplate, matrix_to_quat,
)


def load_npz_clip(path: Path) -> MotionClip:
    """Load the explicit rest-basis format; reject ambiguous pose-only NPZs."""
    with np.load(path, allow_pickle=False) as data:
        required = {'joint_names', 'parents', 'rest_joints', 'local_rotations',
                    'transl', 'joints', 'fps', 'frame_count', 'units', 'up_axis'}
        if missing := required - set(data.files):
            raise ValueError(f'NPZ requires explicit skeleton and rotations: {sorted(missing)}')
        if str(data['units'].item()) != 'metres' or str(data['up_axis'].item()) != 'Y':
            raise ValueError('NPZ adapter requires metres and Y-up coordinates')
        fps, count = data['fps'].item(), data['frame_count'].item()
        if (isinstance(fps, bool) or not isinstance(fps, int) or fps <= 0
                or isinstance(count, bool) or not isinstance(count, int) or count <= 0):
            raise ValueError('NPZ fps and frame_count must be positive integers')
        template = SkeletonTemplate('source_npz', data['joint_names'].tolist(),
                                    data['parents'], data['rest_joints'], {})
        rotations = np.asarray(data['local_rotations'], dtype=float)
        if rotations.shape != (count, template.num_joints, 3, 3):
            raise ValueError('NPZ local_rotations shape differs from declared timing/skeleton')
        if (not np.isfinite(rotations).all()
                or not np.allclose(rotations @ rotations.swapaxes(-1, -2), np.eye(3), atol=1e-5)
                or not np.allclose(np.linalg.det(rotations), 1, atol=1e-5)):
            raise ValueError('NPZ local_rotations must be proper rotation matrices')
        clip = MotionClip(template, matrix_to_quat(rotations), data['transl'].copy(), fps)
        joints = np.asarray(data['joints'], dtype=float)
        actual = clip.positions()
        if joints.shape != actual.shape or not np.isfinite(joints).all() or not np.allclose(
                joints, actual, atol=1e-4, rtol=1e-5):
            raise ValueError('NPZ joints disagree with rest-basis forward kinematics')
    return clip


def retarget_npz_clip(source: MotionClip, target: SkeletonTemplate) -> tuple[MotionClip, float]:
    """Preserve local rotations and scaled root trajectory on a compatible tree.

    Both skeletons use world-aligned rest axes. Target names and direct parent
    relationships must match the source; unsupported rigs fail explicitly.
    The target proportions are supplied independently of the evaluated motion.
    """
    index = {name: i for i, name in enumerate(source.template.joint_names)}
    try:
        mapping = [index[name] for name in target.joint_names]
    except KeyError as exc:
        raise ValueError(f'Target joint absent from source: {exc.args[0]}') from exc
    for joint, source_joint in enumerate(mapping):
        target_parent = int(target.parents[joint])
        source_parent = int(source.template.parents[source_joint])
        if source_parent != (-1 if target_parent < 0 else mapping[target_parent]):
            raise ValueError(f'Incompatible parent chain for {target.joint_names[joint]}')
    source_root = int(np.flatnonzero(source.template.parents == -1)[0])
    target_root = int(np.flatnonzero(target.parents == -1)[0])
    source_floor = float(source.template.rest[:, 1].min())
    target_floor = float(target.rest[:, 1].min())
    source_height = source.template.rest[source_root, 1] - source_floor
    target_height = target.rest[target_root, 1] - target_floor
    if min(source_height, target_height) <= 1e-6:
        raise ValueError('A grounded humanoid rest skeleton with pelvis above feet is required')
    scale = float(target_height / source_height)
    # The source world trajectory already includes transl (often lifting a
    # pelvis-centred SMPL rest skeleton onto the ground). Preserve its world
    # origin: subtracting the rest floor here would apply that lift twice.
    root_positions = source.positions()[:, source_root] * scale
    clip = MotionClip(target, source.quats[:, mapping].copy(),
                      root_positions - target.rest[target_root], source.fps)
    clip.positions()  # Validate before exporting or rendering.
    return clip, scale
