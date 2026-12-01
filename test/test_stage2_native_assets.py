"""Offline contract checks for explicit stage2 native-asset evaluation."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline.eval.assets.stage2 import judge_facts, run_manifest, validate_judgment


class NativeAssetTests(unittest.TestCase):
    def test_requirement_source_resolves_and_rejects_changed_or_external_file(self):
        from pipeline.eval.assets.judges.task_rubric import resolve_requirement_source
        from pipeline.eval.assets.support.common import sha
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / 'general_requirement.txt'
            path.write_text('Original requirement\n')
            rubric = {'source': {'general_requirement': path.name,
                                 'general_requirement_sha256': sha(path)}}
            resolved = resolve_requirement_source(rubric, root)
            self.assertEqual(resolved['source']['general_requirement'], path.read_text())
            self.assertEqual(rubric['source']['general_requirement'], path.name)
            path.write_text('Changed requirement')
            with self.assertRaisesRegex(ValueError, 'hash mismatch'):
                resolve_requirement_source(rubric, root)
            rubric['source']['general_requirement'] = '../outside.txt'
            with self.assertRaisesRegex(ValueError, 'inside repository'):
                resolve_requirement_source(rubric, root)

    def test_style_context_reads_only_existing_frozen_rubric(self):
        from pipeline.eval.assets.obj.inventory import style_context
        with patch.object(Path, 'read_text', autospec=True, wraps=Path.read_text) as reader:
            # The source requirement is deliberately unavailable at this locator.
            # Only the game ID selects the existing frozen standard.
            reader.side_effect = lambda path, *a, **kw: Path.open(path).read()
            context = style_context(Path('/missing/G001_port_guard_arena'))
        self.assertTrue(context['rubric_sha256'])
        self.assertTrue(all(str(call.args[0]).endswith('asset/rubric.json')
                            for call in reader.call_args_list))
        self.assertIn('audio', context['criteria'])
        with self.assertRaises(FileNotFoundError):
            style_context(Path('/missing/G999_missing'))

    def test_cg_reference_scores_are_independent_and_require_full_coverage(self):
        from pipeline.eval.assets.stage2 import cg_reference_consistency
        style = {'score': 100, 'game_references': [{'id': 'a'}, {'id': 'b'}],
                 'reply': {'reference_comparisons': [
                     {'reference_id': 'a', 'visible': True, 'rating': 3, 'reason': 'match'},
                     {'reference_id': 'b', 'visible': True, 'rating': 2, 'reason': 'drift'}]}}
        result = cg_reference_consistency(style)
        self.assertEqual(result['score'], 62.5)
        style['reply']['reference_comparisons'][1]['visible'] = False
        result = cg_reference_consistency(style)
        self.assertIsNone(result['score'])
        self.assertEqual(result['coverage'], 50)

    def test_object_reference_is_discovered_from_original_task(self):
        from pipeline.eval.assets.support.discovery import references
        rows = references(Path('test_data/eval_data/init_game/G001_port_guard_arena'))
        ref = next(r for r in rows if r['id'] == 'G001_obj_001')
        self.assertEqual(ref['role'], 'object')
        self.assertTrue(Path(ref['path']).is_file())

    def test_nested_metric_failures_are_reported_but_unknowns_are_not(self):
        from pipeline.eval.assets.stage2 import metric_errors
        results = [{'asset_id': 'a', 'failures': [], 'metrics': {
            'reference': {'status': 'UNVERIFIED', 'comparisons': [
                {'status': 'ERROR', 'error_type': 'RuntimeError'}]},
            'spatial_samples': [{'metric_errors': {'niqe': 'missing weights'}}],
            'task': {'status': 'UNVERIFIED', 'score': None},
            'speech': {'status': 'N/A'}}}]
        errors = metric_errors(results)
        self.assertEqual(len(errors), 2)
        self.assertIn('comparisons[0]', errors[0]['metric'])
        self.assertIn('metric_errors', errors[1]['metric'])

    def test_local_entry_returns_failure_for_evidence_errors(self):
        from pipeline.eval.assets.stage2 import run_complete_manifest
        from types import SimpleNamespace
        manifest = {'case_dir': 'G001_port_guard_arena', 'assets': [
            {'asset_id': 'a', 'sha256': 'digest', 'kind': 'audio'}]}
        with tempfile.TemporaryDirectory() as directory:
            with patch('pipeline.eval.assets.stage2.read', side_effect=[manifest, {
                'results': [{'asset_id': 'a', 'artifact_sha256': 'digest', 'metrics': {},
                             'failures': [{'phase': 'evidence'}]}]}]), \
                 patch('pipeline.eval.assets.stage2.validate_out', return_value=Path(directory)), \
                 patch('subprocess.run', return_value=SimpleNamespace(returncode=0)), \
                 patch('pipeline.eval.assets.judges.task_rubric.load_task_rubric'):
                self.assertEqual(run_complete_manifest('manifest.json', local_only=True), 1)

    def test_local_entry_rejects_missing_extra_and_wrong_asset_results(self):
        from pipeline.eval.assets.stage2 import run_complete_manifest
        from types import SimpleNamespace
        manifest = {'case_dir': 'G001_port_guard_arena', 'assets': [
            {'asset_id': 'a', 'sha256': 'digest', 'kind': 'audio'}]}
        correct = {'asset_id': 'a', 'artifact_sha256': 'digest', 'metrics': {}}
        for results in ([], [correct, correct], [dict(correct, asset_id='other')],
                        [dict(correct, artifact_sha256='changed')]):
            with self.subTest(results=results), tempfile.TemporaryDirectory() as directory:
                with patch('pipeline.eval.assets.stage2.read', side_effect=[manifest, {'results': results}]), \
                     patch('pipeline.eval.assets.stage2.validate_out', return_value=Path(directory)), \
                     patch('subprocess.run', return_value=SimpleNamespace(returncode=0)), \
                     patch('pipeline.eval.assets.judges.task_rubric.load_task_rubric'):
                    with self.assertRaisesRegex(ValueError, 'local measurement .* mismatch'):
                        run_complete_manifest('manifest.json', local_only=True)

    def test_missing_or_empty_existing_rubric_is_an_error(self):
        from pipeline.eval.assets.judges.task_rubric import load_task_rubric
        row = {'kind': 'audio', 'asset_id': 'missing', 'task': {'task_id': 'missing'}}
        with patch('pipeline.eval.assets.judges.task_rubric.json.loads', return_value={'audio': {}}):
            with self.assertRaisesRegex(ValueError, 'Missing existing rubric'):
                load_task_rubric('G001_port_guard_arena', row)
        with patch('pipeline.eval.assets.judges.task_rubric.json.loads', return_value={'audio': {'missing': {'checks': []}}}):
            with self.assertRaisesRegex(ValueError, 'Empty existing rubric'):
                load_task_rubric('G001_port_guard_arena', row)

    def test_directory_dispatch_uses_unified_runner(self):
        import runpy
        import sys
        with patch.object(sys, "path", [str(Path("scripts/eval").resolve())] + sys.path):
            main = runpy.run_path("scripts/eval/evaluate.py")["main"]
        with patch('pipeline.eval.assets.support.discovery.run_discovered', return_value=0) as run:
            self.assertEqual(main(['--stage', '2', '--scope', 'audio', '--games', 'G001', '--list']), 0)
            self.assertEqual(run.call_args.kwargs['scope'], 'audio')
            self.assertTrue(run.call_args.kwargs['list_only'])

    def test_directory_discovery_binds_original_task_and_artifact_hash(self):
        from pipeline.eval.assets.support.discovery import discover
        from pipeline.eval.assets.support.common import sha
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            case = root / 'cases/G001_demo'
            taskfile = case / 'audio/audio_tasks.jsonl'
            taskfile.parent.mkdir(parents=True)
            taskfile.write_text('{"task_id":"G001_sfx_001","prompt":"whoosh"}\n')
            artifact = root / 'assets/G001_demo/assets/audio/G001_sfx_001/audio.wav'
            artifact.parent.mkdir(parents=True)
            artifact.write_bytes(b'RIFF-fixture')
            rows, missing = discover(case, 'audio', root / 'assets')
            self.assertEqual(len(rows), 1)
            self.assertEqual(missing, [])
            self.assertEqual(rows[0]['task']['task_id'], 'G001_sfx_001')
            self.assertEqual(rows[0]['sha256'], sha(artifact))

    def test_type_specific_rubric_is_loaded_even_when_assets_assertions_are_empty(self):
        from pipeline.eval.assets.judges.task_rubric import load_task_rubric
        row = {'asset_id': 'G001_obj_005', 'kind': '3d_object',
               'task': {'task_id': 'G001_port_guard_arena_obj_005'}}
        bound = load_task_rubric('test_data/eval_data/init_game/G001_port_guard_arena', row)
        self.assertEqual(bound['branch'], '3d')
        self.assertEqual(len(bound['checks']), 10)

    def test_task_rubric_unknowns_reduce_coverage_without_becoming_failures(self):
        from pipeline.eval.assets.judges.task_rubric import validate_task_reply
        bound = {'checks': [{'id': 'a'}, {'id': 'b'}]}
        result = validate_task_reply({'checks': [
            {'id': 'a', 'status': 'PASS', 'reason': 'visible'},
            {'id': 'b', 'status': 'UNVERIFIED', 'reason': 'requires runtime'}]}, bound)
        self.assertEqual(result['score'], 100)
        self.assertEqual(result['coverage'], 50)
        self.assertEqual(result['lower_bound'], 50)
        with self.assertRaises(ValueError):
            validate_task_reply({'checks': [{'id': 'a', 'status': 'PASS', 'reason': 'x'}]}, bound)

    def test_evaluation_reference_does_not_prove_generation_conditioning(self):
        from pipeline.eval.assets.stage2 import clarify_reference_scope
        record = {'metrics': {'input_reference_consistency': {
            'status': 'OK', 'score': 50, 'comparisons': [{'score': 50}]}}}
        clarify_reference_scope(record)
        self.assertEqual(record['metrics']['task_reference_comparison']['score'], 50)
        self.assertIsNone(record['metrics']['input_reference_consistency']['score'])

    def test_whole_scene_bounds_are_archived_but_not_sent_as_arena_dimensions(self):
        original = {'native_bbox': {'size': [440, 20, 297]}, 'triangles': 1000,
                    'scale_calibrated': False}
        packet = judge_facts('3d_scene', original)
        self.assertNotIn('native_bbox', packet)
        self.assertIn('native_bbox', original)
        self.assertEqual(packet['triangles'], 1000)

    def test_dashscope_protocol_path_preserves_workspace_host(self):
        from pipeline.eval.assets.judges.qwen import compatible_base_url
        self.assertEqual(compatible_base_url('https://ws-test.cn-beijing.maas.aliyuncs.com/api/v1/'),
                         'https://ws-test.cn-beijing.maas.aliyuncs.com/compatible-mode/v1')
        self.assertEqual(compatible_base_url('https://example.org/api/v1'),
                         'https://example.org/api/v1')

    def test_unknown_rating_does_not_become_zero(self):
        result = validate_judgment({
            'prompt_adherence': {'rating': None, 'reason': 'not observable'},
            'perceptual_quality': {'rating': 4, 'reason': 'minor artifacts'}})
        self.assertIsNone(result['prompt_adherence']['score'])
        self.assertEqual(result['perceptual_quality']['score'], 75)

    def test_invalid_rating_is_rejected(self):
        for rating in [True, 0, 6, 3.5, '4']:
            with self.subTest(rating=rating), self.assertRaises(ValueError):
                validate_judgment({'prompt_adherence': {'rating': rating, 'reason': 'x'}})

    def test_missing_rating_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'missing prompt_adherence rating'):
            validate_judgment({'prompt_adherence': {'reason': 'x'}})

    def test_modified_artifact_rejected_before_judge_call(self):
        with tempfile.TemporaryDirectory() as folder:
            artifact = Path(folder) / 'audio.wav'
            artifact.write_bytes(b'changed')
            manifest = {'assets': [{'asset_id': 'a', 'kind': 'audio',
                         'path': str(artifact), 'sha256': '0' * 64, 'task': {'prompt': 'sound'}}]}
            with patch('pipeline.eval.assets.stage2.read', return_value=manifest), \
                 patch('pipeline.eval.assets.judges.qwen._call_json') as judge:
                with self.assertRaisesRegex(ValueError, 'SHA256 mismatch'):
                    run_manifest(Path(folder) / 'manifest.json')
                judge.assert_not_called()

    def test_audio_prompt_and_waveform_share_the_user_message(self):
        from pipeline.eval.assets.judges import qwen
        with tempfile.TemporaryDirectory() as folder:
            audio = Path(folder) / 'clip.wav'
            audio.write_bytes(b'RIFF-audio-fixture')
            with patch.object(qwen, '_api_key', return_value='test-key'), \
                 patch.object(qwen.requests, 'post') as post:
                post.return_value.json.return_value = {
                    'choices': [{'message': {'content': '{"observation":"whoosh"}'}}]}
                result = qwen._call_json('test-omni', 'Listen to this clip',
                                        audio_wav=audio, audio_json=True, retries=1)
                message = post.call_args.kwargs['json']['messages'][0]
                self.assertEqual(message['role'], 'user')
                self.assertEqual(message['content'][0]['text'], 'Listen to this clip')
                self.assertEqual(message['content'][1]['type'], 'input_audio')
                self.assertTrue(message['content'][1]['input_audio']['data'].startswith('data:audio/wav;base64,'))
                self.assertEqual(result['observation'], 'whoosh')


if __name__ == '__main__':
    unittest.main()


def test_canonical_object_id_loads_frozen_full_game_alias_without_changing_task():
    from pipeline.eval.assets.judges.task_rubric import load_task_rubric
    row = {"kind": "3d_object", "asset_id": "G001_obj_005",
           "task": {"task_id": "G001_obj_005"}}
    bound = load_task_rubric("G001_port_guard_arena", row)
    assert bound["checks"]
    assert bound["task_id"] == "G001_obj_005"
    assert bound["rubric_task_id"] == "G001_port_guard_arena_obj_005"
    assert row["task"]["task_id"] == "G001_obj_005"
