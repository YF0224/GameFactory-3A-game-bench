"""Read-only asset probing; unavailable tools are reported explicitly."""
from __future__ import annotations

import json
import math
import struct
import subprocess
from pathlib import Path
from typing import Any

def _parse_bvh(path: Path) -> dict[str, Any] | None:
    """Parse BVH skeleton + motion frames (hierarchy, channels, per-frame values)."""
    text = path.read_text(encoding="utf-8", errors="replace")
    if "HIERARCHY" not in text or "MOTION" not in text:
        return None
    joints: list[dict[str, Any]] = []
    stack: list[int] = []
    in_motion = False
    end_site_depth = 0  # inside an End Site block: OFFSETs are not joint offsets
    frame_time = None
    frames = 0
    rows: list[list[float]] = []
    channels_total = 0
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if not in_motion:
            if end_site_depth:
                if line == "{":
                    end_site_depth += 1
                elif line == "}":
                    end_site_depth -= 1
                continue  # End Site OFFSETs belong to no joint
            if line.startswith("End Site"):
                end_site_depth = 1
                continue
            if line.upper().startswith("ROOT ") or line.startswith("ROOT "):
                joints.append({"name": line.split()[1], "parent": stack[-1] if stack else None,
                               "offset": [0.0, 0.0, 0.0], "channels": [],
                               "is_root": not stack})
            elif line.startswith("JOINT "):
                joints.append({"name": line.split()[1], "parent": stack[-1] if stack else None,
                               "offset": [0.0, 0.0, 0.0], "channels": [],
                               "is_root": False})
            elif line == "{":
                if joints:
                    stack.append(len(joints) - 1)
            elif line == "}":
                if stack:
                    stack.pop()
            elif line.upper().startswith("OFFSET"):
                if joints:
                    joints[-1]["offset"] = [float(x) for x in line.split()[1:4]]
            elif line.upper().startswith("CHANNELS"):
                parts = line.split()
                channels = parts[2:2 + int(parts[1])]
                if joints:
                    joints[-1]["channels"] = channels
                    channels_total += len(channels)
            elif line.upper() == "MOTION":
                in_motion = True
        else:
            if line.lower().startswith("frames:"):
                frames = int(line.split(":")[1])
            elif line.lower().startswith("frame time:"):
                frame_time = float(line.split(":")[1])
            elif line and (line[0].isdigit() or line[0] == "-"):
                try:
                    rows.append([float(x) for x in line.split()])
                except ValueError:
                    continue
    if not joints or not rows:
        return None
    return {"joints": joints, "frames": frames or len(rows),
            "frame_time_s": frame_time, "rows": rows,
            "channels_total": channels_total}


def _axis_rotation(axis: str, degrees: float) -> list[float]:
    """A 3x3 row-major rotation matrix for one BVH axis rotation."""
    radians = math.radians(degrees)
    c, s = math.cos(radians), math.sin(radians)
    if axis == "Xrotation":
        return [1.0, 0.0, 0.0, 0.0, c, -s, 0.0, s, c]
    if axis == "Yrotation":
        return [c, 0.0, s, 0.0, 1.0, 0.0, -s, 0.0, c]
    return [c, -s, 0.0, s, c, 0.0, 0.0, 0.0, 1.0]


def _matmul(a: list[float], b: list[float]) -> list[float]:
    return [sum(a[row * 3 + k] * b[k * 3 + col] for k in range(3))
            for row in range(3) for col in range(3)]


def _matvec(m: list[float], v: tuple[float, float, float]) -> tuple[float, float, float]:
    return (m[0] * v[0] + m[3] * v[1] + m[6] * v[2],
            m[1] * v[0] + m[4] * v[1] + m[7] * v[2],
            m[2] * v[0] + m[5] * v[1] + m[8] * v[2])


