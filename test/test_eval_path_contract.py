"""Check generation inputs, startup entries and evaluation path boundaries offline."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import re

import pytest

from scripts.eval._common import all_cases, select_cases
from scripts.eval.gen import stage1, stage3
from pipeline.eval.whitebox.core import delivery, paths, prepare
from pipeline.eval.assets.motion import cli
from pipeline.eval.assets.support.common import ASSETS, OUTPUTS


def test_unity_worker_override_preserves_import_failure(tmp_path, monkeypatch):
    import time
    from pipeline.eval.whitebox.record import record
    from pipeline.eval.whitebox.core.llm import HarnessError
    monkeypatch.setenv('A3GAME_UNITY_JOB_WORKER_COUNT', '1')
    (tmp_path / 'import.log').write_text('Native shutdown failed')
    result = {'exit_code': -6, 'timeout': False}
    with patch.object(record, '_run', return_value=result) as run:
        with pytest.raises(HarnessError, match='without a diagnosed compile error'):
            record._unity_import('editor', tmp_path / 'project', tmp_path,
                                 {'engine_startup_ms': 1000}, time.monotonic() + 10)
    command = run.call_args.args[0]
    assert command[command.index('-job-worker-count') + 1] == '1'
    assert not result['product_errors']


def test_engine_normal_priority_preserves_nonzero_result(tmp_path, monkeypatch):
    from pipeline.eval.whitebox.record import record
    monkeypatch.setenv('A3GAME_ENGINE_NICE', '0')
    with patch.object(record.subprocess, 'run', return_value=SimpleNamespace(returncode=7)) as run:
        result = record._run(['editor', '-quit'], tmp_path / 'console.log', timeout=1)
    assert run.call_args.args[0] == ['editor', '-quit']
    assert result['exit_code'] == 7
    assert result['nice'] == 0
    assert not result['timeout']


def test_all_generation_requirements_match_evaluation_inputs_and_filters():
    cases = all_cases()
    assert len(cases) == 60
    for game in cases:
        requirement = prepare.case_dir(game) / 'general_requirement.txt'
        assert delivery.case_requirement(game) == requirement
        assert stage1.case_info(game)['engine'] == delivery.case_engine(game)
    for engine in delivery.ENGINES:
        selected = select_cases(None, engine)
        assert selected
        assert all(delivery.case_engine(game) == engine for game in selected)


def test_stage1_render_binds_every_case_and_actual_run_id():
    for game in all_cases():
        root = paths.STAGE_OUTPUT_ROOTS['whitebox'] / 'gpt_sol6p1' / game / 'path_audit'
        prompt = stage1.render('sol', game, root.name, root)
        assert not re.findall(r'\{[A-Z_]+\}', prompt)
        assert 'run_id="path_audit"' in prompt
        assert str(delivery.case_requirement(game)) in prompt


def test_canonical_requirement_takes_priority_over_legacy(tmp_path, monkeypatch):
    current, legacy = tmp_path / 'current', tmp_path / 'legacy'
    for root, engine in ((current, 'godot'), (legacy, 'ue5')):
        path = root / 'G001_fixture/general_requirement.txt'
        path.parent.mkdir(parents=True)
        path.write_text('engine: ' + engine)
    monkeypatch.setattr(delivery, 'EVAL_DATA', current)
    monkeypatch.setattr(delivery, 'SAMPLES', legacy)
    assert delivery.case_engine('G001_fixture') == 'godot'
    (current / 'G001_fixture/general_requirement.txt').unlink()
    assert delivery.case_engine('G001_fixture') == 'ue5'


def test_unity_version_marker_resolves_authored_scene_and_rejects_ambiguity(tmp_path):
    project = tmp_path / 'project'
    scenes = project / 'Assets/Scenes'
    scenes.mkdir(parents=True)
    marker = project / 'ProjectSettings/ProjectVersion.txt'
    marker.parent.mkdir()
    marker.write_text('m_EditorVersion: 6000.0.0f1')
    (scenes / 'Main.unity').write_text('authored scene')
    kwargs = dict(project=project, engine='unity3d', entry='ProjectSettings/ProjectVersion.txt')
    assert stage3.source_project('G001_fixture', **kwargs)['entry'] == 'Assets/Scenes/Main.unity'
    (scenes / 'Other.unity').write_text('another scene')
    with pytest.raises(ValueError, match='explicit scene entry'):
        stage3.source_project('G001_fixture', **kwargs)
    (marker.parent / 'EditorBuildSettings.asset').write_text(
        '  m_Scenes:\n  - enabled: 1\n    path: Assets/Scenes/Other.unity\n    guid: abc\n')
    assert stage3.source_project('G001_fixture', **kwargs)['entry'] == 'Assets/Scenes/Other.unity'


def test_motion_cli_defaults_to_download_root_without_calls_or_writes():
    args = SimpleNamespace(asset_manifest=None, motion_tasks=Path('fixture.jsonl'),
        games=None, list=False, motion_config=Path('runtime.json'), no_sol=True,
        asset_phase='local', asset_output=None, run_id='audit', asset_root=None,
        motion_manifest=[], models=None, motion_require_retarget=False, motion_force=False)
    task = {'game_id': 'G001_fixture', 'task_id': 'G001_mot_001', 'task_type': 'humanoid'}
    with patch.object(cli, 'selected_tasks', return_value=[task]), \
            patch.object(cli.pipeline, 'main', return_value=0) as run:
        assert cli.run(args, None) == 0
    argv = run.call_args.args[0]
    assert argv[argv.index('--output-root') + 1] == str(ASSETS)
    assert paths.EVAL_ROOTS['assets'] == OUTPUTS


@pytest.mark.parametrize("mode", ["--source-only", "--plan-only"])
def test_first_source_or_plan_run_prepares_required_standards(tmp_path, monkeypatch, mode):
    import importlib.util
    import json
    root = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(root / "scripts/eval"))
    spec = importlib.util.spec_from_file_location("eval_entry_contract", root / "scripts/eval/evaluate.py")
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    run = tmp_path / "sol/G001_fixture/first_run"
    run.mkdir(parents=True)
    (run / "delivery.json").write_text(json.dumps({"game_id": "G001_fixture", "engine": "godot"}))
    monkeypatch.setattr(entry, "validate", lambda run: [])
    monkeypatch.setattr(entry.prepare, "prepare", lambda *a, **k: {})
    monkeypatch.setattr(entry.pipeline, "run", lambda *a, **k: {"total": None, "complete": False})
    with patch.object(entry, "ensure_standards", return_value=True) as standards:
        assert entry._main(["--stage", "1", "--run-dir", str(run), mode]) == 0
    standards.assert_called_once_with("G001_fixture", "whitebox", entry.DEFAULT_JUDGE)
