"""Reporting reads all stages without invoking evaluation or changing source results."""
import json
import pytest
from types import SimpleNamespace
from pathlib import Path
from scripts.eval.reports.common import collect, markdown
from scripts.eval.reports import scores, run_status


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def test_three_stage_results_preserve_null_and_scales(tmp_path):
    for stage, suite in [('1', 'whitebox'), ('3', 'refinement')]:
        run = tmp_path / stage / 'gpt_sol6p1/G001_example/run'
        write(run / 'manifest.json', {'suite': suite, 'game_id': 'G001_example'})
        write(run / 'status.json', {'step': 'score', 'state': 'done'})
        write(run / 'score.json', {'dimensions': {'mechanic': {'S': 50, 'Cov': .5}}})
    asset = tmp_path / 'assets'
    row = {'asset_id': 'G001_obj_001', 'metrics': {'basic_quality': {'score': None, 'status': 'ERROR'},
                                                 'game_consistency': {'score': 75, 'status': 'OK'}}}
    write(asset / 'summary.json', {'official_scores': False, 'results': [row]})
    write(asset / 'local_summary.json', {'results': [row]})
    write(asset / 'G001_obj_001/complete.json', row)
    write(asset / 'G001_obj_001/score.json', row)
    # Archived outputs must not duplicate current runs.
    write(asset / 'history/old/score.json', {'dimensions': {'mechanic': {'S': 100}}})
    args = SimpleNamespace(root=tmp_path, stage='all', model=None, run_suffix='')
    before = {p: p.read_bytes() for p in tmp_path.rglob('*.json')}
    rows = collect(args)
    assert len(rows) == 3
    assert {r['stage'] for r in rows} == {'1', '2', '3'}
    asset_row = next(r for r in rows if r['stage'] == '2')
    assert asset_row['official'] is False
    assert asset_row['metrics']['basic_quality']['score'] is None
    assert '50 (coverage 50%)' in markdown(rows)
    assert 'null [ERROR]' in markdown(rows)
    assert before == {p: p.read_bytes() for p in tmp_path.rglob('*.json')}
    args.stage = '3'
    args.model = 'sol'
    assert len(collect(args)) == 1
    assert run_status.main(['--root', str(tmp_path), '--stage', '2']) == 0
    output = tmp_path / 'report.json'
    assert scores.main(['--root', str(tmp_path), '--format', 'json', '--output', str(output)]) == 0
    assert len(json.loads(output.read_text())) == 3


def test_motion_axes_and_corrupt_status_are_visible(tmp_path):
    write(tmp_path / 'motion/eval/metrics.json', {'schema_version': 'motion_evaluation_v1',
          'task_id': 'G001_mot_001', 'status': 'SCORED', 'axes': {'alignment': {'score': 4, 'status': 'SCORED'}}})
    run = tmp_path / 'whitebox/run'
    write(run / 'manifest.json', {'suite': 'whitebox'})
    (run / 'status.json').write_text('{')
    rows = collect(SimpleNamespace(root=tmp_path, stage='all', model=None, run_suffix=''))
    assert len(rows) == 2
    assert any(r['state'] == 'REPORT_ERROR' for r in rows)
    assert any('motion.alignment (1–5)' in r['metrics'] for r in rows)


def test_report_update_refreshes_all_stages_without_changing_json(tmp_path):
    from pathlib import Path
    run1 = tmp_path / 'whitebox/gpt_sol6p1/G001_example/run'
    run3 = tmp_path / 'refine/gpt_sol6p1/G001_example/run'
    batch = tmp_path / 'asset_eval/batch'
    write(run1 / 'manifest.json', {'suite': 'whitebox', 'game_id': 'G001_example'})
    write(run1 / 'score.json', {'complete': True, 'total': 65.92,
                              'columns': {'story': {'score': 100}, 'mechanic': {'score': 38}}})
    write(run3 / 'manifest.json', {'suite': 'refinement', 'game_id': 'G001_example'})
    write(run3 / 'score.json', {'complete': True, 'total': None,
                              'dimensions': {'mechanic': {'S': 91.67, 'Cov': 1.0}}})
    write(batch / 'summary.json', {'official_scores': False, 'results': [
        {'asset_id': 'G001_obj_001', 'metrics': {
            'task_compliance': {'score': 100, 'coverage': 90, 'lower_bound': 90, 'status': 'UNVERIFIED'},
            'input_reference_consistency': {'score': None, 'status': 'N/A'},
            'spatial': {'score': 50, 'metrics': {'musiq': {'mean': 74.5987}}}}}]})
    before = {p: p.read_bytes() for p in tmp_path.rglob('*.json')}
    assert scores.update(tmp_path) == 3
    for folder in [tmp_path, tmp_path/'whitebox', tmp_path/'refine', tmp_path/'asset_eval',
                   run1, run3, batch, batch/'G001_obj_001']:
        assert (folder/'scores.md').is_file()
    text = (tmp_path/'scores.md').read_text()
    assert text.count('## Stage ') == 3
    assert '65.92' in text and 'Story Completeness' in text
    assert 'coverage 90.00%' in text and 'lower bound 90' in text
    assert 'Input Reference Consistency' not in text and 'MUSIQ (raw)' in text
    assert collect(SimpleNamespace(root=tmp_path, stage='2', model=None, run_suffix=''))[0]['metrics']['MUSIQ (raw)']['score'] == 74.5987
    assert str(tmp_path) not in text
    assert before == {p: p.read_bytes() for p in tmp_path.rglob('*.json')}
    original_mtime = (run1/'scores.md').stat().st_mtime_ns
    assert scores.update(tmp_path) == 3
    assert (run1/'scores.md').stat().st_mtime_ns == original_mtime
    revised = json.loads((run1/'score.json').read_text())
    revised['total'] = 70.25
    write(run1/'score.json', revised)
    assert scores.main(['--root', str(tmp_path), '--update']) == 0
    assert '70.25' in (run1/'scores.md').read_text()
    assert '65.92' not in (run1/'scores.md').read_text()


