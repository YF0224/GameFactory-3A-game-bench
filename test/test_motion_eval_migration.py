"""Offline orchestration tests; fixture media and judges do not validate real motion quality."""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.eval.assets.motion.common import (
    AXES, context_for, external_call, read_object, selected_tasks, summarize,
    validate_artifact, validate_plan, write_json,
)
from test.motion_generation_fixture import execute, main as generate_main, prepare
from pipeline.eval.assets.motion.pipeline import component_hashes, evaluate, main as evaluate_main, validate_judgment

WORKER = '''import json, sys
from pathlib import Path
mode, request_file, response_file, workspace = sys.argv[1:5]
request = json.loads(Path(request_file).read_text())
workspace = Path(workspace)
workspace.mkdir(parents=True, exist_ok=True)
if mode == "agent":
    task = request["context"]["task"]
    backend = request["capabilities"][0]
    result = {"task_id": task["task_id"], "backend_id": backend["backend_id"],
              "representation": backend["representation"], "motion_prompt": "Apprentice adjusts goggles",
              "game_adaptation": "Calm workroom gesture following the game setting",
              "action_phases": ["Raise hand", "Adjust goggles"],
              "acceptance_checks": ["Hand approaches head"]}
elif mode in ("backend", "retarget"):
    task = request["context"]["task"]
    (workspace / "motion.bvh").write_text("fixture animation")
    (workspace / "preview.mp4").write_bytes(b"fixture preview")
    representation = request["plan"]["representation"] if mode == "backend" else request["target_skeleton"]["representation"]
    result = {"motion_path": "motion.bvh", "preview_paths": ["preview.mp4"],
              "fps": task["fps"], "frame_count": task["motion_length"], "representation": representation}
else:
    axes = {}
    for axis in request["available_axes"]:
        kind = "retarget_preview" if axis == "aesthetic_plausibility" else "source_preview"
        refs = [name for name, value in request["evidence"].items() if value["kind"] == kind]
        if not refs:
            refs = [name for name, value in request["evidence"].items() if value["kind"] == "retarget_preview"]
        axes[axis] = {"status": "SCORED", "score": 4, "reasons": ["Fixture judge response"], "evidence": refs}
    result = {"axes": axes}
if len(sys.argv) > 5 and sys.argv[5] == "wrong_timing":
    result["frame_count"] += 1
Path(response_file).write_text(json.dumps(result))
'''


class MotionPipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.cases = self.root / "cases"
        self.outputs = self.root / "outputs"
        self.task = {"game_id": "G019_clockwork_clones", "task_id": "G019_mot_001",
                     "task_type": "humanoid", "character": "apprentice_clockmaker",
                     "prompt": "Apprentice adjusts goggles", "seed": 3191, "fps": 20,
                     "motion_length": 2, "duration_sec": 0.1, "loop": True,
                     "in_place": True, "in_place_lock_height": True,
                     "target_mesh_path": "missing/model.glb"}
        case = self.cases / self.task["game_id"]
        (case / "motion").mkdir(parents=True)
        (case / "general_requirement.txt").write_text("Clockwork puzzle in a calm workroom", encoding="utf-8")
        (case / "motion/requirement.txt").write_text("Readable hand interactions", encoding="utf-8")
        (case / "3D_object").mkdir()
        (case / "3D_object/object_tasks.jsonl").write_text(json.dumps({
            "task_id": "G019_obj_001", "asset_name": "apprentice_clockmaker",
            "prompt": "Young humanoid with brass goggles"}), encoding="utf-8")
        self.worker = self.root / "worker.py"
        self.worker.write_text(WORKER, encoding="utf-8")
        self.skeleton = self.root / "apprentice.json"
        write_json(self.skeleton, {"joints": ["root", "head"], "shape": "young_humanoid"})
        self.config = {"agent": self.component("agent"),
                       "backends": {"smpl": {**self.component("backend"), "task_types": ["humanoid"],
                                             "representation": "smpl"}},
                       "retarget": self.component("retarget"), "judge": self.component("judge"),
                       "skeletons": {"G019_clockwork_clones/apprentice_clockmaker": {
                           "skeleton_path": "apprentice.json", "representation": "approximate_apprentice",
                           "description": "Frozen young humanoid proportions"}}}
        self.config['rubric_root'] = str(self.root / 'rubric')
        self.freeze_rubric(self.task)
        self.config_path = self.root / "runtime.json"
        write_json(self.config_path, self.config)
        self.artifact_dir = self.outputs / self.task["game_id"] / "test_run/assets/motion" / self.task["task_id"]
        self.eval_dir = self.outputs / self.task["game_id"] / "test_run/eval/motion" / self.task["task_id"]

    def component(self, mode: str) -> dict:
        return {"argv": [sys.executable, str(self.worker), mode, "{request_file}",
                         "{response_file}", "{workspace}"], "timeout_sec": 10}

    def freeze_rubric(self, task):
        path = self.root / 'rubric' / task['game_id'] / 'asset/rubric.json'
        data = read_object(path) if path.exists() else {
            'game_id': task['game_id'], 'motion': {},
            'motion_judge': {'prompt': (Path(__file__).resolve().parents[1] /
                                      'pipeline/eval/assets/motion/judge_prompt.txt').read_text()},
        }
        data['motion'][task['task_id']] = {'prompt': 'Raise one arm toward the head and return to idle.'}
        write_json(path, data)
        return path

    def packet(self) -> Path:
        return prepare(self.task, cases_root=self.cases, output_root=self.outputs,
                       run_id="test_run", config_path=self.config_path)

    def generate(self) -> dict:
        return execute(self.packet(), config_path=self.config_path)

    def measure(self) -> dict:
        return evaluate(self.task, artifact_dir=self.artifact_dir,
                        eval_dir=self.eval_dir, config_path=self.config_path)

    def test_full_chain_without_character_glb(self) -> None:
        generated = self.generate()
        self.assertEqual(generated["context"]["task"], self.task)
        self.assertEqual(len(generated["context"]["documents"]), 2)
        self.assertIn("workroom", generated["context"]["documents"][0]["text"])
        self.assertEqual(generated["context"]["related_assets"][0]["task"]["asset_name"],
                         "apprentice_clockmaker")
        measured = self.measure()
        self.assertEqual(measured["status"], "SCORED")
        self.assertEqual(set(measured["axes"]), set(AXES))
        self.assertEqual(measured["axes"]["aesthetic_plausibility"]["score"], 4)
        self.assertIn("retarget_preview_0", measured["axes"]["aesthetic_plausibility"]["evidence"])
        self.assertTrue((self.eval_dir / "metrics.json").is_file())

    def test_explicit_default_proxy_and_character_override(self) -> None:
        self.generate()
        specific = self.config['skeletons'].pop('G019_clockwork_clones/apprentice_clockmaker')
        self.config['skeletons']['default'] = specific
        write_json(self.config_path, self.config)
        self.assertEqual(self.measure()['status'], 'SCORED')
        # An invalid per-character entry must not silently fall back to the proxy.
        self.config['skeletons']['G019_clockwork_clones/apprentice_clockmaker'] = {
            **specific, 'skeleton_path': 'missing.json'}
        write_json(self.config_path, self.config)
        measured = self.measure()
        self.assertEqual(measured['axes']['aesthetic_plausibility']['status'], 'EVIDENCE_MISSING')
        self.assertIn('retarget_error', measured)

    def test_module_adapters_and_builtin_retarget_dependencies_are_fingerprinted(self) -> None:
        module = self.root / 'adapter.py'
        module.write_text('VERSION = 1\n')
        config = {'retarget': {'argv': [sys.executable, '-m', 'adapter']}}
        before = component_hashes(config, self.root)
        module.write_text('VERSION = 2\n')
        self.assertNotEqual(before, component_hashes(config, self.root))
        config['retarget']['argv'][-1] = 'pipeline.eval.assets.motion.retarget'
        hashes = component_hashes(config, self.root)
        self.assertTrue(any(path.endswith('/retarget_utils/npz.py') for path in hashes))

    def test_judge_uses_frozen_prompt_without_generation_prompt_or_plan(self):
        self.generate()
        measured = self.measure()
        self.assertEqual(measured['status'], 'SCORED')
        request = read_object(next(self.eval_dir.rglob('judge_request.json')))
        self.assertEqual(request['rubric']['prompt'], 'Raise one arm toward the head and return to idle.')
        self.assertNotIn('prompt', request['context']['task'])
        self.assertNotIn('documents', request['context'])
        self.assertNotIn('plan', request)
        self.assertTrue(next(self.eval_dir.rglob('motion_rubric.json')).is_file())

    def test_missing_frozen_motion_prompt_does_not_fall_back_to_task(self):
        self.generate()
        path = self.freeze_rubric(self.task)
        data = read_object(path)
        data['motion'][self.task['task_id']]['prompt'] = ''
        write_json(path, data)
        result = evaluate(self.task, artifact_dir=self.artifact_dir, eval_dir=self.eval_dir,
                          config_path=self.config_path, preflight=True)
        self.assertEqual(result['status'], 'ERROR')
        self.assertIn('Missing frozen motion prompt', result['error'])
        self.assertFalse(self.eval_dir.exists())

    def test_frozen_prompt_changes_invalidate_cached_scores(self):
        self.generate()
        self.measure()
        path = self.root / 'rubric' / self.task['game_id'] / 'asset/rubric.json'
        data = read_object(path)
        data['motion'][self.task['task_id']]['prompt'] = 'Lower the arm and bow.'
        write_json(path, data)
        result = evaluate(self.task, artifact_dir=self.artifact_dir, eval_dir=self.eval_dir,
                          config_path=self.config_path, resume=True)
        self.assertEqual(result['status'], 'SCORED')
        self.assertFalse(result.get('cached', False))
        self.assertEqual(len(list(self.eval_dir.rglob('judge_result.json'))), 2)

    def test_explicit_sample_subpath_and_persistent_backend(self) -> None:
        destination = self.outputs / "model" / self.task["game_id"] / "motion" / self.task["task_id"]
        packet_file = prepare(self.task, cases_root=self.cases, output_root=self.outputs,
                              run_id="test_run", config_path=self.config_path, artifact_dir=destination)
        packet = read_object(packet_file)
        self.assertEqual(Path(packet["artifact_dir"]), destination)
        plan = {"task_id": self.task["task_id"], "backend_id": "smpl", "representation": "smpl",
                "motion_prompt": "Adjust goggles", "game_adaptation": "Calm workshop",
                "action_phases": ["Raise hand", "Lower hand"], "acceptance_checks": ["Hand near head"]}
        plan_file = packet_file.parent / "plan.json"
        write_json(plan_file, plan)
        requests = []

        def backend(request):
            requests.append(request)
            (destination / "motion.bvh").write_text("fixture animation")
            return {"motion_path": "motion.bvh", "preview_paths": [], "fps": 20,
                    "frame_count": 2, "representation": "smpl"}

        result = execute(packet_file, config_path=self.config_path, plan_file=plan_file,
                         backend_runner=backend)
        self.assertEqual(result["status"], "GENERATED")
        self.assertEqual(requests[0]["constraints"], self.task)
        self.assertEqual(requests[0]["context"], packet["context"])
        self.assertTrue((destination / "meta.json").is_file())

    def test_prepare_does_not_load_or_execute_models(self) -> None:
        config = dict(self.config)
        config["agent"] = {"argv": ["nonexistent-agent"]}
        write_json(self.config_path, config)
        packet = read_object(self.packet())
        self.assertEqual(packet["capabilities"][0]["representation"], "smpl")
        self.assertFalse(self.artifact_dir.exists())

    def test_resume_packet_writes_summary_to_original_run(self) -> None:
        packet = self.packet()
        with contextlib.redirect_stdout(io.StringIO()):
            code = generate_main(["--config", str(self.config_path), "--packet", str(packet)])
        self.assertEqual(code, 0)
        summary = read_object(self.outputs / self.task["game_id"] / "test_run/motion_generation_summary.json")
        self.assertEqual(summary["status_counts"], {"GENERATED": 1})
        self.assertTrue((self.artifact_dir / "meta.json").is_file())

    def test_missing_game_context_is_not_silently_ignored(self) -> None:
        (self.cases / self.task["game_id"] / "general_requirement.txt").unlink()
        with self.assertRaises(FileNotFoundError):
            context_for(self.task, self.cases)

    def test_unsupported_nonhuman_backend(self) -> None:
        self.task["task_type"] = "vehicle"
        with self.assertRaisesRegex(ValueError, "No configured backend"):
            self.packet()

    def test_plan_cannot_add_loading_or_constraint_fields(self) -> None:
        result = self.generate()
        for key in ("checkpoint", "argv", "loop"):
            plan = {**result["plan"], key: "override"}
            with self.assertRaisesRegex(ValueError, "Unexpected plan fields"):
                validate_plan(plan, result["context"], self.config["backends"])

    def test_frozen_runtime_and_existing_assets(self) -> None:
        packet = self.packet()
        self.config["agent"]["timeout_sec"] = 11
        write_json(self.config_path, self.config)
        with self.assertRaisesRegex(ValueError, "changed since preparation"):
            execute(packet, config_path=self.config_path)
        self.generate()
        with self.assertRaises(FileExistsError):
            self.generate()

    def test_wrong_generation_timing_fails(self) -> None:
        self.config["backends"]["smpl"]["argv"].append("wrong_timing")
        write_json(self.config_path, self.config)
        with self.assertRaisesRegex(ValueError, "timing differs"):
            self.generate()
        self.assertFalse((self.artifact_dir / "meta.json").exists())

    def test_missing_skeleton_keeps_other_axes(self) -> None:
        self.generate()
        self.config["skeletons"] = {}
        write_json(self.config_path, self.config)
        result = self.measure()
        self.assertEqual(result["status"], "PARTIAL")
        self.assertIsNone(result["axes"][AXES[2]]["score"])
        self.assertEqual(result["axes"][AXES[0]]["score"], 4)

    def test_missing_preview_does_not_get_fabricated_scores(self) -> None:
        self.generate()
        meta_path = self.artifact_dir / "meta.json"
        meta = read_object(meta_path)
        meta["artifact"]["preview_paths"] = []
        write_json(meta_path, meta)
        self.config["skeletons"] = {}
        write_json(self.config_path, self.config)
        result = self.measure()
        self.assertEqual(result["status"], "EVIDENCE_MISSING")
        self.assertTrue(all(item["score"] is None for item in result["axes"].values()))

    def test_retarget_failure_is_separate_from_source_quality(self) -> None:
        self.generate()
        self.config["retarget"]["argv"].append("wrong_timing")
        write_json(self.config_path, self.config)
        result = self.measure()
        self.assertEqual(result["status"], "PARTIAL")
        self.assertIn("timing", result["retarget_error"])
        self.assertIsNone(result["axes"][AXES[2]]["score"])

    def test_modified_motion_or_context_is_rejected(self) -> None:
        self.generate()
        (self.artifact_dir / "motion.bvh").write_text("changed")
        self.assertEqual(self.measure()["status"], "ERROR")
        modified = {**self.task, "prompt": "Another motion"}
        result = evaluate(modified, artifact_dir=self.artifact_dir, eval_dir=self.eval_dir,
                          config_path=self.config_path)
        self.assertIn("frozen generation context", result["error"])

    def test_judge_cannot_score_unknown_or_nonvisual_evidence(self) -> None:
        evidence = {"motion": {"kind": "source_motion"}, "preview": {"kind": "source_preview"}}
        for score, refs in ((True, ["preview"]), (6, ["preview"]), (float("nan"), ["preview"]),
                            (4, ["unknown"]), (4, ["motion"])):
            value = {"axes": {AXES[0]: {"status": "SCORED", "score": score,
                                       "reasons": ["test"], "evidence": refs}}}
            with self.assertRaises(ValueError):
                validate_judgment(value, [AXES[0]], evidence)
        value = {"axes": {AXES[2]: {"status": "SCORED", "score": 4,
                                    "reasons": ["test"], "evidence": ["preview"]}}}
        with self.assertRaises(ValueError):
            validate_judgment(value, [AXES[2]], evidence)

    def test_escaping_artifact_and_stale_response_are_rejected(self) -> None:
        outside = self.root / "outside.bvh"
        outside.write_text("fixture")
        self.artifact_dir.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "inside"):
            validate_artifact({"motion_path": str(outside)}, self.artifact_dir)
        response = self.root / "response.json"
        write_json(response, {})
        with self.assertRaises(FileExistsError):
            external_call(self.component("backend"), config_dir=self.root,
                          request_file=self.root / "request.json", response_file=response,
                          workspace=self.artifact_dir, log_file=self.root / "log.txt")

    def test_cli_failed_and_missing_tasks_remain_in_denominator(self) -> None:
        other = {**self.task, "task_id": "vehicle_001", "task_type": "vehicle"}
        tasks = self.root / "tasks.jsonl"
        tasks.write_text("\n".join(json.dumps(t) for t in (self.task, other)), encoding="utf-8")
        args = ["--config", str(self.config_path), "--tasks", str(tasks),
                "--output-root", str(self.outputs), "--run-id", "test_run"]
        with contextlib.redirect_stdout(io.StringIO()):
            code = generate_main(args + ["--cases-root", str(self.cases), "--prepare-only"])
            eval_code = evaluate_main(args)
        self.assertEqual(code, 1)
        self.assertEqual(eval_code, 1)
        summary = read_object(self.outputs / self.task["game_id"] / "test_run/eval/motion_summary.json")
        self.assertEqual(summary["task_count"], 1)
        self.assertEqual(summary["status_counts"], {"BLOCKED_DEPENDENCY": 1})
        self.assertEqual(summary["axes"][AXES[0]]["scored_count"], 0)

    def test_duplicate_tasks_and_path_traversal_are_rejected(self) -> None:
        tasks = self.root / "tasks.jsonl"
        tasks.write_text("\n".join(json.dumps(self.task) for _ in range(2)))
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            selected_tasks(tasks)
        self.task["game_id"] = "../escape"
        tasks.write_text(json.dumps(self.task))
        with self.assertRaisesRegex(ValueError, "identifier"):
            selected_tasks(tasks)

    def test_summary_is_per_axis_without_synthetic_total(self) -> None:
        row = {"status": "PARTIAL", "axes": {
            AXES[0]: {"status": "SCORED", "score": 4},
            AXES[1]: {"status": "EVIDENCE_MISSING", "score": None},
            AXES[2]: {"status": "EVIDENCE_MISSING", "score": None}}}
        summary = summarize([row, {"status": "ERROR"}])
        self.assertEqual(summary["axes"][AXES[0]], {"mean": 4, "scored_count": 1, "task_count": 2})
        self.assertIsNone(summary["axes"][AXES[2]]["mean"])
        self.assertNotIn("total_score", summary)

    def batch_record(self, task: dict, group: str = "agent_momask") -> dict:
        self.freeze_rubric(task)
        destination = self.root / "assets/motion" / group / task["game_id"] / "motion" / task["task_id"]
        packet = prepare(task, cases_root=self.cases, output_root=self.outputs, run_id=group,
                         config_path=self.config_path, artifact_dir=destination)
        result = execute(packet, config_path=self.config_path)
        return {"game_id": task["game_id"], "task_id": task["task_id"], "backend_id": "momask",
                "status": "GENERATED", "output_dir": str(destination.relative_to(self.root)),
                "meta_path": str((destination / "meta.json").relative_to(self.root)),
                "motion_sha256": result["artifact"]["motion_sha256"]}

    def batch_args(self, records: list[dict], tasks: list[dict]) -> list[str]:
        manifest = self.root / "manifest.jsonl"
        manifest.write_text("\n".join(json.dumps(r) for r in records), encoding="utf-8")
        task_file = self.root / "tasks.jsonl"
        task_file.write_text("\n".join(json.dumps(t) for t in tasks), encoding="utf-8")
        return ["--config", str(self.config_path), "--manifest", str(manifest),
                "--tasks", str(task_file), "--project-root", str(self.root),
                "--eval-root", str(self.root / "evaluation"), "--run-id", "test_eval"]

    def run_eval_cli(self, args: list[str]) -> int:
        with contextlib.redirect_stdout(io.StringIO()):
            return evaluate_main(args)

    def test_preflight_is_read_only_and_missing_judge_fails(self) -> None:
        self.generate()
        result = evaluate(self.task, artifact_dir=self.artifact_dir, eval_dir=self.eval_dir,
                          config_path=self.config_path, preflight=True)
        self.assertEqual(result["status"], "READY")
        self.assertFalse(self.eval_dir.exists())
        self.config.pop("judge")
        write_json(self.config_path, self.config)
        result = evaluate(self.task, artifact_dir=self.artifact_dir, eval_dir=self.eval_dir,
                          config_path=self.config_path, preflight=True)
        self.assertEqual(result["status"], "ERROR")
        self.assertIn("argv", result["error"])
        self.assertFalse(self.eval_dir.exists())

    def test_manifest_relocates_old_mount_without_editing_meta(self) -> None:
        record = self.batch_record(self.task)
        meta_file = self.root / record["meta_path"]
        meta = read_object(meta_file)
        artifact = meta["artifact"]
        artifact["motion_path"] = artifact["motion_path"].replace(str(self.root), "/old/mount")
        artifact["preview_paths"] = [p.replace(str(self.root), "/old/mount") for p in artifact["preview_paths"]]
        for document in meta["context"]["documents"]:
            document["path"] = document["path"].replace(str(self.root), "/old/mount")
        write_json(meta_file, meta)
        original = meta_file.read_bytes()
        args = self.batch_args([record], [self.task])
        self.assertEqual(self.run_eval_cli(args + ["--preflight"]), 0)
        self.assertFalse((self.root / "evaluation").exists())
        self.assertEqual(self.run_eval_cli(args), 0)
        self.assertEqual(meta_file.read_bytes(), original)
        metrics = read_object(self.root / "evaluation/test_eval/agent_momask" /
                              self.task["game_id"] / "motion" / self.task["task_id"] / "metrics.json")
        self.assertEqual(metrics["status"], "SCORED")
        request = next((self.root / "evaluation").rglob("retarget_request.json"))
        self.assertTrue(Path(read_object(request)["artifact"]["motion_path"]).is_file())

    def test_manifest_models_have_separate_results_and_human_denominators(self) -> None:
        other = {**self.task, "task_id": "missing_human"}
        nonhuman = {**self.task, "task_id": "vehicle", "task_type": "vehicle"}
        records = [self.batch_record(self.task, group) for group in ("agent_momask", "agent_unimate")]
        args = self.batch_args(records, [self.task, other, nonhuman])
        self.assertEqual(self.run_eval_cli(args), 1)
        for group in ("agent_momask", "agent_unimate"):
            summary = read_object(self.root / "evaluation/test_eval" / group / "motion_summary.json")
            self.assertEqual(summary["task_count"], 2)
            self.assertEqual(summary["status_counts"], {"SCORED": 1, "BLOCKED_DEPENDENCY": 1})
        self.assertEqual(self.run_eval_cli(args + ["--model", "agent_momask", "--task-id", self.task["task_id"]]), 0)

    def test_incremental_summary_preserves_other_tasks_and_resume(self) -> None:
        other = {**self.task, "task_id": "human_002"}
        records = [self.batch_record(task) for task in (self.task, other)]
        args = self.batch_args(records, [self.task, other])
        self.assertEqual(self.run_eval_cli(args + ["--task-id", self.task["task_id"]]), 0)
        summary_file = self.root / "evaluation/test_eval/agent_momask/motion_summary.json"
        self.assertEqual(read_object(summary_file)["status_counts"], {"SCORED": 1, "PENDING": 1})
        self.assertEqual(self.run_eval_cli(args + ["--task-id", other["task_id"]]), 0)
        self.assertEqual(read_object(summary_file)["status_counts"], {"SCORED": 2})
        attempts = list((self.root / "evaluation").rglob("judge_result.json"))
        self.assertEqual(self.run_eval_cli(args), 0)
        self.assertEqual(list((self.root / "evaluation").rglob("judge_result.json")), attempts)
        self.assertEqual(read_object(summary_file)["task_count"], 2)

    def test_resume_invalidates_modified_source_preview(self) -> None:
        self.generate()
        self.measure()
        original = len(list(self.eval_dir.rglob("judge_result.json")))
        result = evaluate(self.task, artifact_dir=self.artifact_dir, eval_dir=self.eval_dir,
                          config_path=self.config_path, resume=True)
        self.assertTrue(result["cached"])
        (self.artifact_dir / "preview.mp4").write_bytes(b"changed preview")
        result = evaluate(self.task, artifact_dir=self.artifact_dir, eval_dir=self.eval_dir,
                          config_path=self.config_path, resume=True)
        self.assertFalse(result.get("cached", False))
        self.assertEqual(len(list(self.eval_dir.rglob("judge_result.json"))), original + 1)
        self.assertEqual(len(list((self.eval_dir / "history").glob("*.json"))), 1)

    def test_force_repeats_judging_and_preserves_history(self) -> None:
        record = self.batch_record(self.task)
        args = self.batch_args([record], [self.task])
        self.assertEqual(self.run_eval_cli(args), 0)
        self.assertEqual(self.run_eval_cli(args + ["--force"]), 0)
        self.assertEqual(len(list((self.root / "evaluation").rglob("judge_result.json"))), 2)
        self.assertEqual(len(list((self.root / "evaluation").rglob("history/*.json"))), 1)

    def test_manifest_hash_mismatch_stops_before_judging(self) -> None:
        record = self.batch_record(self.task)
        record["motion_sha256"] = "wrong hash"
        args = self.batch_args([record], [self.task])
        self.assertEqual(self.run_eval_cli(args), 1)
        self.assertFalse((self.root / "evaluation").exists())

    def test_manifest_duplicate_outputs_and_model_typos_fail(self) -> None:
        record = self.batch_record(self.task)
        args = self.batch_args([record, record], [self.task])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            self.run_eval_cli(args)
        self.assertEqual(error.exception.code, 2)
        args = self.batch_args([record], [self.task])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_eval_cli(args + ["--model", "typo"])
        self.assertFalse((self.root / "evaluation").exists())

    def test_relocation_does_not_allow_escaping_preview(self) -> None:
        record = self.batch_record(self.task)
        meta_file = self.root / record["meta_path"]
        meta = read_object(meta_file)
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"outside preview")
        meta["artifact"]["preview_paths"] = [str(outside)]
        write_json(meta_file, meta)
        args = self.batch_args([record], [self.task])
        self.assertEqual(self.run_eval_cli(args + ["--preflight"]), 1)
        self.assertFalse((self.root / "evaluation").exists())

    def test_require_retarget_fails_before_judge_when_skeleton_missing(self) -> None:
        self.generate()
        self.config["skeletons"] = {}
        write_json(self.config_path, self.config)
        result = evaluate(self.task, artifact_dir=self.artifact_dir, eval_dir=self.eval_dir,
                          config_path=self.config_path, require_retarget=True, preflight=True)
        self.assertEqual(result["status"], "ERROR")
        self.assertFalse(self.eval_dir.exists())

    def test_source_timing_is_checked_before_judge(self) -> None:
        self.generate()
        meta_file = self.artifact_dir / "meta.json"
        meta = read_object(meta_file)
        meta["artifact"]["frame_count"] += 1
        write_json(meta_file, meta)
        result = evaluate(self.task, artifact_dir=self.artifact_dir, eval_dir=self.eval_dir,
                          config_path=self.config_path, preflight=True)
        self.assertEqual(result["status"], "ERROR")
        self.assertIn("timing", result["error"])
        self.assertFalse(self.eval_dir.exists())

    def test_unselected_manifest_mismatch_and_changed_output_are_stale(self) -> None:
        other = {**self.task, "task_id": "human_002"}
        records = [self.batch_record(task) for task in (self.task, other)]
        args = self.batch_args(records, [self.task, other])
        self.assertEqual(self.run_eval_cli(args), 0)
        other_eval = self.root / "evaluation/test_eval/agent_momask" / other["game_id"] / "motion" / other["task_id"]
        preview = next(other_eval.rglob("retarget/preview.mp4"))
        original = preview.read_bytes()
        preview.write_bytes(b"changed output")
        self.assertEqual(self.run_eval_cli(args + ["--task-id", self.task["task_id"]]), 0)
        summary_file = self.root / "evaluation/test_eval/agent_momask/motion_summary.json"
        self.assertEqual(read_object(summary_file)["status_counts"], {"SCORED": 1, "STALE": 1})
        preview.write_bytes(original)
        records[1]["motion_sha256"] = "wrong hash"
        args = self.batch_args(records, [self.task, other])
        self.assertEqual(self.run_eval_cli(args + ["--task-id", self.task["task_id"]]), 0)
        self.assertEqual(read_object(summary_file)["status_counts"], {"SCORED": 1, "STALE": 1})

    def test_adapter_changes_invalidate_cache(self) -> None:
        self.generate()
        self.measure()
        self.worker.write_text(WORKER + "\n", encoding="utf-8")
        result = evaluate(self.task, artifact_dir=self.artifact_dir, eval_dir=self.eval_dir,
                          config_path=self.config_path, resume=True)
        self.assertEqual(result["status"], "SCORED")
        self.assertFalse(result.get("cached", False))
        self.assertEqual(len(list(self.eval_dir.rglob("judge_result.json"))), 2)

    def test_corrupt_metrics_can_be_retried(self) -> None:
        self.generate()
        self.measure()
        (self.eval_dir / "metrics.json").write_text("broken json", encoding="utf-8")
        result = evaluate(self.task, artifact_dir=self.artifact_dir, eval_dir=self.eval_dir,
                          config_path=self.config_path, resume=True)
        self.assertEqual(result["status"], "SCORED")
        history = read_object(next((self.eval_dir / "history").glob("*.json")))
        self.assertEqual(history["raw_metrics"], "broken json")

    def test_manifest_hash_constraint_is_checked_inside_evaluate(self) -> None:
        self.generate()
        result = evaluate(self.task, artifact_dir=self.artifact_dir, eval_dir=self.eval_dir,
                          config_path=self.config_path, expected_motion_sha256="wrong hash")
        self.assertEqual(result["status"], "ERROR")
        self.assertEqual(read_object(self.eval_dir / "metrics.json")["status"], "ERROR")
        self.assertFalse(list(self.eval_dir.rglob("judge_request.json")))
        self.assertFalse(list(self.eval_dir.rglob("retarget_request.json")))

    def test_relocation_supports_motion_subdirectories(self) -> None:
        record = self.batch_record(self.task)
        meta_file = self.root / record["meta_path"]
        meta = read_object(meta_file)
        old_motion = Path(meta["artifact"]["motion_path"])
        exported = old_motion.parent / "export/motion.bvh"
        exported.parent.mkdir()
        old_motion.rename(exported)
        meta["artifact"]["motion_path"] = str(exported).replace(str(self.root), "/old/mount")
        meta["artifact"]["preview_paths"] = [p.replace(str(self.root), "/old/mount")
                                             for p in meta["artifact"]["preview_paths"]]
        write_json(meta_file, meta)
        args = self.batch_args([record], [self.task])
        self.assertEqual(self.run_eval_cli(args + ["--preflight"]), 0)
        self.assertFalse((self.root / "evaluation").exists())

    def test_external_judge_cannot_modify_source_evidence(self) -> None:
        self.generate()
        mutation = "\nif mode == 'judge':\n Path(request['evidence']['source_preview_0']['path']).write_bytes(b'changed')\n"
        self.worker.write_text(WORKER + mutation, encoding="utf-8")
        result = self.measure()
        self.assertEqual(result["status"], "ERROR")
        self.assertIn("evidence changed", result["error"])
        self.assertTrue(all(item["score"] is None for item in result["axes"].values()))


if __name__ == "__main__":
    unittest.main()
