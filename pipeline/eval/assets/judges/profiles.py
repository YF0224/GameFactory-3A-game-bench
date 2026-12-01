"""Compatibility shim for pipeline.game_eval.judge_profiles."""
from __future__ import annotations
import base64
import os
import re
import struct
import zlib
from pathlib import Path
from typing import Any, MutableMapping


def _red_png() -> str:
    """Generate a 64x64 red PNG without optional imaging dependencies."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff))
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress((b"\0" + b"\xff\0\0" * 64) * 64))
           + chunk(b"IEND", b""))
    return base64.b64encode(png).decode("ascii")


def load_dashscope_key_file(
    path: "Path | None" = None,
    env: "MutableMapping[str, str] | None" = None,
) -> bool:
    """Read a plain key or DASHSCOPE_API_KEY=key without evaluating file text.

    Existing explicit keys win. Never include file contents in an exception.
    """
    env = os.environ if env is None else env
    if env.get("DASHSCOPE_API_KEY") or env.get("A3GAME_VLM_API_KEY"):
        return False
    if path is None:
        return False
    path = Path(path)
    if not path.is_file():
        return False
    text = path.read_text(encoding="utf-8-sig").strip()
    match = re.fullmatch(
        r"(?:DASHSCOPE_API_KEY\s*=\s*)?[\"']?(sk-[A-Za-z0-9_.-]+)[\"']?", text
    )
    if not match:
        raise ValueError("DashScope key file must contain exactly one key; contents withheld")
    env["DASHSCOPE_API_KEY"] = match.group(1)
    return True
