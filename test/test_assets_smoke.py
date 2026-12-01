"""Stdlib-only tests; safe to run without ML imports or an engine."""
from __future__ import annotations
import ast
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from pipeline.eval.assets.support.common import OUTPUTS, dump, read, validate_out
from operators.gen_3d_object.metrics import glb_header
from pipeline.eval.assets.support.resources import MetricsDeferred, assert_metrics_idle, process_snapshot


class SmokeTests(unittest.TestCase):
    def test_all_sources_parse_without_bytecode(self):
        files = list(Path('pipeline/eval/assets').rglob('*.py'))
        self.assertGreaterEqual(len(files), 15)
        for p in files:
            ast.parse(p.read_text(), filename=str(p))
    def test_renderer_adapter_has_same_18_views_for_scene_and_obj(self):
        from pipeline.eval.assets.obj.render import configured_renderer
        with tempfile.TemporaryDirectory() as tmp:
            adapter = configured_renderer(Path(tmp), scope='scene')
            source = adapter.read_text()
            self.assertNotIn("const views=presetArg==='scene'?sceneViews:", source)
            self.assertIn('R12', source)
            self.assertIn('V06_three_quarter', source)
            self.assertIn("['global',45,30]", source)
            self.assertIn("['region_se',225,55,0.6,[0.25,0,0.25]]", source)
            self.assertIn("fixed-fixture-authored-lights-disabled.v2", source)
            self.assertIn("o.visible=false", source)
            provenance = read(Path(tmp) / 'provenance.json')
            self.assertTrue(provenance['source_sha256'])
    def test_invalid_header_is_rejected(self):
        OUTPUTS.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=OUTPUTS, prefix='_unit_') as tmp:
            p = Path(tmp) / 'synthetic_invalid.glb'
            p.write_bytes(b'not a real GLB')
            with self.assertRaisesRegex(ValueError, 'Truncated'):
                glb_header(p)
    def test_resource_gate_defers_whitebox_even_when_no_sol_is_visible(self):
        with patch('pipeline.eval.assets.support.resources.process_snapshot',
                   return_value={'whitebox_batch': [{'pid': 123, 'ppid': 1}], 'sol': []}):
            with self.assertRaises(MetricsDeferred):
                assert_metrics_idle()
    def test_resource_gate_defers_orphan_sol(self):
        with patch('pipeline.eval.assets.support.resources.process_snapshot',
                   return_value={'whitebox_batch': [], 'sol': [{'pid': 123, 'ppid': 1}]}):
            with self.assertRaises(MetricsDeferred):
                assert_metrics_idle()

    def test_process_parser_ignores_shell_command_text(self):
        # A shell whose -c string *mentions* the batch is not the batch itself.
        stdout = ('11 1 /bin/zsh -c "echo pipeline.eval.whitebox.batch"\n'
                  '12 1 python -m pipeline.eval.whitebox.batch --stage pipeline\n'
                  '13 12 codex exec --model gpt-6.1-sol -\n'
                  '14 13 /opt/bin/codex exec --model gpt-6.1-sol -\n')
        with patch('pipeline.eval.assets.support.resources.subprocess.run') as p:
            p.return_value.stdout = stdout
            state = process_snapshot()
        self.assertEqual([x['pid'] for x in state['whitebox_batch']], [12])
        self.assertEqual([x['pid'] for x in state['sol']], [13])
    def test_output_write_guard_rejects_source_and_parent_directory(self):
        for path in (Path(__file__).parent, OUTPUTS, OUTPUTS.parent):
            with self.assertRaises(ValueError):
                validate_out(path)
    def test_non_finite_values_are_not_serialized(self):
        with tempfile.TemporaryDirectory(dir=OUTPUTS, prefix='_unit_') as tmp:
            p = Path(tmp) / 'synthetic.json'
            with self.assertRaises(ValueError):
                dump(p, {'score': float('nan')})
            self.assertFalse(p.exists())
            dump(p, {'score': None, 'notes': ['synthetic serialization test']})
            self.assertIsNone(read(p)['score'])

    def test_bounded_sampler_counts_only_owned_group(self):
        from pipeline.eval.assets.support.bounded import _usage, _seconds
        self.assertEqual(_seconds('1-02:03:04.5'), 93784.5)
        with patch('pipeline.eval.assets.support.bounded.subprocess.run') as p:
            p.return_value.stdout = '777 1024 00:00.50\n888 9999 00:30.00\n777 512 00:00.25\n'
            self.assertEqual(_usage(777), (1536, .75, 2))
    def test_local_probe_requires_owned_bounded_launcher(self):
        from pipeline.eval.assets.obj.local_probe import worker
        with patch.dict('os.environ', {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, 'bounded launcher'):
                worker(None)
    def test_bounded_rejects_large_cpu_target_before_launch(self):
        from pipeline.eval.assets.support.bounded import run_bounded
        with self.assertRaisesRegex(ValueError, '<=5%'):
            run_bounded('unused', [], OUTPUTS / '_should_not_exist', cpu_fraction=.5)
    def test_smoke_does_not_import_sol_judge(self):
        self.assertNotIn('pipeline.eval.assets.batch_run', sys.modules)
        self.assertNotIn('pipeline.eval.assets.codex', sys.modules)


if __name__ == '__main__':
    unittest.main()
