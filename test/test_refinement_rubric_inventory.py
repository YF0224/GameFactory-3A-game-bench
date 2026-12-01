"""Runtime evaluation takes its inventory from the frozen rubric, without task JSONs."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from pipeline.eval.refinement import criteria, import_presence, inputs


class RubricInventoryTests(TestCase):
    def rubric(self):
        return {'game_id': 'G001_fixture', 'criteria': [
            {'id': 'import.1', 'metric': 'import', 'asset_id': 'asset_1', 'asset_kind': '3d_object', 'requirement': 'Import asset_1'},
            {'id': 'texture.1', 'metric': 'texture', 'asset_id': 'texture_only', 'asset_kind': '3d_object', 'requirement': 'Compare texture'}]}

    def test_every_import_inventory_is_identical_to_original_tasks(self):
        for path in criteria.FIXED_RUBRIC.glob('*/refinement/criteria.json'):
            game = path.parents[1].name
            with self.subTest(game=game):
                data = criteria.evaluation_criteria(game)
                tasks = inputs.load_import_tasks(game, data)
                original = {Path(t['asset_path']).name: t['asset_kind'] for t in tasks}
                self.assertEqual(criteria.import_assets(data), original)

    def test_runtime_works_without_original_tasks_and_uses_frozen_not_live_rubric(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            out = root / 'eval'
            project = out / 'input/project/Assets'
            project.mkdir(parents=True)
            (project / 'asset_1.glb').write_bytes(b'fixture')
            (out / 'manifest.json').write_text(json.dumps({'game_id': 'G001_fixture'}))
            (out / 'input/criteria.json').write_text(json.dumps(self.rubric()))
            with patch.object(criteria, 'INPUTS', root / 'missing-tasks'), \
                 patch.object(criteria, 'FIXED_RUBRIC', root / 'missing-live-rubric'), \
                 patch.object(import_presence, 'originals', return_value=[]):
                result = import_presence.evaluate(out)
            self.assertEqual(set(result['assets']), {'asset_1'})
            self.assertEqual(result['required'], 1)
            self.assertEqual(result['present'], 1)

    def test_missing_import_asset_metadata_errors_instead_of_shrinking_inventory(self):
        data = self.rubric()
        del data['criteria'][0]['asset_id']
        with self.assertRaisesRegex(ValueError, 'asset_id'):
            criteria.evaluation_criteria('G001_fixture', data)

    def test_empty_rubric_and_wrong_game_are_rejected(self):
        for data in ({'game_id': 'other', 'criteria': []}, {'game_id': 'G001_fixture', 'criteria': []}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                criteria.evaluation_criteria('G001_fixture', data)
