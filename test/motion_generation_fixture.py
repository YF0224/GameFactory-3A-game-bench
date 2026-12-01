#!/usr/bin/env python3
"""Plan motion from game context, then dispatch to an externally configured backend."""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline.eval.assets.motion.common import (
    BENCH_ROOT, context_for, external_call, identifier, now, read_object,
    selected_tasks, sha256, summarize, validate_artifact, validate_plan,
    write_json, write_text,
)

PROMPT = Path(__file__).with_name("motion_planner_fixture.txt")


def prepare(task: dict[str, Any], *, cases_root: Path, output_root: Path,
            run_id: str, config_path: Path, artifact_dir: Path | None = None) -> Path:
    config = read_object(config_path)
    backends = config.get("backends", {})
    if not isinstance(backends, dict):
        raise ValueError("backends must be an object")
    capabilities = [{"backend_id": name, "task_types": value.get("task_types", []),
                     "representation": value.get("representation"),
                     "description": value.get("description", "")}
                    for name, value in backends.items() if isinstance(value, dict)]
    if not any(task["task_type"] in b["task_types"] for b in capabilities):
        raise ValueError(f"No configured backend supports {task['task_type']}")
    run_root = output_root / identifier(task["game_id"]) / identifier(run_id)
    control = run_root / ".generation" / "motion" / identifier(task["task_id"]) / uuid.uuid4().hex[:12]
    artifact_dir = artifact_dir or run_root / "assets" / "motion" / task["task_id"]
    context = context_for(task, cases_root)
    packet = {"schema_version": "motion_generation_v1", "created_at": now(),
              "run_id": run_id, "context": context, "capabilities": capabilities,
              "artifact_dir": str(artifact_dir.resolve()), "config_sha256": sha256(config_path)}
    packet_file = control / "task_packet.json"
    write_json(packet_file, packet)
    write_text(control / "planner_prompt.txt", PROMPT.read_text(encoding="utf-8"))
    return packet_file


def execute(packet_file: Path, *, config_path: Path, plan_file: Path | None = None,
            backend_runner=None) -> dict[str, Any]:
    packet = read_object(packet_file)
    if packet["config_sha256"] != sha256(config_path):
        raise ValueError("Runtime config changed since preparation; prepare a new packet")
    config = read_object(config_path)
    context = packet["context"]
    task = context["task"]
    artifact_dir = Path(packet["artifact_dir"])
    if artifact_dir.exists() and any(artifact_dir.iterdir()):
        raise FileExistsError(f"Refusing to overwrite motion assets: {artifact_dir}")
    control = packet_file.parent / "execution" / uuid.uuid4().hex[:12]
    control.mkdir(parents=True, exist_ok=False)
    if plan_file is None:
        request_file = control / "design_request.json"
        write_json(request_file, {"context": context, "capabilities": packet["capabilities"]})
        plan = external_call(config.get("agent", {}), config_dir=config_path.parent,
                             request_file=request_file, response_file=control / "agent_plan.json",
                             workspace=control, log_file=control / "agent.log",
                             prompt_file=packet_file.parent / "planner_prompt.txt")
    else:
        plan = read_object(plan_file)
    validate_plan(plan, context, config["backends"])
    write_json(control / "motion_plan.json", plan)
    backend = config["backends"][plan["backend_id"]]
    request_file = control / "generation_request.json"
    write_json(request_file, {"schema_version": "motion_backend_request_v1", "context": context,
                              "plan": plan, "constraints": task,
                              "artifact_dir": str(artifact_dir)})
    if backend_runner is None:
        response = external_call(backend, config_dir=config_path.parent, request_file=request_file,
                                 response_file=control / "backend_result.json", workspace=artifact_dir,
                                 log_file=control / "backend.log")
    else:
        artifact_dir.mkdir(parents=True, exist_ok=True)
        response = backend_runner(read_object(request_file))
        write_json(control / "backend_result.json", response)
    artifact = validate_artifact(response, artifact_dir)
    if artifact["fps"] != task["fps"] or artifact["frame_count"] != task["motion_length"]:
        raise ValueError("Backend output timing differs from the frozen task")
    if artifact["representation"] != plan["representation"]:
        raise ValueError("Backend output representation differs from the plan")
    result = {"schema_version": "motion_artifact_v1", "status": "GENERATED",
              "game_id": task["game_id"], "task_id": task["task_id"], "run_id": packet["run_id"],
              "context": context, "plan": plan, "artifact": artifact,
              "task_packet": str(packet_file), "config_sha256": packet["config_sha256"],
              "created_at": now()}
    write_json(artifact_dir / "meta.json", result)
    write_json(control / "generation_report.json", result)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True, help="External JSON runtime config")
    parser.add_argument("--tasks", type=Path, default=BENCH_ROOT / "test_data/motion_gen_collect.jsonl")
    parser.add_argument("--cases-root", type=Path, default=BENCH_ROOT / "test_data/test_samples")
    parser.add_argument("--output-root", type=Path, default=BENCH_ROOT / "test_data/outputs")
    parser.add_argument("--run-id", default="motion_agent_v1")
    parser.add_argument("--game-id")
    parser.add_argument("--task-id")
    parser.add_argument("--prepare-only", action="store_true", help="Write context packet without running components")
    parser.add_argument("--packet", type=Path, help="Resume one prepared task packet")
    parser.add_argument("--plan", type=Path, help="Use an existing Agent plan; requires --packet")
    args = parser.parse_args(argv)
    if args.plan and not args.packet:
        parser.error("--plan requires --packet")
    config_path = args.config.resolve()
    rows = []
    if args.packet:
        packet = read_object(args.packet)
        tasks = [packet["context"]["task"]]
        run_id = packet["run_id"]
    else:
        tasks = selected_tasks(args.tasks, args.game_id, args.task_id)
        run_id = identifier(args.run_id)
    for task in tasks:
        row = {"game_id": task["game_id"], "task_id": task["task_id"]}
        packet_file = None
        try:
            packet_file = args.packet.resolve() if args.packet else prepare(
                task, cases_root=args.cases_root.resolve(), output_root=args.output_root.resolve(),
                run_id=run_id, config_path=config_path)
            if args.prepare_only:
                row.update(status="PREPARED", task_packet=str(packet_file))
            else:
                result = execute(packet_file, config_path=config_path, plan_file=args.plan)
                row.update(status=result["status"], motion_path=result["artifact"]["motion_path"],
                           task_packet=str(packet_file))
        except Exception as exc:
            row.update(status="ERROR", error=f"{type(exc).__name__}: {exc}")
            if packet_file is not None:
                write_json(packet_file.parent / "error.json", row)
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False))
    summary_root = args.output_root.resolve()
    if args.packet:
        summary_root = Path(packet["artifact_dir"]).parents[4]
    for game_id in {r["game_id"] for r in rows}:
        write_json(summary_root / game_id / run_id / "motion_generation_summary.json",
                   summarize([r for r in rows if r["game_id"] == game_id]))
    return int(any(r["status"] == "ERROR" for r in rows))


if __name__ == "__main__":
    raise SystemExit(main())
