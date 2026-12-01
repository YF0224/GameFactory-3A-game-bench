---
name: eval-repair
description: "Diagnose harness and engine failures across plan, record, evidence, and judge; register recovery modules under pipeline/eval/repair without changing scoring semantics or original deliveries."
---

# Automatic evaluation recovery

Use this skill when supervising evaluation or investigating HARNESS_ERROR, tool failures, engine launch failures, recording timeouts, or truncated model transport.

## Resume from the last valid stage

The full sequence is:

```text
prepare → static_judge → plan → record → evidence → judge → score
```

Resume from valid artifacts instead of repeating completed work:

| Existing artifact | Next action |
|---|---|
| Valid score.json with complete=true | Skip the completed run |
| Valid verdicts_evidence_t*.json | Calculate scores |
| Valid record_result.json | Resume evidence collection and judging |
| Valid plan.json | Resume recording |
| delivery.json | Begin preparation |

Run either stage through the shared entry point:

```bash
python scripts/eval/evaluate.py --stage 1 --run-dir <delivery_dir> --planner gpt-6.1-sol --judge gpt-6.1-sol
python scripts/eval/evaluate.py --stage 3 --run-dir <delivery_dir> --planner gpt-6.1-sol --judge gpt-6.1-sol
```

When supervising long runs, check progress and disk space every thirty minutes:

```bash
python scripts/eval/reports/run_status.py --model sol
df -h /
```

