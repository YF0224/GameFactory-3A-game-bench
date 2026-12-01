"""Contracts that prevent target leakage, fabricated audio scores and CG drift."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pipeline.eval.assets.audio.content import sound_messages, stream_observation, validate_decision
from pipeline.eval.assets.cg.original import validate_requirement, validate_consistency


class AudioContentTests(unittest.TestCase):
    def test_observer_receives_only_audio_without_expected_content(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'sound.wav'
            path.write_bytes(b'RIFF-fixture')
            messages = sound_messages(path)
        self.assertEqual(messages[0]['role'], 'system')
        self.assertEqual(messages[1]['role'], 'user')
        self.assertEqual([c['type'] for c in messages[1]['content']], ['input_audio'])
        self.assertNotIn('boxing', json.dumps(messages))

    def test_incomplete_or_truncated_stream_is_not_an_observation(self):
        judge = SimpleNamespace(_api_key=lambda: 'secret', BASE_URL='https://example.test/v1', AUDIO_MODEL='omni')
        for finish in ('length', None):
            with self.subTest(finish=finish), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'audio.wav'
                path.write_bytes(b'RIFF-fixture')
                chunk = {'choices': [{'delta': {'content': 'audible event'}, 'finish_reason': finish}]}
                with patch('pipeline.eval.assets.audio.content.requests.post') as post:
                    response = post.return_value.__enter__.return_value
                    response.status_code = 200
                    response.iter_lines.return_value = [('data: ' + json.dumps(chunk)).encode(), b'data: [DONE]']
                    with self.assertRaises(ValueError):
                        stream_observation(path, Path(directory), judge)

    def test_content_success_needs_all_boolean_flags_and_api_error_cannot_score(self):
        self.assertEqual(validate_decision(dict(recognized=True, coherent=True, semantic_pass=True, reason='match')), 100)
        self.assertEqual(validate_decision(dict(recognized=False, coherent=True, semantic_pass=True, reason='unrecognized')), 0)
        with self.assertRaises(ValueError):
            validate_decision(dict(status='ERROR', score=None))


class CGOriginalTests(unittest.TestCase):
    def setUp(self):
        self.packet = {'frames': [{'timestamp_sec': 0.0}, {'timestamp_sec': .5}, {'timestamp_sec': 1.0}]}
        self.bound = {'checks': [
            {'id': 'a', 'dimension': 'task_compliance', 'weight': 2, 'partial_allowed': True},
            {'id': 'b', 'dimension': 'task_compliance', 'weight': 1, 'partial_allowed': False}]}

    def verdict(self, ident, status):
        return dict(id=ident, status=status, reason='Visible at supplied times', evidence_times_sec=[0.0, .5])

    def test_original_weights_and_partial_credit_are_preserved(self):
        result = validate_requirement({'checks': [self.verdict('a', 'PARTIAL'), self.verdict('b', 'PASS')]},
                                      self.bound, self.packet)
        self.assertAlmostEqual(result['score'], 200 / 3)
        self.assertEqual(result['coverage'], 100)
        self.assertEqual(result['weighted_summary']['partial_weight'], 2)

    def test_unknown_keeps_denominator_and_reduces_coverage(self):
        result = validate_requirement({'checks': [self.verdict('a', 'PASS'), self.verdict('b', 'UNVERIFIED')]},
                                      self.bound, self.packet)
        self.assertEqual(result['score'], 100)
        self.assertAlmostEqual(result['coverage'], 200 / 3)
        self.assertAlmostEqual(result['lower_bound'], 200 / 3)

    def test_forbidden_partial_or_invented_timestamps_rejected(self):
        with self.assertRaises(ValueError):
            validate_requirement({'checks': [self.verdict('a', 'PASS'), self.verdict('b', 'PARTIAL')]},
                                 self.bound, self.packet)
        item = self.verdict('a', 'PASS')
        item['evidence_times_sec'] = [0.0, .25]
        with self.assertRaises(ValueError):
            validate_requirement({'checks': [item, self.verdict('b', 'PASS')]}, self.bound, self.packet)

    def test_consistency_requires_two_observed_times_and_rejects_boolean_rating(self):
        reply = dict(temporal_consistency=4, reasons={'layout': 'stable'}, evidence=[
            {'timestamp_sec': 0, 'observation': 'same layout'}, {'timestamp_sec': .5, 'observation': 'same character'}])
        self.assertEqual(validate_consistency(reply, self.packet)['score'], 75)
        reply['temporal_consistency'] = True
        with self.assertRaises(ValueError):
            validate_consistency(reply, self.packet)


if __name__ == '__main__':
    unittest.main()
