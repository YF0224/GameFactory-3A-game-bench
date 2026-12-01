"""Original import inventories must migrate intact and fail before paid calls."""
import hashlib
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from pipeline.eval.refinement import criteria, inputs


class RefinementInputTests(TestCase):
    def fixture(self, root):
        folder = root / 'G001_fixture'
        folder.mkdir(parents=True)
        tasks = [{'game_id': 'G001_fixture', 'import_id': 'import.1', 'asset_path': '/assets/asset_1', 'asset_kind': '3d_object'}]
        frozen = {'criteria': [{'id': 'import.1', 'metric': 'import', 'asset_id': 'asset_1', 'asset_kind': '3d_object'}]}
        path = folder / 'import.json'
        path.write_text(json.dumps(tasks))
        (folder / 'criteria.json').write_text(json.dumps(frozen))
        return folder, tasks, frozen

    def test_all_task_inventories_match_rubric_without_migration_receipts(self):
        folders = sorted(criteria.INPUTS.glob('G*'))
        self.assertEqual(len(folders), 13)
        for folder in folders:
            with self.subTest(game=folder.name):
                self.assertFalse((folder / 'import_source.json').exists())
                self.assertFalse((folder / 'task_sources.json').exists())
                bundle = inputs.load_refinement_tasks(folder.name)
                self.assertEqual(set(bundle), {'mechanic_gamefeel', 'vfx', 'import', 'initgame'})
                source = bundle['initgame'][0]
                chosen = source['selected_project']
                self.assertFalse((folder / 'refine.json').exists())
                self.assertEqual(chosen['project_root'],
                                 f'test_data/eval_data/refinement/games/{folder.name}/project')
                self.assertTrue(chosen['launch_entry'].startswith(chosen['project_root'] + '/'))
                self.assertEqual(source['download']['repo_id'], 'YY222/bench')
                if chosen['engine'] == 'unity3d':
                    self.assertTrue(chosen['launch_entry'].endswith('.unity'))

    def test_missing_original_does_not_infer_inventory_from_rubric(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            folder, _, _ = self.fixture(root)
            (folder / 'import.json').unlink()
            with patch.object(criteria, 'INPUTS', root):
                with self.assertRaisesRegex(FileNotFoundError, 'missing original'):
                    inputs.load_import_tasks('G001_fixture', json.loads((folder / 'criteria.json').read_text()))

    def test_inventory_must_match_frozen_evaluation_rows(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            _, _, frozen = self.fixture(root)
            frozen['criteria'][0]['asset_id'] = 'different_asset'
            with patch.object(criteria, 'INPUTS', root), self.assertRaisesRegex(ValueError, 'inventory differs'):
                inputs.load_import_tasks('G001_fixture', frozen)

    def test_missing_or_mismatched_non_import_tasks_are_rejected(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            folder, _, frozen = self.fixture(root)
            with patch.object(criteria, 'INPUTS', root):
                with self.assertRaises(FileNotFoundError):
                    inputs.load_refinement_tasks('G001_fixture', frozen)
                (folder / 'mechanic_gamefeel.json').write_text(json.dumps([
                    {'game_id': 'G001_fixture', 'selection_id': 'mechanic.1', 'selection_kind': 'mechanic'}]))
                (folder / 'vfx.json').write_text('[]')
                with self.assertRaisesRegex(ValueError, 'mechanic/gamefeel/vfx inventory differs'):
                    inputs.load_refinement_tasks('G001_fixture', frozen)
                frozen['criteria'].append({'id': 'mechanic.1', 'metric': 'mechanic'})
                bundle = inputs.load_refinement_tasks('G001_fixture', frozen)
                self.assertEqual(len(bundle['mechanic_gamefeel']), 1)
                self.assertEqual(bundle['vfx'], [])

    def test_cli_checks_rubric_before_standard_model_calls(self):
        with patch.object(sys, 'path', [str(Path('scripts/eval').resolve())] + sys.path):
            main = runpy.run_path('scripts/eval/evaluate.py')['main']
        with TemporaryDirectory() as directory:
            run = Path(directory)
            (run / 'delivery.json').write_text(json.dumps({'game_id': 'G001_fixture'}))
            standard = Mock()
            with patch.dict(main.__globals__, {
                    'deliveries': lambda *a: [('sol', 'G001_fixture', run)],
                    'select_cases': lambda *a: [], 'validate': lambda *a: [],
                    'ensure_standards': standard}), \
                 patch.object(criteria, 'evaluation_criteria', side_effect=FileNotFoundError('rubric missing')):
                with self.assertRaises(SystemExit) as caught:
                    main(['--stage', '3'])
            self.assertEqual(caught.exception.code, 2)
            standard.assert_not_called()
