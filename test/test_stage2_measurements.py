"""Offline regression checks for measurement boundaries and unchanged score policy."""
import ast
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch


class MeasurementBoundaryTests(unittest.TestCase):
    def test_lightweight_entries_do_not_load_models_or_legacy_runners(self):
        code = '''
import sys
import pipeline.eval.assets
from operators.gen_3d_object.metrics import probe_glb, glb_header
assert not {'numpy', 'torch', 'pyiqa', 'trimesh'} & sys.modules.keys()
assert 'pipeline.eval.assets.run' not in sys.modules
assert 'pipeline.eval.assets.batch_run' not in sys.modules
'''
        subprocess.run([sys.executable, '-B', '-c', code], check=True)

    def test_measurements_have_no_reverse_evaluator_dependency(self):
        for path in Path('operators').glob('*/metrics/*.py'):
            if path.name == 'image_proxy_quality.py':
                continue  # Existing legacy row adapter is outside this migration.
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    self.assertFalse((node.module or '').startswith('pipeline.eval'), str(path))
                elif isinstance(node, ast.Import):
                    self.assertFalse(any(a.name.startswith('pipeline.eval') for a in node.names), str(path))

    def test_audio_cached_metrics_do_not_require_image_packages(self):
        from pipeline.eval.assets import pre_judge
        from pipeline.eval.assets.support.common import sha
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'audio.wav'
            source.write_bytes(b'cached waveform fixture')
            row = dict(asset_id='sound', kind='audio', path=str(source), sha256=sha(source), task={})
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps(dict(case_dir=str(root), assets=[row])))
            (root / 'sound').mkdir()
            (root / 'sound/local.json').write_text(json.dumps(dict(
                asset_id='sound', kind='audio', artifact_sha256=row['sha256'], failures=[],
                metrics=dict(audiobox=dict(status='OK', score=80), clap=dict(status='UNVERIFIED')))))
            def version(name):
                self.assertEqual(name, 'numpy')
                return 'fixture'
            with patch('pipeline.eval.assets.support.resources.assert_metrics_idle'), \
                 patch('pipeline.eval.assets.pre_judge.validate_out', return_value=root), \
                 patch('pipeline.eval.assets.obj.inventory.style_context', return_value={}), \
                 patch('pipeline.eval.assets.pre_judge.importlib.metadata.version', side_effect=version):
                pre_judge.run(manifest, root)
            environment = json.loads((root / 'environment.json').read_text())
            self.assertIsNone(environment['iqa_implementation'])
            self.assertEqual(environment['packages'], {'numpy': 'fixture'})

    def test_resource_gate_runs_before_mesh_measurement(self):
        from pipeline.eval.assets.obj.quality import geometry_quality
        from pipeline.eval.assets.support.resources import MetricsDeferred
        with patch('pipeline.eval.assets.obj.quality.assert_metrics_idle', side_effect=MetricsDeferred('busy')), \
             patch('pipeline.eval.assets.obj.quality.measure_geometry') as measure:
            with self.assertRaises(MetricsDeferred):
                geometry_quality('unused.glb', {})
            measure.assert_not_called()

    def test_error_redaction_survives_legacy_runner_removal(self):
        from pipeline.eval.assets.support.common import safe_error
        with patch.dict('os.environ', {'STAGE2_TEST_API_KEY': 'test-secret-value'}):
            message = safe_error(RuntimeError('failed using test-secret-value'))
        self.assertNotIn('test-secret-value', message)
        self.assertIn('[REDACTED]', message)

    def test_migrated_audio_and_bvh_probes_work_without_evaluator_helpers(self):
        import wave
        from operators.gen_audio.metrics import probe_audio
        from operators.gen_motion.metrics import probe_bvh
        bvh = '''HIERARCHY
ROOT Hips
{
 OFFSET 0 0 0
 CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation
 JOINT LeftFoot
 {
  OFFSET 0 -1 0
  CHANNELS 3 Zrotation Xrotation Yrotation
  End Site
  {
   OFFSET 0 -1 0
  }
 }
}
MOTION
Frames: 2
Frame Time: 0.05
0 2 0 0 0 0 0 0 0
1 2 0 0 0 0 0 0 0
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            audio = root / 'silence.wav'
            with wave.open(str(audio), 'wb') as stream:
                stream.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
                stream.writeframes(b'\x00\x00' * 800)
            facts = probe_audio(audio)
            self.assertEqual(facts['duration_s'], .1)
            self.assertEqual(facts['clipping_ratio'], 0)
            self.assertEqual(facts['silent_window_ratio'], 1)
            motion = root / 'motion.bvh'
            motion.write_text(bvh)
            facts = probe_bvh(motion)
            self.assertEqual(facts['joints'], 2)
            self.assertEqual(facts['frames'], 2)
            self.assertEqual(facts['root_travel'], (1, 0))
            renderer = unittest.mock.Mock(return_value={'frames': ['fixture.png']})
            result = probe_bvh(motion, preview_dir=root / 'preview', preview_renderer=renderer)
            self.assertEqual(result['preview'], {'frames': ['fixture.png']})
            renderer.assert_called_once()
            with self.assertRaisesRegex(ValueError, 'explicit preview_renderer'):
                probe_bvh(motion, preview_dir=root / 'missing-runtime')


@unittest.skipUnless(importlib.util.find_spec('trimesh'), 'requires asset metric environment')
class GeometryPolicyTests(unittest.TestCase):
    def test_instanced_textured_mesh_keeps_object_and_scene_scores(self):
        import numpy as np
        import trimesh
        from PIL import Image
        from operators.gen_3d_object.metrics import measure_geometry, glb_header, probe_glb
        from pipeline.eval.assets.obj.quality import geometry_quality, scene_geometry_quality
        with tempfile.TemporaryDirectory() as directory:
            mesh = trimesh.creation.box()
            mesh.visual = trimesh.visual.TextureVisuals(
                uv=np.zeros((len(mesh.vertices), 2)), image=Image.new('RGB', (32, 32), 'white'))
            scene = trimesh.Scene()
            scene.add_geometry(mesh, geom_name='cube', node_name='first')
            transform = np.eye(4)
            transform[0, 3] = 3
            scene.graph.update(frame_to='second', matrix=transform, geometry='cube')
            path = Path(directory) / 'mesh.glb'
            path.write_bytes(scene.export(file_type='glb'))
            task = dict(decimation_target=24, texture_size=32)
            raw = measure_geometry(path, task)
            self.assertNotIn('geometry_subscore', raw)
            self.assertEqual(raw['raw']['triangles'], 24)
            self.assertEqual(raw['raw']['texture_match_fraction'], 1)
            self.assertTrue(glb_header(path)['header_ok'])
            self.assertTrue(probe_glb(path)['delivered'])
            with patch('pipeline.eval.assets.obj.quality.assert_metrics_idle'):
                scored = geometry_quality(path, task)
                self.assertEqual(scored['geometry_subscore'], 100)
                self.assertEqual(scene_geometry_quality(path, task, scored)['score'], 100)
                without_target = geometry_quality(path, {'texture_size': 32})
                self.assertIsNone(without_target['geometry_subscore'])
                self.assertEqual(scene_geometry_quality(path, {}, without_target)['score'], 100)
                wrong_target = geometry_quality(path, dict(decimation_target=48, texture_size=64))
                self.assertAlmostEqual(wrong_target['geometry_subscore'], 70)
                self.assertEqual(scene_geometry_quality(path, {}, wrong_target)['score'], 75)

    def test_undecodable_mesh_does_not_become_zero(self):
        from pipeline.eval.assets.obj.quality import geometry_quality
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'invalid.glb'
            path.write_bytes(b'not a GLB')
            with patch('pipeline.eval.assets.obj.quality.assert_metrics_idle'):
                result = geometry_quality(path, {})
            self.assertIsNone(result['geometry_subscore'])
            self.assertFalse(result['raw']['load_ok'])


@unittest.skipUnless(importlib.util.find_spec('torch') and importlib.util.find_spec('pyiqa'),
                     'requires asset metric environment')
class ImageInferenceTests(unittest.TestCase):
    def test_repeated_brisque_inference_restores_support_vectors(self):
        import torch
        from PIL import Image
        from operators.gen_3d_object.metrics import ImageQuality
        class Model:
            device = torch.device('cpu')
            net = SimpleNamespace(sv=torch.arange(6).reshape(2, 3))
            def __call__(self, image):
                self.net.sv = self.net.sv.T
                return image.mean() * 100
        model = Model()
        original = model.net.sv.clone()
        with patch('pyiqa.create_metric', return_value=model) as create:
            iqa = ImageQuality()
            iqa.device = 'cpu'
            image = Image.new('RGBA', (8, 8), (255, 0, 0, 0))
            a = iqa.score('brisque', image)
            b = iqa.score('brisque', image)
        self.assertAlmostEqual(a, b)
        self.assertTrue(torch.equal(model.net.sv, original))
        create.assert_called_once()


if __name__ == '__main__':
    unittest.main()
