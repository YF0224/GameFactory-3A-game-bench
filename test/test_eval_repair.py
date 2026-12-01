"""Offline fault injection for repair routing, persistence and bounded retries."""
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from pipeline.eval.repair import launch_repair
from pipeline.eval.repair.retry import repair_step, repair_run
from pipeline.eval.whitebox.core import pipeline
from pipeline.eval.whitebox.core.llm import HarnessError
from pipeline.eval.refinement import runtime


class StepRepairTests(TestCase):
    def test_plan_save_record_judge_and_script_exceptions_are_repaired(self):
        for step, error in [('plan.save', OSError('cannot save plan')),
                            ('record', HarnessError('capture slots missing')),
                            ('judge', ValueError('invalid response')),
                            ('script', AttributeError('missing function'))]:
            with self.subTest(step=step), TemporaryDirectory() as directory:
                out = Path(directory)
                completed = out / 'completed_record.json'
                completed.write_text('preserve this recording')
                operation = Mock(side_effect=[error, {'status': 'ok'}])
                repair = Mock(return_value={'ok': True})
                with patch.dict('os.environ', {'A3GAME_AUTO_REPAIR': '1'}):
                    self.assertEqual(repair_step(out, {}, step, operation, repair=repair), {'status': 'ok'})
                self.assertEqual(completed.read_text(), 'preserve this recording')
                self.assertEqual(operation.call_count, 2)
                repair.assert_called_once()
                self.assertIn(type(error).__name__, repair.call_args.args[1])
                self.assertIsNotNone(repair.call_args.args[2]['_repair_workdir'])
                receipts = [json.loads(s) for s in (out / 'step_recovery.jsonl').read_text().splitlines()]
                self.assertEqual([r['state'] for r in receipts], ['failed', 'recovered'])
                self.assertIn('Traceback', receipts[0]['traceback'])

    def test_pipeline_judge_repair_does_not_repeat_successful_record(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            (out / 'input').mkdir()
            (out / 'input/criteria.json').write_text(json.dumps({'version': 'test', 'criteria': []}))
            manifest = {'suite': 'whitebox', 'budget': {}, 'game_id': 'offline', 'engine': 'offline'}
            with patch.object(pipeline.prepare, 'prepare', return_value=manifest), \
                 patch.object(pipeline.prepare, 'verify'), \
                 patch.object(pipeline.standards, 'load', return_value={}), \
                 patch.object(pipeline.plan, 'make_plan', return_value={}) as planner, \
                 patch.object(pipeline.record, 'record') as recorder, \
                 patch.object(pipeline.budgets, 'for_take', return_value={}), \
                 patch.object(pipeline.evidence, 'build_static', return_value={}), \
                 patch.object(pipeline.evidence, 'build', return_value={}), \
                 patch.object(pipeline.refinement_media, 'render_asset_views'), \
                 patch.object(pipeline.judge, 'judge', side_effect=[{}, ValueError('judge response malformed'), {}]) as judge, \
                 patch.object(pipeline, 'final_verdicts', return_value={}), \
                 patch.object(pipeline, 'unresolved', return_value=[]), \
                 patch.object(pipeline, 'score', return_value={'complete': True}), \
                 patch.object(pipeline, '_try_repair', return_value={'ok': True}) as repair:
                self.assertTrue(pipeline.run(out, out, standards_root=out, suite='whitebox')['complete'])
            repair.assert_called_once()
            planner.assert_called_once()
            recorder.assert_called_once()
            self.assertEqual(judge.call_count, 3)

    def test_project_build_error_uses_project_scope(self):
        with TemporaryDirectory() as directory, patch.dict('os.environ', {'A3GAME_AUTO_REPAIR': '1'}), \
             patch.object(launch_repair, 'ENABLED', True):
            repair = Mock(return_value={'ok': True})
            repair_step(Path(directory), {}, 'record', Mock(side_effect=[HarnessError('Unity compile errors'), None]), repair=repair)
            self.assertIsNone(repair.call_args.args[2]['_repair_workdir'])

    def test_normal_fail_verdict_never_invokes_repair(self):
        repair = Mock()
        self.assertEqual(repair_step(Path('/unused'), {}, 'judge', lambda: {'status': 'FAIL'}, repair=repair), {'status': 'FAIL'})
        repair.assert_not_called()

    def test_rejected_repair_preserves_original_error(self):
        with TemporaryDirectory() as directory:
            error = OSError('original write error')
            operation = Mock(side_effect=error)
            with self.assertRaises(OSError) as caught:
                repair_step(Path(directory), {}, 'save', operation, repair=Mock(return_value={'ok': False}))
            self.assertIs(caught.exception, error)
            operation.assert_called_once()

    def test_nested_boundaries_do_not_repair_failed_step_again(self):
        with TemporaryDirectory() as directory, patch.object(pipeline, '_try_repair', return_value={'ok': True}) as repair:
            operation = Mock(side_effect=[OSError('first'), TypeError('still broken')])
            @repair_run
            def evaluate(out):
                return repair_step(out, {}, 'record', operation)
            with self.assertRaises(TypeError) as caught:
                evaluate(Path(directory))
            self.assertIsInstance(caught.exception.__cause__, OSError)
            repair.assert_called_once()
            self.assertEqual(operation.call_count, 2)

    def test_disabled_repair_and_user_interrupt_never_call_agent(self):
        with TemporaryDirectory() as directory:
            repair = Mock()
            with patch.dict('os.environ', {'A3GAME_AUTO_REPAIR': '0'}), self.assertRaises(OSError):
                repair_step(Path(directory), {}, 'save', Mock(side_effect=OSError('disk')), repair=repair)
            with self.assertRaises(KeyboardInterrupt):
                repair_step(Path(directory), {}, 'record', Mock(side_effect=KeyboardInterrupt), repair=repair)
            repair.assert_not_called()

    def test_receipt_failure_does_not_mask_original_error(self):
        with TemporaryDirectory() as directory:
            invalid = Path(directory) / 'file'
            invalid.write_text('not a directory')
            with self.assertRaisesRegex(ValueError, 'original'):
                repair_step(invalid, {}, 'save', Mock(side_effect=ValueError('original')), repair=Mock(return_value=None))

    def test_direct_take_error_is_repairable_and_not_marked_complete(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            services = Mock()
            services.repair.return_value = None
            with patch.object(runtime.budgets, 'for_take', return_value={}), \
                 patch.object(runtime.plan, 'make_plan', side_effect=OSError('cannot save plan')):
                result = runtime._direct_take(out, {'budget': {}}, [], {}, {}, ['check'], 1, feedback={}, services=services)
            services.repair.assert_called_once()
            self.assertFalse(result['takes'][0]['done'])
            self.assertIn('cannot save plan', result['takes'][0]['error'])

    def test_cli_bootstrap_error_is_repaired_and_script_reloaded(self):
        with patch.object(sys, 'path', [str(Path('scripts/eval').resolve())] + sys.path):
            main = runpy.run_path('scripts/eval/evaluate.py')['main']
        with TemporaryDirectory() as directory, \
             patch.dict(main.__globals__, {'_main': Mock(side_effect=AttributeError('script bug'))}), \
             patch('pipeline.eval.repair.retry._receipt'), \
             patch.object(pipeline, '_try_repair', return_value={'ok': True}) as repair, \
             patch.object(runpy, 'run_path', return_value={'_main': Mock(return_value=0)}) as reload:
            self.assertEqual(main(['--stage', '1', '--list']), 0)
            repair.assert_called_once()
            reload.assert_called_once()


class AgentRepairTests(TestCase):
    def test_dispatcher_passes_tool_scope_and_returns_python_reload_files(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            tool = out / 'tools'
            with patch('pipeline.eval.repair.modules', return_value=[]), \
                 patch.object(launch_repair, 'ENABLED', True), \
                 patch.object(pipeline, 'REPAIR_ENABLED', True), \
                 patch.object(launch_repair, 'attempt', return_value={
                     'accepted': True, 'changed_files': [{'file': 'plan.py'}]}) as attempt:
                result = pipeline._try_repair(out, 'OSError: cannot save plan', {'_repair_workdir': str(tool)})
            self.assertTrue(result['ok'])
            self.assertEqual(attempt.call_args.kwargs['workdir'], tool)
            self.assertEqual(result['reload_files'], [str(tool / 'plan.py')])

    def test_incomplete_agent_attempts_still_count_toward_limit(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            (out / 'runtime/launch_repair/01').mkdir(parents=True)
            with patch('pipeline.eval.repair.modules', return_value=[]), \
                 patch.object(pipeline, 'REPAIR_ENABLED', True), \
                 patch.dict('os.environ', {'A3GAME_LAUNCH_REPAIRS': '1'}), \
                 patch.object(launch_repair, 'attempt') as attempt:
                self.assertIsNone(pipeline._try_repair(out, 'error', {}))
            attempt.assert_not_called()

    def test_python_tool_fix_review_and_overlay_are_separate_from_game(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            work = root / 'tool'
            work.mkdir()
            source = work / 'record.py'
            source.write_text('broken = True\n')
            out = root / 'out'
            def fix(*args):
                source.write_text('broken = False\n')
                return {'status': 'repaired', 'root_cause': 'test', 'changes': [], 'not_fixed': ''}
            with patch.object(launch_repair, '_codex', side_effect=fix), \
                 patch.object(launch_repair, 'call_model', return_value={'verdict': 'accept', 'hunks': [], 'summary': 'tool plumbing'}) as review:
                receipt = launch_repair.attempt(out, {}, 'record failed', out / 'takes/1/record', workdir=work)
            self.assertTrue(receipt['accepted'])
            self.assertEqual(receipt['scope'], 'tool')
            self.assertEqual(receipt['changed_files'][0]['kind'], 'code')
            self.assertIn('evaluation-tool repair', review.call_args.kwargs['prompt'])
            self.assertFalse((out / 'runtime/launch_repair/overlay').exists())
            self.assertTrue((out / 'runtime/launch_repair/tool_overlay/record.py').is_file())
            self.assertEqual(launch_repair.reapply(out, root / 'project'), [])
            summary = launch_repair.summary(out)
            self.assertEqual(summary['tool_accepted'], 1)
            self.assertEqual(summary['project_accepted'], 0)
            self.assertEqual(summary['files'], [])

    def test_rejected_tool_fix_restores_existing_python_and_assets(self):
        for filename in ('record.py', 'reference.png'):
            with self.subTest(filename=filename), TemporaryDirectory() as directory:
                root = Path(directory)
                work = root / 'tool'
                work.mkdir()
                source = work / filename
                source.write_text('original')
                def fix(*args):
                    source.write_text('changed')
                    return {'status': 'repaired'}
                with patch.object(launch_repair, '_codex', side_effect=fix), \
                     patch.object(launch_repair, 'call_model', return_value={'verdict': 'reject', 'hunks': [], 'summary': 'bad change'}):
                    receipt = launch_repair.attempt(root / 'out', {}, 'tool error', root / 'record', workdir=work)
                self.assertFalse(receipt['accepted'])
                self.assertTrue(receipt['restored'])
                self.assertEqual(source.read_text(), 'original')
