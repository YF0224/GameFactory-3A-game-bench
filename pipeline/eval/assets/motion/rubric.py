"""Read the frozen motion prompt and judge instructions from the asset rubric."""
from __future__ import annotations

from pathlib import Path

from .common import BENCH_ROOT, identifier, read_object, sha256


def load_motion_rubric(task, *, rubric_root=None):
    root = Path(rubric_root) if rubric_root is not None else BENCH_ROOT / 'test_data/rubric'
    game, task_id = identifier(task['game_id']), identifier(task['task_id'])
    path = root / game / 'asset/rubric.json'
    data = read_object(path)
    if data.get('game_id') != game:
        raise ValueError(f'Motion rubric game_id mismatch: {path}')
    motion = data.get('motion', {}).get(task_id)
    policy = data.get('motion_judge', {})
    if not isinstance(motion, dict) or not isinstance(motion.get('prompt'), str) or not motion['prompt'].strip():
        raise ValueError(f'Missing frozen motion prompt: {path} [motion/{task_id}]')
    if not isinstance(policy.get('prompt'), str) or not policy['prompt'].strip():
        raise ValueError(f'Missing frozen motion judge instructions: {path} [motion_judge/prompt]')
    return {'path': str(path.resolve()), 'sha256': sha256(path), 'task_id': task_id,
            'prompt': motion['prompt'], 'judge_prompt': policy['prompt'],
            'excluded_scope': policy.get('excluded_scope', []),
            'game_context': data.get('game_style', {}).get('art_direction_verbatim', '')}


def judge_context(task):
    """Keep identification, excluding raw generation prompts/plans/documents."""
    return {'task': {key: task[key] for key in ('game_id', 'task_id', 'task_type', 'character') if key in task}}