def test_evaluate_automatically_reports_assets_and_skips_readonly_preflight(tmp_path, monkeypatch):
    import runpy
    from pathlib import Path
    from pipeline.eval.assets.support import common as asset_common
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/'scripts/eval'))
    main = runpy.run_path(str(Path(__file__).resolve().parents[1]/'scripts/eval/evaluate.py'))['_main']
    reports = []
    monkeypatch.setitem(main.__globals__, '_run_stage2', lambda args, parser: 0)
    monkeypatch.setitem(main.__globals__, '_update_score_reports',
                        lambda root, stage: reports.append((root, stage)) or True)
    monkeypatch.setattr(asset_common, 'OUTPUTS', tmp_path)
    assert main(['--stage', '2', '--scope', 'obj']) == 0
    assert reports == [(tmp_path, '2')]
    assert main(['--stage', '2', '--scope', 'obj', '--list']) == 0
    assert main(['--stage', '2', '--scope', 'motion', '--no-sol']) == 0
    assert len(reports) == 1
    monkeypatch.setitem(main.__globals__, '_update_score_reports', lambda root, stage: False)
    assert main(['--stage', '2', '--scope', 'obj']) == 1


@pytest.mark.parametrize('stage,suite', [('1', 'whitebox'), ('3', 'refinement')])
def test_whitebox_and_refinement_save_markdown_after_evaluation(tmp_path, monkeypatch, stage, suite):
    import importlib.util
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(root/'scripts/eval'))
    spec = importlib.util.spec_from_file_location('eval_reporting_fixture', root/'scripts/eval/evaluate.py')
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    run = tmp_path/'sol/G001_fixture/run'
    write(run/'delivery.json', {'game_id': 'G001_fixture', 'engine': 'godot'})
    roots = {'whitebox': tmp_path/'eval_result/whitebox', 'refinement': tmp_path/'eval_result/refine'}
    monkeypatch.setattr(entry.common, 'EVAL_ROOTS', roots)
    monkeypatch.setattr(entry, 'validate', lambda run: [])
    monkeypatch.setattr(entry, 'repair_step', lambda out, context, name, invoke: invoke())
    monkeypatch.setattr(entry.prepare, 'prepare', lambda *a, **k: {})
    outputs = []
    def evaluate_fixture(source, out, **kwargs):
        outputs.append(out)
        write(out/'manifest.json', {'suite': suite, 'game_id': 'G001_fixture'})
        if stage == '1':
            data = {'complete': True, 'total': 65.92, 'columns': {'story': {'score': 100}}}
        else:
            data = {'complete': True, 'dimensions': {'mechanic': {'S': 91.67, 'Cov': 1.0}}}
        write(out/'score.json', data)
        return data
    monkeypatch.setattr(entry.pipeline, 'run', evaluate_fixture)
    assert entry._main(['--stage', stage, '--run-dir', str(run), '--static-only']) == 0
    assert (outputs[0]/'scores.md').is_file()
    assert (roots[suite]/'scores.md').is_file()
    assert ('65.92' if stage == '1' else '91.67') in (roots[suite]/'scores.md').read_text()


