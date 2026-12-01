"""Offline checks for frozen project rebasing and metadata-only download plans."""
import hashlib
import io
import json
from pathlib import Path
import tarfile
from unittest.mock import patch

import pytest

from scripts.eval.download import download_bench_data as download


def archive_fixture(tmp_path, *, bad_member=None):
    files = {'project.godot': b'[application]\n', 'launch.sh': b'#!/bin/sh\nexit 0\n'}
    prefix = 'test_data/outputs/initial_game_gen/sol/G001_example/run/project'
    archive = tmp_path / 'G001_example.tar.gz'
    with tarfile.open(archive, 'w:gz') as tar:
        for name, payload in files.items():
            info = tarfile.TarInfo(prefix + '/' + name)
            info.size = len(payload)
            info.mode = 0o755 if name.endswith('.sh') else 0o644
            tar.addfile(info, io.BytesIO(payload))
        if bad_member is not None:
            tar.addfile(bad_member)
    game = dict(game_id='G001_example', engine='godot', project_root=prefix,
                archive=archive.name, archive_bytes=archive.stat().st_size,
                archive_sha256=download.sha256(archive), file_count=len(files),
                unpacked_file_bytes=sum(map(len, files.values())), inventory_digest='frozen',
                files={name: hashlib.sha256(payload).hexdigest() for name, payload in files.items()})
    return archive, game


def test_extract_rebases_checks_hashes_preserves_executable_and_resumes(tmp_path):
    archive, game = archive_fixture(tmp_path)
    output = tmp_path / 'games'
    project = download.extract_project(archive, game, output)
    assert project == output / 'G001_example/project'
    assert (project / 'launch.sh').stat().st_mode & 0o111
    assert not (output / 'test_data').exists()
    assert download.extract_project(archive, game, output) == project
    (project / 'project.godot').write_text('participant edit')
    with pytest.raises(ValueError, match='differs from frozen'):
        download.extract_project(archive, game, output)
    assert (project / 'project.godot').read_text() == 'participant edit'


@pytest.mark.parametrize('kind', ['traversal', 'symlink', 'outside'])
def test_rejects_unsafe_members_and_does_not_publish_partial_projects(tmp_path, kind):
    member = tarfile.TarInfo({'traversal': '../escape', 'symlink':
        'test_data/outputs/initial_game_gen/sol/G001_example/run/project/link',
        'outside': 'outside.txt'}[kind])
    if kind == 'symlink':
        member.type = tarfile.SYMTYPE
        member.linkname = '/tmp/outside'
    archive, game = archive_fixture(tmp_path, bad_member=member)
    with pytest.raises(ValueError):
        download.extract_project(archive, game, tmp_path / 'games')
    assert not (tmp_path / 'games/G001_example/project').exists()
    assert not (tmp_path / 'escape').exists()


def test_corrupt_archive_and_wrong_file_digest_fail(tmp_path):
    archive, game = archive_fixture(tmp_path)
    broken = dict(game, archive_sha256='0' * 64)
    with pytest.raises(ValueError, match='Archive size or SHA256'):
        download.extract_project(archive, broken, tmp_path / 'games')
    broken = dict(game, files=dict(game['files'], **{'launch.sh': '0' * 64}))
    with pytest.raises(ValueError, match='file SHA256'):
        download.extract_project(archive, broken, tmp_path / 'games')
    assert not (tmp_path / 'games/G001_example/project').exists()


def test_dry_run_uses_only_metadata_and_filters_games(tmp_path):
    _, game = archive_fixture(tmp_path)
    manifest = {'schema': 'bench.sol-original13-download.v1', 'games': [game]}
    output = tmp_path / 'unwritten'
    with patch.object(download, 'remote_manifest', return_value=('commit', manifest)), \
         patch.object(download, 'extract_project') as extract:
        assert download.main(['--dry-run', '--games-only', '--games', 'G001', '--output-root', str(output)]) == 0
    extract.assert_not_called()
    assert not output.exists()
    with pytest.raises(ValueError, match='Unknown games'):
        download.select_games(manifest, 'G999')


def test_relocated_inputs_keep_all_games_and_task_inventories():
    from scripts.eval._common import all_cases
    from scripts.eval.gen.paths import requirement_path
    from pipeline.eval.whitebox.core.prepare import case_dir
    from pipeline.eval.refinement import inputs, criteria
    from pipeline.eval.assets.obj.inventory import style_context
    from pipeline.eval.assets.judges.task_rubric import load_task_rubric
    assert len(all_cases()) == 60
    for game in all_cases():
        assert requirement_path(game) == case_dir(game) / 'general_requirement.txt'
        assert '/eval_data/init_game/' in str(requirement_path(game))
        style_context(case_dir(game))
        path = criteria.FIXED_RUBRIC / game / 'asset/rubric.json'
        for ident in json.loads(path.read_text()).get('audio', {}):
            load_task_rubric(case_dir(game), {'kind': 'audio', 'asset_id': ident, 'task': {'task_id': ident}})
    games = list(criteria.INPUTS.glob('G*'))
    assert len(games) == 13
    for folder in games:
        inputs.load_refinement_tasks(folder.name)
        source = json.loads((folder / 'initgame.json').read_text())[0]['selected_project']
        assert source['project_root'] == f'test_data/eval_data/refinement/games/{folder.name}/project'
        assert source['launch_entry'].startswith(source['project_root'] + '/')