def _bvh_fk(parsed: dict[str, Any], max_frames: int | None = None) -> list[dict[str, Any]]:
    """Forward kinematics over the parsed motion: world joint positions per frame."""
    joints = parsed["joints"]
    rows = parsed["rows"]
    identity = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
    sampled = rows if max_frames is None else rows[:max_frames]
    frames: list[dict[str, Any]] = []
    for frame_index, row in enumerate(sampled):
        cursor = 0
        positions: dict[str, tuple[float, float, float]] = {}
        rotations: dict[int, list[float]] = {}
        for index, joint in enumerate(joints):
            channels = joint["channels"]
            values = row[cursor:cursor + len(channels)]
            cursor += len(channels)
            local_rotation = list(identity)
            translation = [0.0, 0.0, 0.0]
            consumed = 0
            for channel in channels:
                if consumed >= len(values):
                    break
                value = values[consumed]
                consumed += 1
                if channel == "Xposition":
                    translation[0] = value
                elif channel == "Yposition":
                    translation[1] = value
                elif channel == "Zposition":
                    translation[2] = value
                else:
                    local_rotation = _matmul(local_rotation,
                                             _axis_rotation(channel, value))
            if joint["is_root"]:
                world_rotation = local_rotation
                world_position = tuple(translation)
            else:
                parent = joint["parent"]
                parent_rotation = rotations.get(parent, identity)
                parent_position = positions.get(joints[parent]["name"], (0.0, 0.0, 0.0))
                world_rotation = _matmul(parent_rotation, local_rotation)
                offset_world = _matvec(parent_rotation, tuple(joint["offset"]))
                world_position = (parent_position[0] + offset_world[0],
                                  parent_position[1] + offset_world[1],
                                  parent_position[2] + offset_world[2])
            rotations[index] = world_rotation
            positions[joint["name"]] = world_position
        frames.append({"t_s": frame_index * (parsed["frame_time_s"] or 0.0),
                       "positions": positions})
    return frames


def _motion_contact_facts(frames: list[dict[str, Any]], joint_names: list[str],
                           frame_time_s: float | None) -> dict[str, Any]:
    """Contact windows, foot-slide and penetration over the FK'd trajectory."""
    foot_names = [name for name in joint_names
                  if any(k in name.lower() for k in ("foot", "ankle", "toe"))]
    if not frames:
        return {"contact_windows": [], "foot_slide_frames": 0,
                "max_foot_slide_per_frame": None, "penetration_frames": 0}
    all_y = [position[1] for frame in frames
             for position in frame["positions"].values()]
    height_span = (max(all_y) - min(all_y)) if all_y else 0.0
    contact_height = height_span * 0.05
    # the floor is the lowest foot observation over the whole clip
    foot_y = [frame["positions"][name][1]
              for frame in frames for name in foot_names
              if name in frame["positions"]]
    floor = min(foot_y) if foot_y else (min(all_y) if all_y else 0.0)

    contact_windows: list[dict[str, Any]] = []
    slide_frames = 0
    max_slide = 0.0
    penetration_frames = 0
    for name in foot_names:
        window_start: int | None = None
        previous: tuple[float, float, float] | None = None
        for index, frame in enumerate(frames):
            position = frame["positions"].get(name)
            if position is None:
                continue
            in_contact = position[1] <= floor + contact_height
            if in_contact:
                if window_start is None:
                    window_start = index
                if previous is not None:
                    horizontal = ((position[0] - previous[0]) ** 2
                                  + (position[2] - previous[2]) ** 2) ** 0.5
                    max_slide = max(max_slide, horizontal)
                    if horizontal > height_span * 0.02 + 1e-6:
                        slide_frames += 1
            elif window_start is not None:
                contact_windows.append({"joint": name,
                                        "start_frame": window_start,
                                        "end_frame": index - 1,
                                        "start_t_s": window_start * (frame_time_s or 0.0),
                                        "end_t_s": (index - 1) * (frame_time_s or 0.0)})
                window_start = None
            previous = position
        if window_start is not None:
            contact_windows.append({"joint": name, "start_frame": window_start,
                                    "end_frame": len(frames) - 1,
                                    "start_t_s": window_start * (frame_time_s or 0.0),
                                    "end_t_s": (len(frames) - 1) * (frame_time_s or 0.0)})
    non_foot = [name for name in joint_names if name not in foot_names]
    for index, frame in enumerate(frames):
        for name in non_foot:
            position = frame["positions"].get(name)
            if position is not None and position[1] < floor - contact_height:
                penetration_frames += 1
                break
    return {"contact_windows": contact_windows[:40],
            "contact_window_count": len(contact_windows),
            "foot_slide_frames": slide_frames,
            "max_foot_slide_per_frame": round(max_slide, 6) if max_slide else 0.0,
            "penetration_frames": penetration_frames,
            "floor_y": floor,
            "contact_height_threshold": contact_height}