def test_score_tables_only_show_dimensions_for_the_asset_modality(tmp_path):
    write(tmp_path / 'summary.json', {'results': [
        {'asset_id': 'G001_obj_001', 'kind': '3d_object', 'metrics': {
            'basic_quality': {'score': 75}, 'existing_quality_index': {'score': 20}}},
        {'asset_id': 'G001_sfx_001', 'kind': 'audio', 'metrics': {
            'basic_quality': {'score': 80}, 'audio_listening_quality': {'score': 90}}}]})
    scores.update(tmp_path)
    text = (tmp_path/'scores.md').read_text()
    obj = text.split('### 3D Object')[1].split('### Audio')[0]
    audio = text.split('### Audio')[1]
    assert 'Basic Quality' in obj and 'Audio Listening Quality' not in obj
    assert 'MUSIQ + Geometry Index' in obj and 'Attempt coverage' not in obj
    assert 'Audio Listening Quality' in audio
    single = (tmp_path/'G001_obj_001/scores.md').read_text()
    assert '### Audio' not in single and 'Audio Listening Quality' not in single


def test_modality_quality_components_keep_native_scores_and_failures(tmp_path):
    assets = [
        {'asset_id': 'G001_obj_001', 'kind': '3d_object', 'metrics': {
            'geometry': {'geometry_subscore': 78.7},
            'spatial': {'metrics': {'musiq': {'score': 74.6, 'status': 'OK'},
                                     'brisque': {'score': 92.3, 'status': 'OK'},
                                     'niqe': {'score': None, 'status': 'ERROR'}}},
            'spatial_quality_index': {'score': None, 'components': {'brisque': 35.1, 'niqe': None}},
            'basic_quality': {'score': None, 'status': 'ERROR'}}},
        {'asset_id': 'G001_sfx_001', 'kind': 'audio', 'metrics': {
            'audio': {'signal_quality': {'score': 75.5, 'components': {'clipping': 100, 'dc': 51}},
                      'raw_signal': {'integrated_lufs': -15.1}},
            'audiobox': {'score': 70.5, 'raw_axes': {'PQ': 7.3}},
            'audio_listening_quality': {'score': 100, 'response': {'criteria': [
                {'id': 'artifact_freedom', 'rating': 5, 'status': 'RATED'},
                {'id': 'voice_naturalness', 'rating': None, 'status': 'N_A'}]}}}},
        {'asset_id': 'G001_cg_001', 'kind': 'cg_video', 'metrics': {
            'temporal': {'quality': {'score': 89, 'components': {'warp': 86.7, 'flicker': 91.3}},
                         'warp_error': .0076, 'flicker': .0019},
            'specification': {'score': 1, 'fps_score': 1}}}]
    write(tmp_path/'summary.json', {'results': assets})
    original = (tmp_path/'summary.json').read_bytes()
    scores.update(tmp_path)
    obj = (tmp_path/'G001_obj_001/scores.md').read_text()
    audio = (tmp_path/'G001_sfx_001/scores.md').read_text()
    cg = (tmp_path/'G001_cg_001/scores.md').read_text()
    assert 'MUSIQ (raw) ↑' in obj and 'BRISQUE (raw) ↓' in obj and 'null [ERROR]' in obj
    assert '78.7' in obj and '35.1' in obj and 'Audio quality index' not in obj
    assert 'Audio.clipping (0–100)' in audio and 'Audiobox.PQ (raw)' in audio
    assert 'Listening.artifact_freedom (1–5)' in audio and 'voice_naturalness' not in audio
    assert 'Temporal.warp (0–100)' in cg and 'Warp error (raw) ↓' in cg
    assert 'Video.fps_score (0–1)' in cg
    assert (tmp_path/'summary.json').read_bytes() == original


def test_audio_report_omits_game_style_without_changing_recorded_scores(tmp_path):
    write(tmp_path/'summary.json', {'results': [
        {'asset_id': 'G001_sfx_001', 'kind': 'audio', 'metrics': {
            'task_compliance': {'score': 100}, 'game_consistency': {'score': 0},
            'audiobox': {'score': 70.5}}},
        {'asset_id': 'G001_obj_001', 'kind': '3d_object', 'metrics': {
            'game_consistency': {'score': 50}}}]})
    before = (tmp_path/'summary.json').read_bytes()
    scores.update(tmp_path)
    audio = (tmp_path/'G001_sfx_001/scores.md').read_text()
    obj = (tmp_path/'G001_obj_001/scores.md').read_text()
    assert 'Game Style Consistency' not in audio
    assert 'Requirement Compliance' in audio and 'Audiobox Quality' in audio
    assert 'Game Style Consistency' in obj
    assert before == (tmp_path/'summary.json').read_bytes()


