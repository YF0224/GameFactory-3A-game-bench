"""File contracts for motion planning, external backends and three-axis evaluation."""
from __future__ import annotations

import json
import math
import re
import subprocess
from pathlib import Path
from typing import Any

import hashlib
from datetime import datetime, timezone

BENCH_ROOT = Path(__file__).resolve().parents[4]


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_json(path: Path, value: Any) -> None:
    write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")
AXES = ("requirement_match", "game_match", "aesthetic_plausibility")


def read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def identifier(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value):
        raise ValueError(f"Invalid identifier: {value!r}")
    return value


def selected_tasks(path: Path, game_id: str | None = None,
                   task_id: str | None = None) -> list[dict[str, Any]]:
    rows = []
    seen = set()
    for line_number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("//"):
            continue
        try:
            task = json.loads(raw)
            if not isinstance(task, dict):
                raise ValueError("Task must be an object")
            key = (identifier(task.get("game_id")), identifier(task.get("task_id")))
            if key in seen:
                raise ValueError(f"Duplicate task: {key}")
            seen.add(key)
            if (game_id is None or key[0] == game_id) and (task_id is None or key[1] == task_id):
                rows.append(task)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"{path}:{line_number}: {exc}") from exc
    if not rows:
        raise ValueError("No matching motion tasks")
    return rows


def context_for(task: dict[str, Any], cases_root: Path) -> dict[str, Any]:
    case = cases_root / identifier(task["game_id"])
    paths = [case / "general_requirement.txt", case / "motion" / "requirement.txt"]
    if not paths[0].is_file():
        raise FileNotFoundError(f"Missing game context: {paths[0]}")
    documents = []
    for path in paths:
        if path.is_file():
            documents.append({"path": str(path.resolve()), "sha256": sha256(path),
                              "text": path.read_text(encoding="utf-8")})
    related = []
    for kind, filename in (("3D_object", "object_tasks.jsonl"), ("tpose", "tpose_tasks.jsonl")):
        path = case / kind / filename
        if path.is_file():
            for raw in path.read_text(encoding="utf-8").splitlines():
                if not raw.strip() or raw.lstrip().startswith("//"):
                    continue
                row = json.loads(raw)
                if not isinstance(row, dict):
                    raise ValueError(f"Expected task object in {path}")
                mesh_path = str(task.get("target_mesh_path", ""))
                asset_id = str(row.get("task_id", ""))
                if ((asset_id and f"/{asset_id}/" in mesh_path)
                        or (task.get("character") and row.get("character") == task["character"])
                        or (task.get("character") and row.get("asset_name") == task["character"])
                        or (task.get("source_asset") and row.get("asset_name") == task["source_asset"])):
                    related.append({"source": str(path.resolve()), "sha256": sha256(path), "task": row})
    return {"task": task, "documents": documents, "related_assets": related}


def resolve_path(value: str, base: Path) -> Path:
    path = Path(value).expanduser()
    return (path if path.is_absolute() else base / path).resolve()


def nonempty_file(value: Any, base: Path, *, confined: bool = False) -> Path:
    if not isinstance(value, str) or not value:
        raise ValueError("Expected artifact path")
    path = resolve_path(value, base)
    if confined and base.resolve() not in path.parents:
        raise ValueError(f"Artifact must be inside {base}: {path}")
    if not path.is_file() or path.stat().st_size == 0:
        raise FileNotFoundError(f"Missing or empty artifact: {path}")
    return path


def external_call(component: dict[str, Any], *, config_dir: Path, request_file: Path,
                  response_file: Path, workspace: Path, log_file: Path,
                  prompt_file: Path | None = None) -> dict[str, Any]:
    argv = component.get("argv")
    if not isinstance(argv, list) or not argv or not all(isinstance(s, str) for s in argv):
        raise ValueError("External component requires argv: [executable, ...]")
    if response_file.exists():
        raise FileExistsError(f"Refusing stale response: {response_file}")
    timeout = component.get("timeout_sec", 600)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout_sec must be a positive finite number")
    values = {"request_file": request_file, "response_file": response_file,
              "workspace": workspace, "prompt_file": prompt_file or ""}
    command = list(argv)
    for index, argument in enumerate(command):
        for name, value in values.items():
            argument = argument.replace("{" + name + "}", str(value))
        command[index] = argument
    cwd = resolve_path(component.get("cwd", "."), config_dir)
    log_file.parent.mkdir(parents=True, exist_ok=True)
    workspace.mkdir(parents=True, exist_ok=True)
    with log_file.open("w", encoding="utf-8") as log:
        subprocess.run(command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                       timeout=timeout, check=True)
    return read_object(response_file)


def validate_plan(plan: dict[str, Any], context: dict[str, Any], backends: dict[str, Any]) -> None:
    task = context["task"]
    if plan.get("task_id") != task["task_id"]:
        raise ValueError("Plan task_id mismatch")
    backend = backends.get(plan.get("backend_id"))
    if not isinstance(backend, dict) or task["task_type"] not in backend.get("task_types", []):
        raise ValueError("Backend does not support this task type")
    if plan.get("representation") != backend.get("representation"):
        raise ValueError("Plan representation must match backend capability")
    for key in ("motion_prompt", "game_adaptation"):
        if not isinstance(plan.get(key), str) or not plan[key].strip():
            raise ValueError(f"Plan requires {key}")
    for key in ("action_phases", "acceptance_checks"):
        if not isinstance(plan.get(key), list) or not plan[key] or not all(
                isinstance(s, str) and s.strip() for s in plan[key]):
            raise ValueError(f"Plan requires a nonempty string list: {key}")
    allowed = {"task_id", "backend_id", "representation", "motion_prompt", "game_adaptation",
               "action_phases", "acceptance_checks"}
    if set(plan) - allowed:
        raise ValueError(f"Unexpected plan fields: {sorted(set(plan) - allowed)}")


def validate_artifact(value: dict[str, Any], workspace: Path) -> dict[str, Any]:
    result = dict(value)
    motion = nonempty_file(value.get("motion_path"), workspace, confined=True)
    result["motion_path"] = str(motion)
    result["motion_sha256"] = sha256(motion)
    previews = value.get("preview_paths", [])
    if not isinstance(previews, list):
        raise ValueError("preview_paths must be a list")
    result["preview_paths"] = [str(nonempty_file(p, workspace, confined=True)) for p in previews]
    for key in ("fps", "frame_count"):
        number = value.get(key)
        if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
            raise ValueError(f"Artifact requires positive integer {key}")
    if not isinstance(value.get("representation"), str) or not value["representation"].strip():
        raise ValueError("Artifact requires representation")
    return result


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    means = {}
    for row in rows:
        status = row["status"]
        counts[status] = counts.get(status, 0) + 1
    for axis in AXES:
        scores = [r["axes"][axis]["score"] for r in rows
                  if r.get("axes", {}).get(axis, {}).get("status") == "SCORED"]
        means[axis] = {"mean": sum(scores) / len(scores) if scores else None,
                       "scored_count": len(scores), "task_count": len(rows)}
    return {"created_at": now(), "task_count": len(rows), "status_counts": counts,
            "axes": means, "results": rows}
