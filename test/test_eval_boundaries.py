"""Offline checks for suite aliases, migrated assets and automatic standards."""
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from pipeline.eval.refinement import import_presence, texture_ingame
from pipeline.eval.whitebox import core
from pipeline.eval.whitebox.core import standards, suites
from pipeline.eval.whitebox.evidence import asset_views, evidence
from pipeline.eval.whitebox.plan import plan
from pipeline.eval.whitebox.record import record


class EvalBoundaryTests(TestCase):
    def test_refinement_alias_enables_asset_capture_and_coverage(self):
        for suite in ('stage3', 'refinement'):
            with self.subTest(suite=suite), TemporaryDirectory() as directory:
                root = Path(directory)
                (root / 'manifest.json').write_text(json.dumps({'suite': suite}))
                with patch.dict('os.environ', {'A3GAME_ASSET_EVENTS_OFF': '0', 'A3GAME_PLAN_COVERAGE': '1',
                                              'A3GAME_ASSET_SHOTS': '1', 'A3GAME_UE_ASSET_SHOTS': '1'}):
                    self.assertTrue(record._stage3(root))
                    self.assertTrue(plan.full_coverage({'suite': suite}))
                    with patch.object(import_presence, 'evaluate', return_value={'assets': {}}) as evaluate:
                        self.assertIsNone(record._unity_asset_shot_plan(root, root))
                        evaluate.assert_called_once_with(root)
                    with patch.object(import_presence, 'evaluate', return_value={'assets': {}}) as evaluate:
                        self.assertIsNone(record._ue_asset_shot_plan(root, root))
                        evaluate.assert_called_once_with(root)

    def test_evidence_import_keys_resolve_refinement_module(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            def collect(out):
                (out / 'import_presence.json').write_text(json.dumps({'assets': {
                    'asset': {'project_files': ['Content/Models/asset.uasset']}}}))
            with patch.object(import_presence, 'evaluate', side_effect=collect) as evaluate:
                keys = evidence._asset_keys(root)
            evaluate.assert_called_once_with(root)
            self.assertIn('/game/models/asset', keys['asset'])
            with patch.object(texture_ingame, 'latest_shots', return_value=None) as shots:
                self.assertEqual(evidence._ingame_shot_items(root, set()), [])
            shots.assert_called_once_with(root)

    def test_unity_compatibility_imports_resolve_real_locations(self):
        self.assertEqual(core.unity_input.__name__, 'engine_adapters.unity3d.playtest.unity_input')
        self.assertEqual(core.unity_editor.__name__, 'engine_adapters.unity3d.playtest.unity_editor')
        for name in ('unity_authored_builder', 'unity_authored_scene', 'unity_natural_entry'):
            self.assertEqual(getattr(core, name).__name__, 'pipeline.eval.repair.' + name)
        self.assertTrue((asset_views.HERE / 'GameFactory3AAssetViews.cs').is_file())

    def test_missing_standards_are_drafted_and_auto_approved(self):
        with patch.object(sys, 'path', [str(Path('scripts/eval').resolve())] + sys.path):
            ensure = runpy.run_path('scripts/eval/evaluate.py')['ensure_standards']
        for suite in ('whitebox', 'refinement'):
            with self.subTest(suite=suite), TemporaryDirectory() as directory:
                folder = Path(directory)
                with patch.object(suites, 'get') as get, \
                     patch.object(standards, 'bench_dir', return_value=folder), \
                     patch.object(standards, 'load') as load, \
                     patch.object(standards, 'draft', return_value={'failed': []}) as draft, \
                     patch.object(standards, 'approve') as approve:
                    get.return_value.build.return_value = {'version': 'fixed', 'criteria': []}
                    self.assertTrue(ensure('G001', suite, 'test'))
                    draft.assert_called_once()
                    approve.assert_called_once_with(folder, reviewer='auto')
                    load.assert_called_once_with(suite, 'fixed', 'G001', [])

    def test_existing_approved_standards_are_validated_without_regeneration(self):
        with patch.object(sys, 'path', [str(Path('scripts/eval').resolve())] + sys.path):
            ensure = runpy.run_path('scripts/eval/evaluate.py')['ensure_standards']
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'approved.json').write_text('{}')
            with patch.object(suites, 'get') as get, \
                 patch.object(standards, 'bench_dir', return_value=folder), \
                 patch.object(standards, 'load', side_effect=ValueError('changed')) as load, \
                 patch.object(standards, 'draft') as draft, patch.object(standards, 'approve') as approve:
                get.return_value.build.return_value = {'version': 'fixed', 'criteria': []}
                self.assertFalse(ensure('G001', 'refinement', 'test'))
                draft.assert_not_called()
                approve.assert_not_called()
                load.assert_called_once()

    def test_missing_standard_stops_before_prepare_or_evaluation(self):
        with patch.object(sys, 'path', [str(Path('scripts/eval').resolve())] + sys.path):
            main = runpy.run_path('scripts/eval/evaluate.py')['main']
        with TemporaryDirectory() as directory:
            run = Path(directory)
            (run / 'delivery.json').write_text(json.dumps({'game_id': 'G001_fixture'}))
            with patch.dict(main.__globals__, {
                    'deliveries': lambda *a: [('sol', 'G001_fixture', run)],
                    'select_cases': lambda *a: [], 'validate': lambda *a: [],
                    'ensure_standards': lambda *a: False}), \
                 patch('pipeline.eval.refinement.criteria.evaluation_criteria', return_value={}), \
                 patch('pipeline.eval.whitebox.core.pipeline.run') as evaluate, \
                 patch('pipeline.eval.whitebox.core.prepare.prepare') as prepare:
                with self.assertRaises(SystemExit) as caught:
                    main(['--stage', '3'])
                self.assertEqual(caught.exception.code, 2)
                evaluate.assert_not_called()
                prepare.assert_not_called()
