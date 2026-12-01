"""Offline contracts for anonymous, downloadable Stage 1 examples."""
import json
from unittest.mock import patch

import pytest

from pipeline.eval.whitebox.core import delivery, paths
from scripts.eval.download import download_bench_data as download
from scripts.eval._common import parse_models


def test_anonymous_batch_selection_does_not_change_generation_providers():
    assert parse_models('modelA,modelE', allow_anonymous=True) == ['modelA', 'modelE']
    assert parse_models(None, allow_anonymous=True) == parse_models(None)
    with pytest.raises(SystemExit):
        parse_models('modelA')


@pytest.mark.parametrize('model', ['modelA', 'modelB', 'modelC', 'modelD', 'modelE'])
def test_anonymous_delivery_retains_engine_and_game_checks(tmp_path, monkeypatch, model):
    run = tmp_path / 'G001_example/example_v1'
    (run / 'project').mkdir(parents=True)
    (run / 'project/project.godot').write_text('[application]\n')
    value = dict(schema='bench.delivery.v1', stage='stage1', model=model,
                 game_id='G001_example', run_id=run.name, engine='godot',
                 project_root='project', entry='project.godot', created_at='2026-12-01',
                 generator={'kind': 'external_agent', 'agent': 'anonymous'})
    (run / 'delivery.json').write_text(json.dumps(value))
    monkeypatch.setattr(delivery, 'case_engine', lambda _: 'godot')
    assert delivery.validate(run) == []
    assert paths.model_dir(model) == model
    monkeypatch.setattr(delivery, 'case_engine', lambda _: 'ue5')
    assert any('case requirement' in error for error in delivery.validate(run))


def test_examples_dry_run_is_read_only_and_selects_engine(tmp_path, capsys):
    game = dict(game_id='G001_example', engine='godot', project_root='bundle',
                archive='godot.tar.gz', archive_sha256='0' * 64,
                archive_bytes=10, file_count=1, files={'delivery.json': '0' * 64})
    manifest = dict(schema='bench.stage1-examples.v1', games=[game])
    output = tmp_path / 'examples'
    with patch.object(download, 'remote_manifest', return_value=('pinned', manifest)) as remote, \
            patch.object(download, 'extract_project') as extract:
        assert download.main(['--stage', '1', '--engine', 'godot', '--dry-run',
                              '--output-root', str(output)]) == 0
    remote.assert_called_once_with('YY222/bench', 'main', root='examples/stage1')
    extract.assert_not_called()
    assert not output.exists()
    assert str(output / 'godot/G001_example/example_v1') in capsys.readouterr().out