def probe_bvh(path: str | Path, *, preview_dir: str | Path | None = None,
              preview_renderer=None, **_: Any) -> dict[str, Any]:
    """Motion probe for BVH: skeleton, FK'd trajectory, contact/slide/penetration.

    Real forward kinematics over the parsed channel values (no configured-rig
    assumption): per-frame world joint positions, contact windows for the
    foot joints, foot-slide frames while a foot is in contact, penetration
    frames for non-foot joints below the observed floor. Optional previews
    require a caller-supplied ``preview_renderer`` operating on FK frames;
    this measurement layer does not choose a rendering runtime.
    """
    path = Path(path)
    if not path.is_file():
        return {"delivered": False, "decode_error": "file not found"}
    parsed = _parse_bvh(path)
    if parsed is None:
        return {"delivered": False, "decode_error": "not a BVH motion file"}
    joints = parsed["joints"]
    joint_names = [joint["name"] for joint in joints]
    rows = parsed["rows"]
    if rows and any(len(row) < parsed["channels_total"] for row in rows[:3]):
        return {"delivered": False,
                "decode_error": f"motion rows carry fewer values than the "
                               f"{parsed['channels_total']} declared channels"}
    frames = _bvh_fk(parsed)
    root_name = next((joint["name"] for joint in joints if joint["is_root"]), None)
    root_x = [frame["positions"][root_name][0] for frame in frames
              if root_name and root_name in frame["positions"]]
    root_y = [frame["positions"][root_name][1] for frame in frames
              if root_name and root_name in frame["positions"]]
    root_z = [frame["positions"][root_name][2] for frame in frames
              if root_name and root_name in frame["positions"]]
    facts = _motion_contact_facts(frames, joint_names, parsed["frame_time_s"])

    result: dict[str, Any] = {
        "delivered": True, "kind_specific": "motion",
        "joints": len(joints), "joint_names": joint_names[:40],
        "foot_joint_count": len([n for n in joint_names
                                  if any(k in n.lower()
                                         for k in ("foot", "ankle", "toe"))]),
        "frames": parsed["frames"], "frame_time_s": parsed["frame_time_s"],
        "duration_s": parsed["frames"] * parsed["frame_time_s"]
                      if parsed["frame_time_s"] else None,
        "root_height_min": min(root_y) if root_y else None,
        "root_height_max": max(root_y) if root_y else None,
        "root_travel": ((max(root_x) - min(root_x), max(root_z) - min(root_z))
                        if root_x and root_z else None),
        # FK-derived evidence (real trajectory analysis, not root-only)
        **facts,
        "fk": "full forward kinematics over the declared channel values",
    }
    if preview_dir is not None:
        if preview_renderer is None:
            raise ValueError('BVH preview requires an explicit preview_renderer')

        joint_paths: list[tuple[str, ...]] = []
        for index, joint in enumerate(joints):
            if joint["parent"] is None:
                continue
            chain = [joint["name"]]
            parent = joint["parent"]
            while parent is not None:
                chain.append(joints[parent]["name"])
                parent = joints[parent]["parent"]
            joint_paths.append(tuple(reversed(chain)))
        result["preview"] = preview_renderer(
            frames, preview_dir, joint_paths=joint_paths)
    return result