def test_main_columns_and_stage3_six_scores_only(tmp_path):
    row = {'metrics': {'task_compliance': {'score': 90},
                       'input_reference_consistency': {'score': None, 'status': 'N/A'},
                       'game_consistency': {'score': 50},
                       'MUSIQ (raw)': {'score': 74.6}, 'Geometry quality': 78.7,
                       'existing_quality_index': {'score': 76.65},
                       'audiobox': {'score': 70.5}}}
    obj = scores.paper_metrics(row, '3D Object')
    assert list(obj) == ['Req.', 'Style Consistency', 'Quality']
    assert obj['Quality']['score'] == 74.6
    assert list(scores.paper_metrics(row, 'Audio')) == ['Req.', 'Quality']
    row['metrics']['task_reference_comparison'] = {'score': 31.25}
    assert scores.paper_metrics(row, '3D Scene')['Image Consistency']['score'] == 31.25
    run = tmp_path/'refine/run'
    write(run/'manifest.json', {'suite': 'refinement', 'game_id': 'G015'})
    write(run/'score.json', {'dimensions': {
        'mechanic': {'S': 91.67}, 'gamefeel': {'S': 100}, 'vfx': {'S': 100},
        'judged_import': {'S': 80.56}, 'import': {'S': 100},
        'judged_texture': {'S': 62.5}, 'texture': {'S': None, 'Cov': 0},
    }, 'playable': {'score': 66.67}})
    scores.update(tmp_path)
    text = (run/'scores.md').read_text()
    assert '| Gamefeel | Mechanic | VFX | Texture | Import | Playability |' in text
    assert '80.56' in text and '62.5' in text and '66.67' in text
    assert 'Import Presence' not in text and 'In-game Texture Comparison' not in text
    assert '<details>' not in text and 'Diagnostics' not in text


def test_each_asset_has_one_small_main_table_and_quality_diagnostics(tmp_path):
    write(tmp_path/'summary.json', {'results': [
        {'asset_id': 'G001_obj_001', 'kind': '3d_object', 'metrics': {
            'task_compliance': {'score': 100}, 'game_consistency': {'score': 50},
            'input_reference_consistency': {'score': None, 'status': 'N/A'},
            'spatial': {'metrics': {'musiq': {'score': 74.6}}},
            'geometry': {'geometry_subscore': 78.7}, 'basic_quality': {'score': 27.1}}},
        {'asset_id': 'G001_obj_002', 'kind': '3d_object', 'metrics': {
            'task_compliance': {'score': 80}, 'game_consistency': {'score': 75},
            'task_reference_comparison': {'score': 60},
            'spatial': {'metrics': {'musiq': {'score': 65}}}}}]})
    scores.update(tmp_path)
    first = (tmp_path/'G001_obj_001/scores.md').read_text()
    main, diagnostic = first.split('<details>', 1)
    assert '| Req. | Style Consistency | Quality |' in main
    assert 'Image Consistency' not in main and '74.6' in main
    assert 'Geometry' not in main and '27.1' not in main
    assert '78.7' in diagnostic and '27.1' in diagnostic
    second = (tmp_path/'G001_obj_002/scores.md').read_text().split('<details>')[0]
    assert '| Req. | Image Consistency | Style Consistency | Quality |' in second
    batch = (tmp_path/'scores.md').read_text()
    assert batch.count('#### G001_obj_') == 2


def test_input_reference_metric_is_removed_without_fallback(tmp_path):
    write(tmp_path/'summary.json', {'results': [
        {'asset_id': 'G001_obj_001', 'kind': '3d_object', 'metrics': {
            'input_reference_consistency': {'score': 99, 'status': 'OK'},
            'task_compliance': {'score': 80}, 'game_consistency': {'score': 50}}}]})
    rows = collect(SimpleNamespace(root=tmp_path, stage='2', model=None, run_suffix=''))
    assert 'input_reference_consistency' not in rows[0]['metrics']
    assert 'Image Consistency' not in scores.paper_metrics(rows[0], '3D Object')
    scores.update(tmp_path)
    text = (tmp_path/'G001_obj_001/scores.md').read_text()
    assert 'Input Reference Consistency' not in text and '99' not in text


def test_stage3_canonical_judge_dimensions_are_reported_without_presence_override(tmp_path):
    run = tmp_path/'refine/current'
    write(run/'manifest.json', {'suite': 'refinement', 'game_id': 'G015'})
    write(run/'score.json', {
        'integration_scoring_policy': 'judge-only-10-50-100.20261201',
        'dimensions': {'import': {'S': 50}, 'texture': {'S': 10}},
        'integration_diagnostics': {'import_presence': {'data': {'S': 100}}}})
    scores.update(tmp_path)
    text = (run/'scores.md').read_text().split('<details>')[0]
    assert '| Texture | Import | Playability |' in text
    assert '| 10 | 50 | null (coverage 0%) |' in text
    assert '100' not in text
