# pipeline/eval/repair — Evaluation recovery scripts

This directory contains two kinds of scripts:

1. **Existing recovery scripts** for common Godot, Three.js, Unity, and UE5 toolchain failures.
2. **New scripts authored by agents during evaluation**: when a `HARNESS_ERROR` or toolchain failure occurs, the agent diagnoses the root cause, writes a script here, and registers it in `REGISTRY` for reuse on subsequent matching failures.

## Adding a recovery script

**Filename**: `<engine>_<scenario>_recovery.py`, for example,
`ue5_missing_plugin_recovery.py` or `unity_shader_compile_recovery.py`.

**Registration**: add an entry to the `REGISTRY` dictionary in `__init__.py`:

```python
'ue5_missing_plugin': ('ue5_missing_plugin_recovery', 'ue5_missing_plugin_recovery.py'),
```

**Required exports**:

```python
DESCRIPTION: str          # One sentence describing the fix and when it applies.
ENGINES: list[str]        # ["ue5"] / ["unity3d"] / ["godot"] / ["three_js"] / ["*"]
ERROR_PATTERNS: list[str] # Error keywords used for automatic matching.

def apply(out: Path, **kwargs) -> dict:
    """Apply the repair.

    Return {"ok": bool, "action": str, "detail": str}.
    ok=True means the repair succeeded and the operation can be retried;
    ok=False means manual intervention is required.
    """
    ...
```

**Constraints**:

- Repair only the toolchain: startup, compilation, adapters, recording, transport, and cleanup.
- Preserve rubrics, judge semantics, score calculations, and evidence sufficiency rules.
- Preserve original authored source and assets.
- Record the root cause, modified files, and SHA hashes before and after changes.

## Dual-client scripts

`dual_client*.py` and `independent_ue_pair.py` support evaluation scenarios requiring
two independent clients to run simultaneously. See `agent_skills/eval_repair/SKILL.md`
for usage.

## Inspecting the registry

```python
from pipeline.eval.repair import modules, describe
print(describe())   # List all scripts and their descriptions.
```
