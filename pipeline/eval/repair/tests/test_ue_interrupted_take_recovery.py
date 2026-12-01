"""Offline fault injection; never launch an engine or modify real run outputs."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

from pipeline.eval.repair import modules, ue_interrupted_take_recovery as recovery
from pipeline.eval.whitebox.core.paths import sha256

PROCESS_TABLE = 'engine_adapters.ue5.playtest.isolation.process_table'


class InterruptedTakeTests(TestCase):
    def setUp(self):
        # All fixtures live inside the authorized eval workspace.
        self.temp = TemporaryDirectory(dir=Path(__file__).resolve().parents[2])
        self.addCleanup(self.temp.cleanup)
        self.out = Path(self.temp.name)
        self.record = self.out / 'takes/2/record'
        self.native = self.record / 'native/take'
        self.native.mkdir(parents=True)
        project = self.out / 'runtime/project'
        command = ['/engine/UnrealEditor', str(project / 'Game.uproject'),
                   f'-A3PlaytestOutput={self.native}']
        self.command = ' '.join(command)
        self.put('launch.json', {'command': command, 'pid': 123, 'port': 1234,
                                 'native_input_token': 'token'})
        self.put('play_started.json', {'pid': 123, 'native_recorder': True,
                                      'native_input_token': 'token', 'native_input_port': 1234})
        self.put('capture_schedule.json', {'points': [0, 1000, 300000]})
        self.put('startup_readiness.json', {
            'pid': 123, 'recording_ms': 300000,
            'marker_sha256': sha256(self.native / 'play_started.json'),
            'capture_schedule_sha256': sha256(self.native / 'capture_schedule.json')})
        self.put('process_ownership.json', {'identities': {'123': ['original start', self.command]}})
        (self.record.parent / 'plan.json').write_text('{"accepted": true}')
        (self.native / 'engine.log').write_text('engine output\n')
        (self.native / 'unreal.log').write_text(
            'Engine exit requested (reason: Mac GracefulTerminationHandler)\n')
        (self.native / 'frame_index.jsonl').write_text('{"sample_at_ms": 67500}\n')
        (self.native / 'frames').mkdir()
        (self.native / 'frames/original.png').write_bytes(b'unchanged raw evidence')
        self.error = f'{self.record / "native"} {recovery.ERROR_PATTERNS[0]}'

    def put(self, name, value):
        (self.native / name).write_text(json.dumps(value))

    def apply(self, table=None):
        with patch(PROCESS_TABLE, return_value=table or {}):
            return recovery.apply(self.out, manifest={'engine': 'ue5'}, error=self.error)

    def test_archives_every_byte_without_creating_a_result_and_is_bounded(self):
        self.assertIn('ue_interrupted_take_recovery', modules())
        before = {str(p.relative_to(self.record / 'native')): sha256(p)
                  for p in (self.record / 'native').rglob('*') if p.is_file()}
        self.assertTrue(self.apply()['ok'])
        archive = self.record / recovery.ARCHIVE
        after = {str(p.relative_to(archive / 'native')): sha256(p)
                 for p in (archive / 'native').rglob('*') if p.is_file()}
        self.assertEqual(before, after)
        self.assertEqual(json.loads((archive / 'recovery.json').read_text())['native_sha256'], before)
        self.assertFalse((self.record / 'native').exists())
        self.assertFalse((self.record / 'record_result.json').exists())
        self.assertFalse(self.apply()['ok'])

    def test_live_owner_or_other_project_process_blocks_recovery(self):
        for table in ({123: (1, 'original start', self.command)},
                      {456: (1, 'new start', self.command)}):
            with self.subTest(table=table):
                self.assertFalse(self.apply(table)['ok'])
                self.assertTrue(self.native.exists())

    def test_completed_or_product_failure_is_preserved(self):
        for name in ('cleanup.json', 'runner_exit.json', 'game_crash.json'):
            with self.subTest(name=name):
                self.put(name, {})
                self.assertFalse(self.apply()['ok'])
                (self.native / name).unlink()
        for marker in ('Fatal error:', '=== Critical error: ===', 'Assertion failed:', 'SIGSEGV'):
            with self.subTest(marker=marker):
                log = self.native / 'unreal.log'
                original = log.read_text()
                log.write_text(original + marker)
                self.assertFalse(self.apply()['ok'])
                log.write_text(original)
        self.assertTrue(self.native.exists())

    def test_unknown_exit_and_complete_window_remain_blocked(self):
        (self.native / 'frame_index.jsonl').write_text('{"sample_at_ms": 300000}\n')
        self.assertFalse(self.apply()['ok'])
        (self.native / 'frame_index.jsonl').write_text('{"sample_at_ms": 67500}\n')
        (self.native / 'unreal.log').write_text('normal game exit')
        self.assertFalse(self.apply()['ok'])

    def test_process_inspection_failure_does_not_archive(self):
        with patch(PROCESS_TABLE, side_effect=PermissionError('ps blocked')):
            result = recovery.apply(self.out, manifest={'engine': 'ue5'}, error=self.error)
        self.assertFalse(result['ok'])
        self.assertIn('ps blocked', result['detail'])
        self.assertTrue(self.native.exists())

    def test_changed_binding_or_link_is_rejected(self):
        self.put('play_started.json', {'pid': 999})
        self.assertFalse(self.apply()['ok'])
        (self.native / 'linked').symlink_to(self.native / 'engine.log')
        self.assertFalse(self.apply()['ok'])

    def test_another_recorder_holds_lock(self):
        from pipeline.eval.whitebox.record.record import _record_lock
        with _record_lock(self.out, 2):
            self.assertFalse(self.apply()['ok'])
        self.assertTrue(self.native.exists())


if __name__ == '__main__':
    main()