def test_asset_download_rebases_payloads_and_respects_custom_root(tmp_path):
    from types import SimpleNamespace
    payload = b'native asset payload'
    source = tmp_path / 'cached.wav'
    source.write_bytes(payload)
    row = dict(path='outputs/G001_example/assets/audio/sfx/audio.wav',
               relative='G001_example/assets/audio/sfx/audio.wav', size=len(payload),
               sha256=hashlib.sha256(payload).hexdigest(), blob_id=None)
    output = tmp_path / 'custom-assets'
    args = SimpleNamespace(repo='fixture', revision='main', asset_prefix='outputs',
                           games='G001', scope='audio', output_root=output,
                           dry_run=True, cache_dir=None)
    with patch.object(download, 'resolve_revision', return_value='commit'), \
         patch.object(download, 'asset_plan', return_value=[row]), \
         patch('huggingface_hub.hf_hub_download', return_value=str(source)) as fetch:
        assert download.download_assets(args) == 0
        assert not output.exists()
        fetch.assert_not_called()
        args.dry_run = False
        assert download.download_assets(args) == 0
        target = output / row['relative']
        assert target.read_bytes() == payload
        assert download.download_assets(args) == 0
        assert fetch.call_count == 1
        target.write_bytes(b'participant changes')
        with pytest.raises(ValueError):
            download.download_assets(args)
        assert target.read_bytes() == b'participant changes'


def test_asset_verification_supports_git_blob_hash_and_default_input_root(tmp_path):
    from pipeline.eval.assets.support.common import ASSETS
    assert ASSETS == download.DEFAULT_ASSETS
    path = tmp_path / 'small.json'
    path.write_bytes(b'{}')
    row = dict(size=2, sha256=None, blob_id=hashlib.sha1(b'blob 2\0{}').hexdigest())
    download.verify_asset(path, row)
    row['blob_id'] = '0' * 40
    with pytest.raises(ValueError, match='hash mismatch'):
        download.verify_asset(path, row)


def companion_fixture(tmp_path):
    archive, game = archive_fixture(tmp_path)
    tasks = tmp_path/'tasks'
    task_dir = tasks/game['game_id']
    task_dir.mkdir(parents=True)
    (task_dir/'import.json').write_text(json.dumps([
        {'asset_kind': 'audio', 'task_id': 'G001_sfx_001'}]))
    payload = tmp_path/'source.wav'
    payload.write_bytes(b'fixture audio')
    relative = game['game_id']+'/assets/audio/G001_sfx_001/provider/sound.wav'
    row = dict(path='outputs/'+relative, relative=relative, size=payload.stat().st_size,
               sha256=download.sha256(payload), blob_id=None)
    return archive, game, tasks, payload, row


def test_refinement_download_bundles_required_assets_and_resumes_both(tmp_path):
    archive, game, tasks, payload, row = companion_fixture(tmp_path)
    manifest = {'schema': 'bench.sol-original13-download.v1', 'games': [game]}
    games_out, assets_out = tmp_path/'games', tmp_path/'assets'
    args = ['--games', 'G001', '--tasks-root', str(tasks),
            '--output-root', str(games_out), '--asset-output-root', str(assets_out)]
    def fetch(**kwargs):
        assert kwargs['revision'] == 'same-commit'
        return str(payload if kwargs['filename'] == row['path'] else archive)
    with patch.object(download, 'remote_manifest', return_value=('same-commit', manifest)), \
         patch.object(download, 'asset_plan', return_value=[row]) as plan, \
         patch('huggingface_hub.hf_hub_download', side_effect=fetch) as downloads:
        assert download.main(args+['--dry-run']) == 0
        assert not games_out.exists() and not assets_out.exists()
        downloads.assert_not_called()
        assert download.main(args) == 0
        assert (assets_out/row['relative']).read_bytes() == payload.read_bytes()
        assert (games_out/game['game_id']/'project/project.godot').is_file()
        assert downloads.call_count == 2
        assert download.main(args) == 0
        assert downloads.call_count == 2
        # Assets must still be fetched if the project was previously downloaded alone.
        (assets_out/row['relative']).unlink()
        assert download.main(args) == 0
        assert downloads.call_count == 3
        assert plan.call_args.args[1] == 'same-commit'


def test_refinement_asset_plan_rejects_missing_payloads_and_ignores_unrequested(tmp_path):
    _, game, tasks, _, row = companion_fixture(tmp_path)
    extra = dict(row, relative=game['game_id']+'/assets/audio/G001_unused/sound.wav')
    with patch.object(download, 'asset_plan', return_value=[row, extra]):
        assert download.refinement_asset_plan('fixture', 'commit', 'outputs', [game], tasks) == [row]
    with patch.object(download, 'asset_plan', return_value=[extra]):
        with pytest.raises(ValueError, match='missing from remote task folders'):
            download.refinement_asset_plan('fixture', 'commit', 'outputs', [game], tasks)
