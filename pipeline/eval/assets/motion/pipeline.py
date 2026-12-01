#!/usr/bin/env python3
"""Evaluate requirement match, game match and retargeted visual plausibility."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
import shutil
import sys
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from pipeline.eval.assets.motion.common import (
    AXES, BENCH_ROOT, external_call, identifier, nonempty_file, now, read_object,
    resolve_path, selected_tasks, sha256, summarize, validate_artifact, write_json, write_text,
)
from pipeline.eval.assets.motion.rubric import judge_context, load_motion_rubric

PROMPT = Path(__file__).with_name("judge_prompt.txt")
VISUAL_SUFFIXES = {".mp4", ".webm", ".gif", ".png", ".jpg", ".jpeg", ".webp"}


def missing_axes(reason: str, status: str = "EVIDENCE_MISSING") -> dict[str, Any]:
    return {axis: {"status": status, "score": None, "reasons": [reason], "evidence": []}
            for axis in AXES}


def validate_judgment(value: dict[str, Any], available: list[str],
                      evidence: dict[str, Any]) -> dict[str, Any]:
    axes = value.get("axes")
    if not isinstance(axes, dict) or set(axes) != set(available):
        raise ValueError("Judge must return exactly the available axes")
    result = {}
    for axis, item in axes.items():
        if not isinstance(item, dict):
            raise ValueError(f"Invalid judgment: {axis}")
        status = item.get("status")
        score = item.get("score")
        reasons = item.get("reasons")
        refs = item.get("evidence")
        if not isinstance(reasons, list) or not reasons or not all(isinstance(s, str) and s.strip() for s in reasons):
            raise ValueError(f"Judge requires reasons: {axis}")
        if not isinstance(refs, list) or not all(isinstance(s, str) and s in evidence for s in refs):
            raise ValueError(f"Judge cited unknown evidence: {axis}")
        if status == "SCORED":
            if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score) or not 1 <= score <= 5:
                raise ValueError(f"Score must be finite and in [1, 5]: {axis}")
            required_kind = "retarget_preview" if axis == "aesthetic_plausibility" else None
            if not any(evidence[ref]["kind"] in ({required_kind} if required_kind else {"source_preview", "retarget_preview"}) for ref in refs):
                raise ValueError(f"Scored axis requires visual evidence: {axis}")
        elif status != "EVIDENCE_MISSING" or score is not None:
            raise ValueError(f"Invalid unscored judgment: {axis}")
        result[axis] = {"status": status, "score": score, "reasons": reasons, "evidence": refs}
    return result


def atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=f".{path.name}.", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def evaluation_lock(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".evaluation.lock").open("a") as stream:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(f"Another evaluation is writing to {root}") from exc
        try:
            yield
        finally:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False).encode("utf-8")).hexdigest()


def validate_component(component: dict[str, Any], config_dir: Path) -> None:
    if not isinstance(component, dict):
        raise ValueError("External component must be an object")
    argv = component.get("argv")
    if not isinstance(argv, list) or not argv or not all(isinstance(s, str) and s for s in argv):
        raise ValueError("External component requires argv: [executable, ...]")
    timeout = component.get("timeout_sec", 600)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout_sec must be a positive finite number")
    cwd = resolve_path(component.get("cwd", "."), config_dir)
    if not cwd.is_dir():
        raise ValueError(f"External component cwd is missing: {cwd}")
    executable = str(resolve_path(argv[0], cwd)) if "/" in argv[0] else shutil.which(argv[0])
    if not executable or not os.access(executable, os.X_OK):
        raise ValueError(f"External component executable is unavailable: {argv[0]}")
    for argument in argv[1:]:
        if argument.endswith(".py") and "{" not in argument:
            nonempty_file(argument, cwd)


def component_hashes(config: dict[str, Any], config_dir: Path) -> dict[str, str]:
    result = {}
    dependencies = {
        "pipeline.eval.assets.motion.retarget": (
            "operators.gen_motion.funcs.retarget_utils.npz",
            "operators.gen_motion.funcs.vibe_motion_utils.bvh",
            "operators.gen_motion.funcs.vibe_motion_utils.motion_utils.skeleton_templates",
            "operators.gen_motion.funcs.vibe_motion_utils.motion_utils.units",
        ),
        "pipeline.eval.assets.motion.visual_judge": (
            "pipeline.eval.assets.judges.codex", "pipeline.eval.assets.judges.qwen",
        ),
    }
    for name in ("judge", "retarget"):
        component = config.get(name, {})
        if not isinstance(component, dict):
            continue
        cwd = resolve_path(component.get("cwd", "."), config_dir)
        argv = component.get("argv", [])
        for argument in argv[1:]:
            if isinstance(argument, str) and argument.endswith(".py") and "{" not in argument:
                path = resolve_path(argument, cwd)
                if path.is_file():
                    result[str(path)] = sha256(path)
        if "-m" in argv and argv.index("-m") + 1 < len(argv):
            module = argv[argv.index("-m") + 1]
            for dependency in (module, *dependencies.get(module, ())):
                if not all(part.isidentifier() for part in dependency.split(".")):
                    continue
                for root in (cwd, BENCH_ROOT):
                    path = root.joinpath(*dependency.split(".")).with_suffix(".py")
                    if path.is_file():
                        result[str(path)] = sha256(path)
                        break
    return result


def source_meta(task: dict[str, Any], artifact_dir: Path, *, project_root: Path | None = None,
                path_maps: list[tuple[Path, Path]] | None = None) -> dict[str, Any]:
    meta = read_object(artifact_dir / "meta.json")
    if meta.get("status") != "GENERATED":
        return meta
    if meta["context"]["task"] != task:
        raise ValueError("Evaluation task differs from frozen generation context")
    artifact = dict(meta["artifact"])
    maps = list(path_maps or [])
    old_motion = Path(artifact["motion_path"])
    if project_root is not None and old_motion.is_absolute():
        relative = artifact_dir.resolve().relative_to(project_root.resolve())
        for old_dir in old_motion.parents:
            if relative.parts and old_dir.parts[-len(relative.parts):] == relative.parts:
                old_root = Path(*old_dir.parts[:-len(relative.parts)])
                maps.append((old_root, project_root.resolve()))
                break
    maps.sort(key=lambda pair: len(pair[0].parts), reverse=True)

    def relocated(value: str) -> str:
        path = Path(value).expanduser()
        if path.is_absolute():
            for old, new in maps:
                try:
                    return str(new / path.relative_to(old))
                except ValueError:
                    continue
        return value

    artifact["motion_path"] = relocated(artifact["motion_path"])
    artifact["preview_paths"] = [relocated(p) for p in artifact.get("preview_paths", [])]
    expected_sha = artifact.get("motion_sha256")
    artifact = validate_artifact(artifact, artifact_dir)
    if artifact["motion_sha256"] != expected_sha:
        raise ValueError("Motion changed since generation")
    if (artifact["fps"], artifact["frame_count"]) != (task["fps"], task["motion_length"]):
        raise ValueError("Source artifact timing differs from task")
    context = dict(meta["context"])
    context["documents"] = [{**d, "path": relocated(d["path"])} for d in context.get("documents", [])]
    context["related_assets"] = [{**a, "source": relocated(a["source"])}
                                 for a in context.get("related_assets", [])]
    return {**meta, "artifact": artifact, "context": context}


def cached_result(path: Path, expected: str, available: list[str]) -> dict[str, Any] | None:
    try:
        value = read_object(path)
        if value.get("input_fingerprint") != expected or value.get("status") not in {"SCORED", "PARTIAL"}:
            return None
        if not available or any(value["axes"][axis]["status"] != "SCORED" for axis in available):
            return None
        validate_judgment({"axes": {axis: value["axes"][axis] for axis in available}},
                          available, value["evidence"])
        for item in value["evidence"].values():
            if sha256(Path(item["path"])) != item["sha256"]:
                return None
        return value
    except (OSError, ValueError, KeyError, TypeError):
        return None


def evaluate(task: dict[str, Any], *, artifact_dir: Path, eval_dir: Path,
             config_path: Path, project_root: Path | None = None,
             path_maps: list[tuple[Path, Path]] | None = None, preflight: bool = False,
             resume: bool = False, require_retarget: bool = False,
             expected_motion_sha256: str | None = None) -> dict[str, Any]:
    row = {"schema_version": "motion_evaluation_v1", "game_id": task["game_id"],
           "task_id": task["task_id"], "created_at": now(),
           "scope": "motion and approximate-shape retargeting; not final character skinning",
           "axes": missing_axes("No evaluation evidence")}
    evidence: dict[str, Any] = {}
    attempt = eval_dir / "attempts" / uuid.uuid4().hex[:12]

    def add_evidence(name: str, path: Path, kind: str) -> None:
        evidence[name] = {"path": str(path), "kind": kind, "sha256": sha256(path)}

    try:
        config = read_object(config_path)
        row["config_sha256"] = sha256(config_path)
        meta_file = artifact_dir / "meta.json"
        if not meta_file.is_file():
            row.update(status="BLOCKED_DEPENDENCY", axes=missing_axes("Generation meta.json is missing"))
        else:
            meta = source_meta(task, artifact_dir, project_root=project_root, path_maps=path_maps)
            row["meta_sha256"] = sha256(meta_file)
            if meta.get("status") != "GENERATED":
                row.update(status="BLOCKED_DEPENDENCY", axes=missing_axes("Generation did not succeed"))
            else:
                artifact = meta["artifact"]
                rubric_root = config.get("rubric_root")
                bound_rubric = load_motion_rubric(task, rubric_root=(
                    resolve_path(rubric_root, config_path.parent) if rubric_root else None))
                row["rubric"] = {key: bound_rubric[key] for key in ("path", "sha256", "task_id")}
                if expected_motion_sha256 is not None and artifact["motion_sha256"] != expected_motion_sha256:
                    raise ValueError("Motion differs from manifest hash")
                motion = Path(artifact["motion_path"])
                add_evidence("motion", motion, "source_motion")
                for index, value in enumerate(artifact.get("preview_paths", [])):
                    path = nonempty_file(value, artifact_dir, confined=True)
                    if path.suffix.lower() not in VISUAL_SUFFIXES:
                        raise ValueError(f"Unsupported visual evidence: {path}")
                    add_evidence(f"source_preview_{index}", path, "source_preview")
                registry = config.get("skeletons", {})
                skeleton = registry.get(f"{task['game_id']}/{task['task_id']}") or registry.get(
                    f"{task['game_id']}/{task.get('character', '')}") or registry.get("default")
                skeleton_path = None
                if skeleton and config.get("retarget"):
                    try:
                        validate_component(config["retarget"], config_path.parent)
                        target = nonempty_file(skeleton.get("skeleton_path"), config_path.parent)
                        if not isinstance(skeleton.get("description"), str) or not skeleton["description"].strip():
                            raise ValueError("Reference skeleton requires a shape description")
                        if not isinstance(skeleton.get("representation"), str) or not skeleton["representation"].strip():
                            raise ValueError("Reference skeleton requires a representation")
                        skeleton_path = target
                        row["skeleton_sha256"] = sha256(target)
                    except Exception as exc:
                        row["retarget_error"] = f"{type(exc).__name__}: {exc}"
                if require_retarget and skeleton_path is None:
                    raise ValueError("Fixed skeleton and valid retarget component required")
                expected_axes = list(AXES if skeleton_path else AXES[:2] if artifact["preview_paths"] else ())
                row["available_axes"] = expected_axes
                if expected_axes:
                    validate_component(config.get("judge", {}), config_path.parent)
                    if not isinstance(meta.get("plan"), dict):
                        raise ValueError("Generation metadata requires a plan object")
                row["input_fingerprint"] = fingerprint({
                    "task": task, "meta": row["meta_sha256"], "config": row["config_sha256"],
                    "prompt": sha256(PROMPT), "pipeline": sha256(Path(__file__)),
                    "common": sha256(Path(__file__).with_name("common.py")),
                    "rubric_loader": sha256(Path(__file__).with_name("rubric.py")),
                    "rubric": bound_rubric["sha256"],
                    "source_evidence": evidence, "skeleton": row.get("skeleton_sha256"),
                    "require_retarget": require_retarget, "manifest_motion": expected_motion_sha256,
                    "adapters": component_hashes(config, config_path.parent),
                })
                if preflight:
                    row.update(status="READY" if expected_axes else "EVIDENCE_MISSING", evidence=evidence)
                    return row
                if resume:
                    cached = cached_result(eval_dir / "metrics.json", row["input_fingerprint"], expected_axes)
                    if cached is not None:
                        return {**cached, "cached": True}
                retarget_ready = False
                if skeleton_path is not None:
                    try:
                        attempt.mkdir(parents=True, exist_ok=True)
                        frozen_skeleton = attempt / ("target_skeleton" + skeleton_path.suffix)
                        shutil.copyfile(skeleton_path, frozen_skeleton)
                        add_evidence("target_skeleton", frozen_skeleton, "target_skeleton")
                        request_file = attempt / "retarget_request.json"
                        workspace = attempt / "retarget"
                        write_json(request_file, {"schema_version": "motion_retarget_request_v1",
                                                  "context": meta["context"], "artifact": artifact,
                                                  "target_skeleton": {**skeleton, "skeleton_path": str(frozen_skeleton)},
                                                  "artifact_dir": str(workspace),
                                                  "purpose": "approximate shape; do not generate a new motion"})
                        response = external_call(config["retarget"], config_dir=config_path.parent,
                                                 request_file=request_file,
                                                 response_file=attempt / "retarget_result.json",
                                                 workspace=workspace, log_file=attempt / "retarget.log")
                        if sha256(frozen_skeleton) != evidence["target_skeleton"]["sha256"]:
                            raise ValueError("Retarget adapter modified the frozen target skeleton")
                        retargeted = validate_artifact(response, workspace)
                        if (retargeted["fps"], retargeted["frame_count"]) != (artifact["fps"], artifact["frame_count"]):
                            raise ValueError("Retargeting changed motion timing")
                        if retargeted["representation"] != skeleton.get("representation"):
                            raise ValueError("Retargeted representation differs from target skeleton")
                        add_evidence("retarget_motion", Path(retargeted["motion_path"]), "retarget_motion")
                        for index, value in enumerate(retargeted["preview_paths"]):
                            path = Path(value)
                            if path.suffix.lower() not in VISUAL_SUFFIXES:
                                raise ValueError(f"Unsupported retarget preview: {path}")
                            add_evidence(f"retarget_preview_{index}", path, "retarget_preview")
                        retarget_ready = bool(retargeted["preview_paths"])
                        row["retarget_artifact"] = retargeted
                    except Exception as exc:
                        row["retarget_error"] = f"{type(exc).__name__}: {exc}"
                        evidence = {k: v for k, v in evidence.items() if v["kind"] != "retarget_preview"}
                visual_ready = any(v["kind"] in {"source_preview", "retarget_preview"} for v in evidence.values())
                available = list(AXES[:2]) if visual_ready else []
                if retarget_ready:
                    available.append(AXES[2])
                axes = missing_axes("No inspectable motion preview")
                axes[AXES[2]] = missing_axes("Fixed approximate skeleton and successful retarget preview required")[AXES[2]]
                if require_retarget and not retarget_ready:
                    raise ValueError("Retarget did not provide a valid preview")
                for item in evidence.values():
                    if sha256(Path(item["path"])) != item["sha256"]:
                        raise ValueError("Evaluation evidence changed during retargeting")
                if available:
                    attempt.mkdir(parents=True, exist_ok=True)
                    prompt_file = attempt / "judge_prompt.txt"
                    write_text(prompt_file, bound_rubric["judge_prompt"])
                    frozen_rubric = attempt / "motion_rubric.json"
                    write_json(frozen_rubric, bound_rubric)
                    add_evidence("rubric", frozen_rubric, "frozen_rubric")
                    request_file = attempt / "judge_request.json"
                    write_json(request_file, {"schema_version": "motion_judge_request_v1",
                                              "context": judge_context(task), "rubric": bound_rubric,
                                              "available_axes": available, "evidence": evidence,
                                              "target_shape": skeleton, "score_range": [1, 5]})
                    judgment = external_call(config.get("judge", {}), config_dir=config_path.parent,
                                             request_file=request_file, response_file=attempt / "judge_result.json",
                                             workspace=attempt, log_file=attempt / "judge.log", prompt_file=prompt_file)
                    axes.update(validate_judgment(judgment, available, evidence))
                for item in evidence.values():
                    if sha256(Path(item["path"])) != item["sha256"]:
                        raise ValueError("Evaluation evidence changed during judging")
                if sha256(meta_file) != row["meta_sha256"] or sha256(config_path) != row["config_sha256"]:
                    raise ValueError("Metadata or runtime changed during evaluation")
                if sha256(Path(bound_rubric["path"])) != bound_rubric["sha256"]:
                    raise ValueError("Frozen motion rubric changed during evaluation")
                count = sum(v["status"] == "SCORED" for v in axes.values())
                row.update(axes=axes, status="SCORED" if count == 3 else "PARTIAL" if count else "EVIDENCE_MISSING")
    except Exception as exc:
        row.update(status="ERROR", error=f"{type(exc).__name__}: {exc}",
                   axes=missing_axes("Evaluation failed; see error", "ERROR"))
    row["evidence"] = evidence
    if not preflight:
        atomic_json(attempt / "metrics.json", row)
        previous = eval_dir / "metrics.json"
        if previous.is_file():
            try:
                history = read_object(previous)
            except (ValueError, TypeError):
                history = {"status": "CORRUPT", "raw_metrics": previous.read_text(encoding="utf-8")}
            atomic_json(eval_dir / "history" / f"{uuid.uuid4().hex[:12]}.json", history)
        atomic_json(previous, row)
    return row


def manifest_groups(paths: list[Path], project_root: Path, tasks: list[dict[str, Any]],
                    models: list[str]) -> dict[str, dict[str, Any]]:
    known = {(t["game_id"], t["task_id"]): t for t in tasks}
    groups: dict[str, dict[str, Any]] = {}
    for manifest in paths:
        for number, raw in enumerate(manifest.read_text(encoding="utf-8").splitlines(), 1):
            if not raw.strip() or raw.lstrip().startswith("//"):
                continue
            try:
                value = json.loads(raw)
                key = (identifier(value["game_id"]), identifier(value["task_id"]))
                if key not in known:
                    continue
                directory = resolve_path(value["output_dir"], project_root)
                directory.relative_to(project_root)
                if directory.parts[-3:] != (key[0], "motion", key[1]):
                    raise ValueError("Manifest output_dir must end with game_id/motion/task_id")
                root = directory.parents[2]
                group = identifier(root.name)
                backend = identifier(value["backend_id"])
                if models and group not in models and backend not in models:
                    continue
                item = groups.setdefault(group, {"root": root, "backend_id": backend, "records": {}})
                if item["root"] != root or item["backend_id"] != backend:
                    raise ValueError(f"Conflicting model group: {group}")
                if key in item["records"]:
                    raise ValueError(f"Duplicate manifest output: {group}/{key[0]}/{key[1]}")
                if value.get("meta_path") and resolve_path(value["meta_path"], project_root) != directory / "meta.json":
                    raise ValueError("Manifest meta_path differs from output_dir/meta.json")
                item["records"][key] = value
            except (ValueError, KeyError, TypeError) as exc:
                raise ValueError(f"{manifest}:{number}: {exc}") from exc
    if not groups:
        raise ValueError("No matching humanoid model outputs in manifests")
    unmatched = set(models) - set(groups) - {v["backend_id"] for v in groups.values()}
    if unmatched:
        raise ValueError(f"Unknown model filters: {sorted(unmatched)}")
    return groups


def pending_row(task: dict[str, Any], status: str = "PENDING") -> dict[str, Any]:
    return {"game_id": task["game_id"], "task_id": task["task_id"], "status": status,
            "axes": missing_axes("Not evaluated with the current inputs", status)}


def successful(row: dict[str, Any], *, preflight: bool = False) -> bool:
    if preflight:
        return row["status"] == "READY"
    return (row["status"] in {"SCORED", "PARTIAL"} and bool(row.get("available_axes"))
            and all(row["axes"][axis]["status"] == "SCORED" for axis in row["available_axes"]))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True, help="External JSON runtime config")
    parser.add_argument("--tasks", type=Path, default=BENCH_ROOT / "test_data/test_samples/motion_gen_collect.jsonl")
    parser.add_argument("--output-root", type=Path, default=BENCH_ROOT / "test_data/outputs",
                        help="Legacy generation root; manifest paths are project-relative")
    parser.add_argument("--manifest", type=Path, action="append", default=[],
                        help="Repeatable combined/model manifest; only humanoid tasks are evaluated")
    parser.add_argument("--model", action="append", default=[],
                        help="Manifest model directory name or backend_id; repeat to select multiple")
    parser.add_argument("--project-root", type=Path, default=BENCH_ROOT)
    parser.add_argument("--eval-root", type=Path, help="Separate evaluation root; recommended for manifests")
    parser.add_argument("--path-map", nargs=2, action="append", default=[], metavar=("OLD_ROOT", "NEW_ROOT"))
    parser.add_argument("--run-id", default="motion_agent_v1")
    parser.add_argument("--game-id")
    parser.add_argument("--task-id")
    parser.add_argument("--preflight", action="store_true", help="Read-only checks; no external calls or output files")
    parser.add_argument("--force", action="store_true", help="Re-evaluate instead of reusing valid scored results")
    parser.add_argument("--require-retarget", action="store_true", help="Require all three axes, including retarget evidence")
    args = parser.parse_args(argv)
    try:
        run_id = identifier(args.run_id)
        tasks = [t for t in selected_tasks(args.tasks) if t.get("task_type") == "humanoid"]
        if not tasks:
            raise ValueError("No humanoid tasks")
        if args.model and not args.manifest:
            raise ValueError("--model requires --manifest")
        project_root = args.project_root.resolve()
        path_maps = []
        for old, new in args.path_map:
            if not Path(old).is_absolute() or not Path(new).is_absolute():
                raise ValueError("--path-map requires absolute roots")
            path_maps.append((Path(old), Path(new).resolve()))
        groups = manifest_groups(args.manifest, project_root, tasks, args.model) if args.manifest else {
            run_id: {"root": args.output_root.resolve(), "records": {}}}
        separate = bool(args.manifest or args.eval_root)
        eval_root = (args.eval_root or BENCH_ROOT / "test_data/outputs/eval_result/asset_eval/motion").resolve() / run_id
        jobs = []
        for group, info in sorted(groups.items()):
            for task in tasks:
                key = (task["game_id"], task["task_id"])
                if args.manifest:
                    artifact_dir = info["root"] / key[0] / "motion" / key[1]
                    eval_dir = eval_root / group / key[0] / "motion" / key[1]
                else:
                    run_root = info["root"] / key[0] / run_id
                    artifact_dir = run_root / "assets/motion" / key[1]
                    eval_dir = (eval_root / key[0] / "motion" / key[1] if separate
                                else run_root / "eval/motion" / key[1])
                jobs.append({"group": group, "task": task, "artifact_dir": artifact_dir,
                             "eval_dir": eval_dir, "record": info["records"].get(key)})
        selected = [j for j in jobs if (args.game_id is None or j["task"]["game_id"] == args.game_id)
                    and (args.task_id is None or j["task"]["task_id"] == args.task_id)]
        if not selected:
            raise ValueError("No matching humanoid tasks")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))

    def measure(job: dict[str, Any], *, preflight: bool) -> dict[str, Any]:
        record = job["record"]
        expected = record.get("motion_sha256", "") if record else None
        row = evaluate(job["task"], artifact_dir=job["artifact_dir"], eval_dir=job["eval_dir"],
                       config_path=args.config.resolve(), project_root=project_root if args.manifest else None,
                       path_maps=path_maps, preflight=preflight, resume=not args.force,
                       require_retarget=args.require_retarget, expected_motion_sha256=expected)
        return {**row, "model": job["group"]}

    checks = {id(job): measure(job, preflight=True) for job in jobs}
    rows = [checks[id(job)] for job in selected]
    if args.preflight or any(row["status"] == "ERROR" for row in rows):
        for row in rows:
            print(json.dumps(row, ensure_ascii=False))
        print(json.dumps({"mode": "preflight", **summarize(rows)}, ensure_ascii=False))
        return int(any(not successful(row, preflight=True) for row in rows))

    lock_root = eval_root if separate else args.output_root.resolve() / ".motion_eval_locks" / run_id
    try:
        with evaluation_lock(lock_root):
            current = {}
            for job in selected:
                row = measure(job, preflight=False)
                current[id(job)] = row
                print(json.dumps({"model": row["model"], "game_id": row["game_id"],
                                  "task_id": row["task_id"], "status": row["status"],
                                  "cached": row.get("cached", False)}, ensure_ascii=False))
            merged = []
            for job in jobs:
                row = current.get(id(job))
                if row is None:
                    row = pending_row(job["task"])
                    path = job["eval_dir"] / "metrics.json"
                    if path.is_file():
                        try:
                            previous = read_object(path)
                            check = checks[id(job)]
                            if (previous.get("game_id"), previous.get("task_id")) == (
                                    job["task"]["game_id"], job["task"]["task_id"]):
                                if (check["status"] == "READY" and check.get("input_fingerprint")
                                        and previous.get("input_fingerprint") == check["input_fingerprint"]):
                                    if previous["status"] in {"SCORED", "PARTIAL"}:
                                        row = cached_result(path, check["input_fingerprint"], check["available_axes"])
                                        if row is None:
                                            row = pending_row(job["task"], "STALE")
                                    else:
                                        row = previous
                                else:
                                    row = pending_row(job["task"], "STALE")
                        except (OSError, ValueError, TypeError):
                            row = pending_row(job["task"], "STALE")
                merged.append({**row, "model": job["group"]})
            for group in groups:
                group_rows = [r for r in merged if r["model"] == group]
                group_root = eval_root / group if args.manifest else eval_root
                if separate:
                    atomic_json(group_root / "motion_summary.json", {"model": group, **summarize(group_rows)})
                for game in {r["game_id"] for r in group_rows}:
                    summary_file = (group_root / game / "motion_summary.json" if separate else
                                    args.output_root.resolve() / game / run_id / "eval/motion_summary.json")
                    atomic_json(summary_file, {"model": group, **summarize([r for r in group_rows if r["game_id"] == game])})
            rows = list(current.values())
    except (OSError, ValueError) as exc:
        print(f"Evaluation failed: {exc}", file=sys.stderr)
        return 1
    return int(any(not successful(row) for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
