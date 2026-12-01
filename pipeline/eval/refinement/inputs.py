"""Original refinement tasks under eval_data/refinement/task/<GameID>."""
from pathlib import Path

from ..whitebox.core.paths import read_json
from . import criteria


def load_import_tasks(game_id: str, frozen: dict | None = None) -> list[dict]:
    """Load original tasks; never reconstruct the required inventory from criteria."""
    folder = criteria.INPUTS / game_id
    path = folder / 'import.json'
    if not path.is_file():
        raise FileNotFoundError(f'{game_id}: missing original import task list; expected {folder / "import.json"}')
    tasks = read_json(path)
    if not isinstance(tasks, list):
        raise ValueError(f'{game_id}: import task list must be an array')
    inventory = []
    for task in tasks:
        if task.get('game_id') != game_id:
            raise ValueError(f'{game_id}: import task belongs to another game')
        inventory.append((task['import_id'], Path(task['asset_path']).name, task['asset_kind']))
    if len({item[0] for item in inventory}) != len(inventory):
        raise ValueError(f'{game_id}: duplicate import task id')
    data = frozen if frozen is not None else criteria.build(game_id)
    rows = [(r['id'], r['asset_id'], r['asset_kind']) for r in data['criteria'] if r['metric'] == 'import']
    if sorted(inventory) != sorted(rows):
        raise ValueError(f'{game_id}: original import task inventory differs from evaluation criteria')
    return tasks


def load_refinement_tasks(game_id: str, frozen: dict | None = None) -> dict:
    """Validate all task dimensions against the fixed/frozen evaluation inventory."""
    data = frozen if frozen is not None else criteria.build(game_id)
    result = {'import': load_import_tasks(game_id, data)}
    folder = criteria.INPUTS / game_id
    for name in ('mechanic_gamefeel.json', 'vfx.json', 'initgame.json'):
        path = folder / name
        if name == 'initgame.json' and not path.is_file():
            continue  # historical task-only callers do not need generation metadata
        result[path.stem] = read_json(path)
    inventory = []
    for key in ('mechanic_gamefeel', 'vfx'):
        tasks = result[key]
        if not isinstance(tasks, list):
            raise ValueError(f'{game_id}: {key} task list must be an array')
        for task in tasks:
            if task.get('game_id') != game_id:
                raise ValueError(f'{game_id}: {key} task belongs to another game')
            if key == 'mechanic_gamefeel':
                metric = task['selection_kind']
                if metric not in ('mechanic', 'gamefeel'):
                    raise ValueError(f'{game_id}: invalid selection_kind: {metric}')
                ident = task['selection_id']
            else:
                metric = 'vfx'
                ident = task['selection_id'] if 'selection_id' in task else task['gamefeel_id']
            inventory.append((ident, metric))
    rows = [(r['id'], r['metric']) for r in data['criteria'] if r['metric'] in ('mechanic', 'gamefeel', 'vfx')]
    if len({i for i, _ in inventory}) != len(inventory) or sorted(inventory) != sorted(rows):
        raise ValueError(f'{game_id}: original mechanic/gamefeel/vfx inventory differs from evaluation criteria')
    return result
