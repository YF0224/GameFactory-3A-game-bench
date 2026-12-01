"""Shared evidence-protocol utilities: path checking, serialisation, hashing.

Extracted from the pilot protocol for use by sparse-evidence modules.
Never rewrites frozen rubrics or scoring definitions.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

COLUMNS = ["Story Completeness", "Mechanic Completeness", "Asset Reservation", "Reference Consistency", "White-box Quality", "Gameness", "Playability", "Code Quality"]


def dump(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_lines(path: Path) -> list:
    if not path.is_file():
        return []
    rows = []
    for number, text in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not text.strip():
            continue
        try:
            rows.append(json.loads(text))
        except json.JSONDecodeError as exc:
            raise ValueError(
                f'invalid JSONL at {path}:{number}: {exc}; raw bytes preserved'
            ) from exc
    return rows


def checked_path(root: Path, relative: str) -> Path:
    p = (root / relative).resolve()
    if Path(relative).is_absolute() or not p.is_relative_to(root.resolve()) or not p.is_file():
        raise ValueError(f"invalid evidence path: {relative}")
    return p


def _valid_timestamp(value) -> bool:
    return (type(value) in (int, float) and value >= 0
            and (not isinstance(value, float) or math.isfinite(value)))
