"""Frozen prompt inventory and scope checks; no model calls."""
import hashlib
import json
from pathlib import Path
import unittest

from pipeline.eval.assets.motion.common import BENCH_ROOT
from pipeline.eval.assets.motion.rubric import load_motion_rubric


class MotionRubricTests(unittest.TestCase):
    def test_all_humanoid_tasks_have_frozen_prompt_copies(self):
        count = 0
        for catalog in (BENCH_ROOT / 'test_data/eval_data/init_game').glob('*/motion/motion_tasks.jsonl'):
            rubric = json.loads((BENCH_ROOT / 'test_data/rubric' / catalog.parent.parent.name / 'asset/rubric.json').read_text())
            for raw in catalog.read_text().splitlines():
                if not raw.strip() or raw.lstrip().startswith('//'):
                    continue
                task = json.loads(raw)
                if task.get('task_type') != 'humanoid':
                    continue
                with self.subTest(task=task['task_id']):
                    original = task['prompt']
                    expected = original.replace(' with a confident grin', '').replace(
                        ' and laughs in triumph', ' in triumph').replace(
                        'roars with both arms spread wide', 'spreads both arms wide')
                    bound = load_motion_rubric(task)
                    self.assertEqual(bound['prompt'], expected)
                    source = rubric['motion'][task['task_id']]['source']
                    self.assertEqual(source['original_prompt_sha256'], hashlib.sha256(original.encode()).hexdigest())
                    self.assertIn('Facial expressions', bound['judge_prompt'])
                    self.assertIn('outside scope', bound['judge_prompt'])
                    count += 1
        self.assertGreater(count, 0)

    def test_facial_text_is_removed_but_body_action_is_retained(self):
        game = 'G003_gggame_courtyard_rps'
        bound = load_motion_rubric({'game_id': game, 'task_id': 'G003_mot_001'})
        self.assertEqual(bound['prompt'], 'Anime boy winds up and throws a rock-paper-scissors pose, in-place')
        self.assertNotIn('confident grin', bound['prompt'])
        self.assertTrue(Path(bound['path']).is_file())


if __name__ == '__main__':
    unittest.main()
