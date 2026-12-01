"""Behavior checks for Stage 3 functions extracted from the shared runner."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from pipeline.eval.refinement import finalize, media, runtime, scoring
from pipeline.eval.whitebox.core.llm import HarnessError


def put(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


class RefinementMigrationTests(TestCase):
    def test_external_asset_root_binds_model_and_audio_evidence(self):
        from pipeline.eval.whitebox.evidence import asset_views
        with TemporaryDirectory() as directory:
            root = Path(directory)
            assets = root / 'downloaded'
            model = assets / 'G001_game/assets/3d_object/G001_obj_001/provider/model.glb'
            model.parent.mkdir(parents=True)
            model.write_bytes(b'model-content')
            audio = assets / 'G001_game/assets/audio/G001_sfx_001/audio.wav'
            audio.parent.mkdir(parents=True)
            audio.touch()
            out = root / 'custom-results'
            record = out / 'takes/1/record'
            record.mkdir(parents=True)
            (record / 'audio.wav').touch()
            (record / 'audio_events.jsonl').touch()
            rows = [dict(metric='import', asset_kind='audio', asset_id='G001_sfx_001')]
            with patch.dict(os.environ, {'A3GAME_ASSET_INPUT_ROOT': str(assets)}):
                index = asset_views.source_index('G001_game', ['G001_obj_001'])
                media._inject_audio_identity_paths(out, rows)
            self.assertEqual(index[asset_views.sha256(model)], 'G001_obj_001')
            self.assertEqual(rows[0]['audio_ref_wav'], str(audio))
            self.assertEqual(rows[0]['audio_rec_wav'], str(record / 'audio.wav'))

    def test_cg_requires_real_first_and_last_frames(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            self.assertEqual(media.score_cg_take(out)['credit'], .1)
            events = [dict(event='cg_start', t_ms=1000, payload={'id': 'clip'}),
                      dict(event='cg_end', t_ms=6000, payload={'id': 'clip'})]
            (out / 'event_trace.jsonl').write_text('\n'.join(map(json.dumps, events)))
            self.assertEqual(media.score_cg_take(out)['credit'], .5)
            frames = [dict(file='first.png', t_ms=1000), dict(file='last.png', t_ms=6000)]
            (out / 'frame_index.jsonl').write_text('\n'.join(map(json.dumps, frames)))
            (out / 'first.png').touch()
            (out / 'last.png').touch()
            self.assertEqual(media.score_cg_take(out)['credit'], 1)
            (out / 'last.png').unlink()
            self.assertEqual(media.score_cg_take(out)['credit'], .5)

    def test_audio_trigger_alone_does_not_prove_identity(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            self.assertEqual(media.score_audio_take(out, 'sfx', 'hit')['credit'], .1)
            (out / 'audio_events.jsonl').write_text(json.dumps(dict(event='start', clip='hit.wav', t_ms=20)))
            self.assertEqual(media.score_audio_take(out, 'sfx', 'hit')['credit'], .5)

    def test_direct_trigger_only_fills_unknown_normal_results(self):
        metric = SimpleNamespace(FORMAT='tiered', credit=lambda row, verdict: verdict['credit'])
        rows = [dict(id=i, metric='mechanic', mode='runtime') for i in ['failed', 'unknown']]
        normal = {'failed': {'credit': 0}, 'unknown': {'credit': None}}
        with TemporaryDirectory() as directory:
            out = Path(directory)
            put(out / 'direct_trigger.json', {'takes': []})
            direct = {i: (1, {'credit': 1}, 1) for i in normal}
            with patch.object(scoring.suites, 'get', return_value=SimpleNamespace(metrics={'mechanic': metric})), \
                 patch.object(scoring, 'direct_verdicts', return_value=direct):
                verdicts, tracks, _, _ = scoring.prepare_verdicts(out, rows, normal, {'suite': 'stage3'})
            self.assertEqual(verdicts['failed']['credit'], 0)
            self.assertEqual(verdicts['unknown']['credit'], 1)
            self.assertEqual(tracks['used_direct'], ['unknown'])
            self.assertIsNone(normal['unknown']['credit'])

    def test_presence_and_old_texture_never_override_judge_scores(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            for legacy in (False, True):
                if legacy:
                    put(out / 'import_presence.json', {'S': 100})
                    put(out / 'texture_ingame.json', {'S': 0})
                result = {'dimensions': {'import': {'S': 50}, 'texture': {'S': 100}}}
                scoring.decorate_result(out, [], result, {'suite': 'stage3'}, None, {}, {})
                self.assertEqual(result['dimensions'], {'import': {'S': 50}, 'texture': {'S': 100}})
                self.assertEqual(result['integration_scoring_policy'], 'judge-only-10-50-100.20261201')
                if legacy:
                    self.assertFalse(result['integration_diagnostics']['import_presence']['formal_score'])

    def test_direct_verdict_observed_failure_wins(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            put(out / 'direct_trigger.json', {'takes': [{'take': 1, 'verdicts': 'one.json'},
                                                       {'take': 2, 'verdicts': 'two.json'}]})
            put(out / 'one.json', {'a': {'credit': 1}})
            put(out / 'two.json', {'a': {'credit': 0}})
            metric = SimpleNamespace(credit=lambda row, verdict: verdict['credit'])
            result = runtime.direct_verdicts(out, [{'id': 'a', 'metric': 'm'}], {'m': metric})
            self.assertEqual(result['a'][0], 0)

    def test_completed_direct_take_resumes_without_engine_calls(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            put(out / 'direct_trigger.json', {'takes': [{'take': 3, 'done': True}]})
            result = runtime._direct_take(out, {}, [], {}, {}, [], 3, services=Mock())
            self.assertTrue(result['takes'][0]['done'])

    def test_finalize_does_not_call_a_second_texture_judge(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            with patch('pipeline.eval.refinement.import_presence.evaluate') as imports, \
                 patch('pipeline.eval.refinement.texture_ingame.evaluate') as texture:
                finalize.evaluate(out, {'models': {'judge': 'test'}})
            imports.assert_called_once_with(out)
            texture.assert_not_called()

    def test_batch_records_retry_and_attempted_coverage(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            rows = [{'id': 'a', 'metric': 'm', 'mode': 'runtime'}]
            done = {}
            services = runtime.RuntimeServices(
                status=Mock(), feedback=Mock(return_value={}), final_verdicts=lambda *a, **k: done,
                seed_feedback=Mock(return_value=None), unresolved=Mock(return_value=[]),
                repair=Mock(return_value={'ok': True}), asset_views=Mock(), score=Mock(),
                check_trigger_signals=Mock(return_value={'seen': []}), project_budget_s=100)
            def make_plan(*args, **kwargs):
                put(out / 'takes/1/plan_coverage.json', {'planned': ['a']})
                return {}
            def record(*args):
                path = out / 'takes/1/record/actions.jsonl'
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({'criterion_ids': ['a'], 'sent': True}))
            attempts = []
            def judge(*args, **kwargs):
                attempts.append(1)
                if len(attempts) == 1:
                    raise HarnessError('transient')
                done['a'] = {'credit': 1}
            with patch.object(runtime.plan, 'targets', return_value=rows), \
                 patch.object(runtime.plan, 'make_plan', side_effect=make_plan), \
                 patch.object(runtime.budgets, 'for_take', return_value={}), \
                 patch.object(runtime.prepare, 'verify'), \
                 patch.object(runtime.record, 'record', side_effect=record), \
                 patch.object(runtime.record, 'busy_clock', return_value=0), \
                 patch.object(runtime.evidence, 'build', return_value={}), \
                 patch.object(runtime.judge, 'judge', side_effect=judge):
                runtime.run_takes(out, {'budget': {}, 'engine': 'offline'}, rows,
                                       {'m': SimpleNamespace(credit=lambda r, v: v['credit'])}, {}, [], 0,
                                       services=services)
            self.assertEqual(json.loads((out / 'coverage.json').read_text())['attempted'], ['a'])
            services.repair.assert_called_once()
            receipts = [json.loads(line) for line in (out / 'step_recovery.jsonl').read_text().splitlines()]
            self.assertEqual([r['state'] for r in receipts], ['failed', 'recovered'])
            self.assertEqual(len(attempts), 2)
            services.score.assert_called_once_with(out, provisional=True)