For a game stalled for over forty minutes, inspect whether the latest model_calls/*/events.jsonl is growing. Continued growth can indicate an active model call; no growth requires investigation using the classification below.

## Classify the earliest failure

Read status.json and its error field. Locate the first failure rather than treating downstream symptoms.

| Symptom | Category | Action |
|---|---|---|
| HARNESS_ERROR, busy capture slot, invalid plan schema, model timeout | Harness failure | Add bounded recovery |
| UE C++ errors, missing plugins or modules | Project admission failure | Apply permitted compatibility repair |
| Unity CS errors, missing packages, unreadable scenes | Project admission failure | Apply permitted compatibility repair |
| Gameplay crash, player death, low score, incorrect mechanics | Product behavior | Preserve and score the observed behavior |

When uncertain, investigate the harness first without modifying author code.

## Add a recovery module

Create pipeline/eval/repair/<engine>_<scenario>_recovery.py:

```python
from pathlib import Path

DESCRIPTION = "One-line explanation and applicability conditions"
ENGINES = ["ue5"]  # unity3d, godot, three_js, or *
ERROR_PATTERNS = ["matching error fragment"]

def apply(out: Path, **kwargs) -> dict:
    """Return {ok: bool, action: str, detail: str}.

    ok=True permits retry; ok=False requires further intervention.
    """
    ...
```

Register the module in pipeline/eval/repair/__init__.py REGISTRY under the nearest relevant category:

```python
'<engine>_<scenario>_recovery': (
    'stage1',
    'One-line English description of the repair'
),
```

The key is the filename without .py. The first tuple item is 'stage1'. modules() also discovers unregistered Python modules; registration controls priority and supplies describe() text. Registered modules are tried before unregistered modules.

Verify registration:

```bash
PYTHONPATH=$(pwd) python3 -c "
from pipeline.eval.repair import modules
import importlib
key = '<your_module_name>'
assert key in modules(), f'module not found: {key}'
mod = importlib.import_module(f'pipeline.eval.repair.{key}')
assert hasattr(mod, 'ERROR_PATTERNS') and hasattr(mod, 'apply')
print('registered OK, patterns:', mod.ERROR_PATTERNS)
"
```

The next _try_repair attempt loads the registered module.

### Permitted harness repairs

- Engine launch, connections, recording plugin loading, port conflicts, and cleanup.
- Transport chunking, truncation handling, request envelopes, and schema parsing.
- Missing dependencies, equivalent engine API renames, compiler settings, and package manifest versions.
- Behavior-preserving compile compatibility: equivalent APIs, casts, const, and override.

For ModuleNotFoundError referring to pipeline.eval.whitebox engine modules, first locate the module in engine_adapters/<engine>/playtest/. Replace stale relative imports with the corresponding absolute adapter import. If absent, implement the required launch interface in that adapter directory, using neighboring modules as references. Do not put engine implementation modules in whitebox/. Whitebox owns evaluation orchestration, evidence, judging, and scoring; engine adapters own engine-specific behavior.

### Prohibited changes

- Gameplay, balancing, win/loss conditions, AI, levels, and UI text.
- Scenes, levels, prefabs, and authored resources.
- Deleting, commenting out, or replacing author code with empty implementations.
- Scoring semantics, rubrics, verdicts, or evidence sufficiency.
- Changing evaluation tools, adapters, or recording plugins (A3GamePlayable, GameFactory3A*).

## Project admission and compilation

Work only in the evaluation copy runtime/project. Keep the original delivery read-only.

Permitted compatibility targets include .uproject, *.Build.cs, Config/*.ini, Unity ProjectSettings/, Packages/manifest.json, and *.asmdef, together with missing includes/imports and equivalent API or type fixes.

Handle known engine-version mismatches deterministically before requesting model repair:

- UE 5.4 supports BuildSettingsVersion V1–V4. If CS0117 reports unsupported V5, V6, or V7, replace those settings in Source/*.Target.cs with the installed engine's supported equivalent (V4 for UE 5.4).
- Unity activeInputHandler: -1 is unset; use the required supported input backend, with 0 selecting legacy InputManager.
- If m_ActiveInputHandler and activeInputHandler coexist and binding is ambiguous, retain activeInputHandler: 1 for Input System and remove the obsolete duplicate field.
- For TestAttribute CS0246 errors from Assets/Tests/, declare com.unity.test-framework 1.1.33 in Packages/manifest.json; the historical recovery also permits removing non-gameplay test files. Never remove gameplay code.

Do not change gameplay, balancing, AI, levels, or assets; do not delete/comment author implementation, download resources, or manually alter Library/ or Intermediate/. If no permitted repair exists, record not_repairable with the reason.

## Two independent clients

Use pipeline/eval/repair/independent_ue_pair.py or dual_client_unity.py. Give each client its own project copy, admission, build, and recording. Reserve both recording channels with pair_slots() before concurrent launch. Both clients must pass; a harness failure on either client is unverified evidence, not a product failure. Check memory and GPU capacity; use serial execution when resources are insufficient.

## Resource limits

Check df -h / before launching an engine. Below 20 GiB free, report and stop engine launches. Always preserve 8 GiB. For multiple sessions, use A3GAME_EXCLUSIVE_ENGINE=1 A3GAME_GUI_SLOTS=1.

## Required follow-up

Resume the previously failed stage and reuse valid recordings. For every newly encountered failure category, whether repaired or not, append a section to references/fault-patterns.md immediately:

```markdown
### <Engine>: <failure description> (<date>, <verified/pending>)

- **Recognition**: trigger and error text.
- **Cause**: root cause.
- **Recovery**:
  1. First step.
  2. Second step.
- **Prohibited**: changes to avoid.
- **Validation**: real end-to-end verified / unit-tested, integration pending / unresolved.
```

If the category already exists, update it with new findings and the date. Commit the appended failure record to the current branch. If an existing category has new recovery findings, update that section and record the date.

## Blocked work

Save the root cause and last valid stage, then continue other actionable runs and revisit after the blocker is understood. Do not force progress when author delivery files are missing, recovery would change scoring or gameplay, required network/services are unavailable, or a required two-client connection is genuinely absent.

## Registry reference

```python
from pipeline.eval.repair import describe
print(describe())
```

Use the live registry for the current module count. Fault details are recorded in references/fault-patterns.md.
