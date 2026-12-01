"""Offline checks for generation, recovery and delivery into the unified evaluator."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from scripts.eval import generate
from scripts.eval.gen import stage3, stage3_queue, stage3_recovery
from scripts.eval.gen.agents import Result
from scripts.eval.gen.jobs import Job
from scripts.eval.gen.paths import read_json, write_json
from pipeline.eval.whitebox.core.delivery import validate


@pytest.fixture
def case(tmp_path, monkeypatch):
    gid = 'G001_fixture'
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'project.godot').write_text('[application]\nrun/main_scene="res://main.tscn"\n')
    (source / 'main.tscn').write_text('[gd_scene format=3]\n[node name="Root" type="Node"]\n')
    (source / 'Binaries').mkdir()
    (source / 'Binaries' / 'authored.bin').write_bytes(b'authored plugin')
    folder = tmp_path / 'inputs' / gid
    write_json(folder / 'initgame.json', [{'game_id': gid, 'selected_project': {
        'project_root': str(source), 'launch_entry': str(source / 'project.godot'), 'engine': 'godot'}}])
    write_json(folder / 'mechanic_gamefeel.json', [{'selection_id': 'mechanic.1', 'repair_goal': 'move'}])
    write_json(folder / 'vfx.json', [])
    write_json(folder / 'import.json', [{'import_id': 'import.1', 'task_id': 'obj_1', 'asset_kind': '3d_object'}])
    req = tmp_path / 'requirement.txt'
    req.write_text('engine: godot\ntier: S\nA game')
    monkeypatch.setattr(stage3, 'requirement_path', lambda game: req)
    monkeypatch.setattr(stage3, 'IMPORT_DETAIL', tmp_path / 'no-details')
    monkeypatch.setattr('scripts.eval.gen.runner.check_disk', lambda p: 10**12)
    monkeypatch.setattr(stage3, 'check_disk', lambda p: 10**12)
    options = {'inputs_root': folder.parent, 'output_root': tmp_path / 'out', 'asset_root': tmp_path / 'assets'}
    return SimpleNamespace(gid=gid, source=source, options=options, root=tmp_path)


def test_source_uses_downloaded_project_from_initgame(case):
    folder = case.options['inputs_root'] / case.gid
    chosen = {'engine': 'godot', 'project_root': str(case.source),
              'launch_entry': str(case.source / 'project.godot')}
    write_json(folder / 'initgame.json', [{'game_id': case.gid, 'selected_project': chosen}])
    result = stage3.source_project(case.gid, inputs_root=folder.parent)
    assert result['root'] == str(case.source)
    assert result['entry'] == 'project.godot'
    assert result['origin'] == 'initgame.json'


def test_invalid_initgame_cannot_silently_select_another_source(case):
    folder = case.options['inputs_root'] / case.gid
    write_json(folder / 'initgame.json', [{'game_id': 'G999_wrong'}])
    with pytest.raises(ValueError, match='exactly one source game'):
        stage3.source_project(case.gid, inputs_root=folder.parent)


class Agent:
    def __init__(self, fail_first=False):
        self.calls = []
        self.fail_first = fail_first

    def start(self, prompt, **kwargs):
        return self.call('start', None, **kwargs)

    def resume(self, session, prompt, **kwargs):
        return self.call('resume', session, **kwargs)

    def call(self, kind, session, *, cwd, log_dir, **kwargs):
        self.calls.append((kind, session))
        n = int(log_dir.name.split('_')[-1])
        sid = session or f'session-{n}'
        if self.fail_first and len(self.calls) == 1:
            return Result(sid, 1, True, False, 'transport timeout')
        # A complete current-round status is needed to stop early.
        write_json(cwd / 'repair_status.json', {'game_id': 'G001_fixture', 'round': n,
                   'completed_task_ids': ['mechanic.1', 'import.1'], 'remaining_tasks': []})
        return Result(sid, 0, False, True)


def test_generates_delivery_and_preserves_original_and_authored_binary(case):
    job, _ = stage3.prepare_job('sol', case.gid, 'run', **case.options)
    assert (job.root / 'project/Binaries/authored.bin').read_bytes() == b'authored plugin'
    agent = Agent()
    result = stage3.run_job(job, agent, {})
    assert result.status == 'done'
    assert len(agent.calls) == 1
    delivery = read_json(job.root / 'delivery.json')
    assert delivery['rounds_used'] == 1
    assert delivery['source']['path'] == str(case.source)
    assert not (case.source / 'repair_status.json').exists()
    assert validate(job.root) == []


def test_failed_attempt_never_finishes_or_resets_budget(case):
    job, _ = stage3.prepare_job('sol', case.gid, 'run', max_rounds=2, **case.options)
    agent = Agent(fail_first=True)
    result = stage3.run_job(job, agent, {})
    assert result.status == 'failed'
    assert len(result.rounds) == 1
    assert not (job.root / 'delivery.json').exists()
    assert stage3_recovery.inspect(job.root)['remaining_rounds'] == 1
    result = stage3.run_job(job, agent, {}, resume_failed=True)
    assert result.status == 'done'
    assert len(result.rounds) == 2
    assert agent.calls == [('start', None), ('resume', 'session-1')]


def test_no_session_or_exhausted_budget_does_not_spend_another_call(case):
    job, _ = stage3.prepare_job('sol', case.gid, 'run', max_rounds=1, **case.options)
    agent = Agent(fail_first=True)
    stage3.run_job(job, agent, {})
    stage3.run_job(job, agent, {}, resume_failed=True)
    assert len(agent.calls) == 1
    assert not stage3_recovery.inspect(job.root)['recoverable']


def test_fresh_policy_can_recover_without_a_session(case):
    job, _ = stage3.prepare_job('sol', case.gid, 'run', session_policy='fresh', **case.options)
    job.rounds = [{'round': 1, 'ended_at': None}]
    job.status = 'failed'
    job.save()
    agent = Agent()
    result = stage3.run_job(job, agent, {}, resume_failed=True)
    assert result.status == 'done'
    assert len(result.rounds) == 2
    assert agent.calls == [('start', None)]


def test_resume_rejects_changed_tasks_source_and_budget(case):
    job, _ = stage3.prepare_job('sol', case.gid, 'run', **case.options)
    with pytest.raises(ValueError, match='configuration changed'):
        stage3.prepare_job('sol', case.gid, 'run', max_rounds=3, **case.options)
    (case.source / 'main.tscn').write_text('changed')
    with pytest.raises(RuntimeError, match='original project changed'):
        stage3.verify_job(job)


def test_frozen_task_tampering_blocks_generation(case):
    job, _ = stage3.prepare_job('sol', case.gid, 'run', **case.options)
    write_json(job.root / 'refine_tasks.json', {'task_ids': []})
    agent = Agent()
    with pytest.raises(ValueError, match='Frozen refinement tasks'):
        stage3.run_job(job, agent, {})
    assert not agent.calls


def test_stale_or_malformed_status_cannot_stop_a_new_round(case):
    job, _ = stage3.prepare_job('sol', case.gid, 'run', **case.options)
    write_json(job.root / 'repair_status.json', {'round': 1,
               'completed_task_ids': ['mechanic.1', 'import.1'], 'remaining_tasks': []})
    assert not stage3.finished(job.root, job.notes['task_ids'], round_number=2)
    write_json(job.root / 'repair_status.json', {'completed_task_ids': ['mechanic.1'],
               'remaining_tasks': [{'task_id': 'import.1'}]})
    assert not stage3.finished(job.root, job.notes['task_ids'])


def manifest(case):
    path = case.root / 'queue.json'
    write_json(path, {'schema': stage3_queue.SCHEMA, 'models': ['sol'], 'run_id': 'batch',
                     'inputs_root': 'inputs', 'output_root': 'batch_out',
                     'games': [{'game_id': case.gid, 'project': 'source', 'engine': 'godot', 'entry': 'project.godot'}]})
    return path


def test_list_is_read_only_and_dry_run_needs_no_provider(case):
    path = manifest(case)
    with patch.object(generate.agents, 'for_model', side_effect=AssertionError('model call forbidden')):
        assert generate.main(['--stage', '3', '--manifest', str(path), '--list']) == 0
        assert not (case.root / 'batch_out').exists()
        assert generate.main(['--stage', '3', '--manifest', str(path), '--dry-run']) == 0
    job = Job.load(case.root / 'batch_out/gpt_sol6p1' / case.gid / 'batch')
    assert job.status == 'prepared' and job.rounds == []
    assert not (job.root / 'delivery.json').exists()


def test_manifest_freezes_identity_before_dispatch(case):
    path = manifest(case)
    assert generate.main(['--stage', '3', '--manifest', str(path), '--dry-run']) == 0
    data = read_json(path)
    data['max_rounds'] = 2
    write_json(path, data)
    with pytest.raises(ValueError, match='Queue configuration changed'):
        generate.main(['--stage', '3', '--manifest', str(path), '--dry-run'])


def test_generation_entry_and_recovery_command(case):
    assert generate.main(['--stage', '3', '--manifest', str(manifest(case)), '--dry-run']) == 0
    run = case.root / 'batch_out/gpt_sol6p1' / case.gid / 'batch'
    assert stage3_recovery.main(['--run-dir', str(run), '--apply']) == 0
    assert (run / '.generation/recovery.json').is_file()


def test_delivery_write_failure_recovers_without_another_model_call(case):
    job, _ = stage3.prepare_job('sol', case.gid, 'run', **case.options)
    agent = Agent()
    with patch.object(stage3, 'write_delivery', side_effect=OSError('disk temporarily unavailable')):
        with pytest.raises(OSError):
            stage3.run_job(job, agent, {})
    assert Job.load(job.root).status == 'failed'
    assert stage3_recovery.inspect(job.root)['can_finalize_without_agent']
    result = stage3.run_job(job, agent, {}, resume_failed=True)
    assert result.status == 'done'
    assert len(agent.calls) == 1
    assert read_json(job.root / 'delivery.json')['rounds_used'] == 1


def test_changed_provider_and_session_policy_rejected_before_call(case):
    job, _ = stage3.prepare_job('sol', case.gid, 'run', **case.options)
    with pytest.raises(ValueError, match='configuration changed'):
        stage3.prepare_job('sol', case.gid, 'run', session_policy='fresh', **case.options)
    with patch.object(stage3, 'models', return_value={'sol': {'cli': 'codex', 'model': 'different-model'}}):
        with pytest.raises(ValueError, match='provider configuration changed'):
            stage3.verify_job(job)


def test_batch_stops_model_lane_after_failure(case):
    path = manifest(case)
    data = read_json(path)
    data['games'].append({'game_id': 'G002_fixture'})
    write_json(path, data)
    with patch.object(generate, 'run_one', return_value='FAILED sol G001_fixture: provider unavailable') as invoke:
        assert generate.main(['--stage', '3', '--manifest', str(path)]) == 1
    assert invoke.call_count == 1


def test_fresh_sessions_continue_from_workspace_without_resuming_old_session(case):
    job, _ = stage3.prepare_job('sol', case.gid, 'run', session_policy='fresh', **case.options)

    class TwoRounds(Agent):
        def call(self, kind, session, **kwargs):
            result = super().call(kind, session, **kwargs)
            if len(self.calls) == 1:
                write_json(kwargs['cwd'] / 'repair_status.json', {'game_id': case.gid, 'round': 1,
                    'completed_task_ids': ['mechanic.1'], 'remaining_tasks': [
                        {'task_id': 'import.1', 'actionable': True, 'reason': 'finish import'}]})
            return result

    agent = TwoRounds()
    stage3.run_job(job, agent, {})
    assert agent.calls == [('start', None), ('start', None)]
    assert job.session_id == 'session-2'


def test_interrupted_preparation_can_resume_its_owned_partial_copy(case):
    def interrupted(source, destination, **kwargs):
        destination.mkdir(parents=True)
        (destination / 'partial.txt').write_text('partial')
        raise OSError('interrupted copy')

    with patch.object(stage3.shutil, 'copytree', side_effect=interrupted):
        with pytest.raises(OSError):
            stage3.prepare_job('sol', case.gid, 'run', **case.options)
    job, _ = stage3.prepare_job('sol', case.gid, 'run', **case.options)
    assert not (job.root / 'project/partial.txt').exists()
    assert (job.root / 'project/project.godot').is_file()
    assert job.rounds == []


def test_shared_runner_still_supports_one_round_stage1_job(case):
    from scripts.eval.gen import runner
    job = Job('stage1', 'sol', case.gid, 'initial', str(case.root / 'stage1'), 1)
    job.save()
    agent = Agent()
    result = runner.run(job, agent, first_prompt=lambda: 'generate', next_prompt=lambda n: '',
                        finished=lambda n: True, cwd=job.root, env={}, round_timeout=30)
    assert result.status == 'done'
    assert len(result.rounds) == 1
    assert agent.calls == [('start', None)]
