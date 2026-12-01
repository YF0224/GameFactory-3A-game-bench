"""Numerical and real-video checks for the explicit NPZ evaluation adapter."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import numpy as np
from scipy.spatial.transform import Rotation

from operators.gen_motion.funcs.retarget_utils.npz import load_npz_clip, retarget_npz_clip
from operators.gen_motion.funcs.vibe_motion_utils.motion_utils.skeleton_templates import (
    MotionClip, SkeletonTemplate, matrix_to_quat,
)
from pipeline.eval.assets.motion.common import read_object, sha256, write_json
from pipeline.eval.assets.motion.retarget import main


class MotionRetargetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source_path = self.root / 'source.npz'
        self.target_data = {
            'name': 'test_proxy', 'representation': 'test_proxy', 'units': 'metres', 'up_axis': 'Y',
            'joint_names': ['pelvis', 'foot', 'hand'], 'parents': [-1, 0, 0],
            'rest_joints': [[0, 1, 0], [0, 0, 0], [1, 1, 0]],
        }
        self.target = self.template(self.target_data)
        rotations = np.broadcast_to(np.eye(3), (4, 3, 3, 3)).copy()
        rotations[:, 0] = Rotation.from_euler('y', np.array([0, 15, 30, 45])[:, None], degrees=True).as_matrix()
        self.trans = np.array([[0, 0, 0], [.1, .2, 0], [.2, .1, 0], [.3, 0, 0]])
        clip = MotionClip(self.target, matrix_to_quat(rotations), self.trans, 20)
        self.data = dict(joint_names=np.asarray(self.target.joint_names), parents=self.target.parents,
                         rest_joints=self.target.rest, local_rotations=rotations, transl=self.trans,
                         joints=clip.positions(), fps=20, frame_count=4, units='metres', up_axis='Y')
        self.save()

    @staticmethod
    def template(data):
        return SkeletonTemplate(data['name'], data['joint_names'], np.array(data['parents']),
                                np.array(data['rest_joints'], dtype=float), {})

    def save(self):
        np.savez(self.source_path, **self.data)

    def test_identity_preserves_positions_and_timing(self):
        result, scale = retarget_npz_clip(load_npz_clip(self.source_path), self.target)
        self.assertEqual((result.num_frames, result.fps, scale), (4, 20, 1))
        np.testing.assert_allclose(result.positions(), self.data['joints'], atol=1e-12)

    def test_new_proportions_preserve_angles_root_path_and_bone_lengths(self):
        data = copy.deepcopy(self.target_data)
        data['rest_joints'] = (self.target.rest * 2).tolist()
        data['rest_joints'][2][0] = 3  # Different arm length, independent of root scaling.
        target = self.template(data)
        clip, scale = retarget_npz_clip(load_npz_clip(self.source_path), target)
        self.assertEqual(scale, 2)
        positions = clip.positions()
        np.testing.assert_allclose(positions[:, 0], (self.trans + [0, 1, 0]) * 2)
        expected_direction = Rotation.from_euler('y', np.array([0, 15, 30, 45])[:, None], degrees=True).apply([3, 0, 0])
        np.testing.assert_allclose(positions[:, 2] - positions[:, 0], expected_direction, atol=1e-12)
        np.testing.assert_allclose(np.linalg.norm(positions[:, 2] - positions[:, 0], axis=1), 3)
        np.testing.assert_allclose(np.linalg.norm(positions[:, 1] - positions[:, 0], axis=1), 2)

    def test_pelvis_centred_source_does_not_double_apply_ground_translation(self):
        # SMPL rest coordinates may lie below Y=0; transl already grounds them.
        offset = np.array([0, -1.5, 0])
        self.data['rest_joints'] = self.data['rest_joints'] + offset
        self.data['transl'] = self.data['transl'] - offset
        self.save()
        clip, scale = retarget_npz_clip(load_npz_clip(self.source_path), self.target)
        self.assertEqual(scale, 1)
        np.testing.assert_allclose(clip.positions(), self.data['joints'], atol=1e-12)

    def test_rejects_mismatched_source_and_ambiguous_npz(self):
        cases = [({'joints': self.data['joints'] + .1}, 'disagree'),
                 ({'frame_count': 5}, 'shape'), ({'up_axis': 'Z'}, 'Y-up'),
                 ({'units': 'centimetres'}, 'metres')]
        for update, message in cases:
            with self.subTest(update=list(update)):
                np.savez(self.source_path, **{**self.data, **update})
                with self.assertRaisesRegex(ValueError, message):
                    load_npz_clip(self.source_path)
        np.savez(self.source_path, joints=self.data['joints'])
        with self.assertRaisesRegex(ValueError, 'explicit skeleton'):
            load_npz_clip(self.source_path)

    def test_rejects_reflections_and_changed_parent_chains(self):
        bad = self.data['local_rotations'].copy()
        bad[0, 0, 0, 0] = -1
        np.savez(self.source_path, **{**self.data, 'local_rotations': bad})
        with self.assertRaisesRegex(ValueError, 'proper rotation'):
            load_npz_clip(self.source_path)
        self.save()
        data = copy.deepcopy(self.target_data)
        data['parents'][2] = 1
        with self.assertRaisesRegex(ValueError, 'parent chain'):
            retarget_npz_clip(load_npz_clip(self.source_path), self.template(data))

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'ffmpeg required')
    def test_real_adapter_outputs_decodable_video_and_preserves_inputs(self):
        target_path = self.root / 'target.json'
        write_json(target_path, self.target_data)
        hashes = (sha256(self.source_path), sha256(target_path))
        artifact = dict(motion_path=str(self.source_path), motion_sha256=hashes[0], fps=20, frame_count=4)
        request_path, response_path, output = self.root / 'request.json', self.root / 'response.json', self.root / 'out'
        write_json(request_path, {'artifact': artifact, 'target_skeleton': {
            'skeleton_path': str(target_path), 'representation': 'test_proxy'}})
        self.assertEqual(main(['--request', str(request_path), '--response', str(response_path),
                               '--output', str(output)]), 0)
        response = read_object(response_path)
        self.assertEqual((response['fps'], response['frame_count']), (20, 4))
        self.assertIn('Frames: 4', Path(response['motion_path']).read_text())
        result = subprocess.run(['ffprobe', '-v', 'error', '-count_frames', '-show_streams', '-of', 'json',
                                 response['preview_paths'][0]], capture_output=True, text=True, check=True)
        stream = json.loads(result.stdout)['streams'][0]
        self.assertEqual(int(stream['nb_read_frames']), 4)
        self.assertEqual(stream['r_frame_rate'], '20/1')
        self.assertEqual(hashes, (sha256(self.source_path), sha256(target_path)))
        self.assertEqual(read_object(output / 'provenance.json')['target_skeleton_sha256'], hashes[1])


if __name__ == '__main__':
    unittest.main()
