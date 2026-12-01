# Stage 1 public generation prompt

This document mirrors stage1_whitebox.md and the delivery contract from gen/stage1.py.
Provide the complete framework and case inputs. Replace placeholders before use.
For a filled prompt without a model call, run:

    python scripts/eval/generate.py --stage 1 --models <model> --games <case> --manual

Read <RUN_ROOT>/.generation/manual/round_01_prompt.md. Stage 1 uses one round.

## Placeholder values

- {GAME_ID}: full game ID; {MODEL}: generation model alias.
- {CASE_ROOT}: test_data/eval_data/init_game/<GameID>.
- {FRAMEWORK_ROOT}: framework root.
- {SETTING_OVERVIEW}: <FRAMEWORK_ROOT>/agent_skills/setting_overview.md.
- {GENERAL_REQUIREMENT}: <CASE_ROOT>/general_requirement.txt.
- {ENGINE}: engine declared in the general requirement.
- {RUN_ROOT}: test_data/outputs/initial_game_gen/<model_dir>/<GameID>/<run_id>.
- {RUN_ID}: run directory name.
- {GENERATION_CONTROL_ROOT}: <RUN_ROOT>/.generation.
- {STAGE_WORKSPACE}, {PIPELINE_OUTPUT_ROOT}: <RUN_ROOT>/pipeline/<GameID>_whitebox.
- {MECHANIC_OUTPUT_ROOT}: <RUN_ROOT>/mechanic/<GameID>_whitebox.
- {UI_OUTPUT_ROOT}: <RUN_ROOT>/ui/<GameID>_whitebox.
- {EVAL_OUTPUT_ROOT}: <RUN_ROOT>/eval/whitebox/<GameID>_whitebox.

Append provider notes from scripts/eval/config/models.json to the first prompt,
as the automatic agent adapter does.

---

# GameFactory-3A Stage 1 — direct whitebox game generation

You are executing a GameFactory-3A game generation case. **Before any planning, code, or asset
generation, you must first read `{SETTING_OVERVIEW}` in full.** It is the overall entry point and
process specification for this project; you must route through it to the game_design, engine
context, code generation, and playtest/validation Skills.

## Case inputs

- Game case: `{GAME_ID}`
- Case directory: `{CASE_ROOT}`
- GameFactory-3A root: `{FRAMEWORK_ROOT}`
- Overall entry document: `{SETTING_OVERVIEW}`
- Game requirement: `{GENERAL_REQUIREMENT}`
- Target engine (must be cross-checked against the engine field in general_requirement.txt): `{ENGINE}`
- This run's root: `{RUN_ROOT}`
- Runner control plane (prompt/packet/log/attempt bookkeeping): `{GENERATION_CONTROL_ROOT}`
- Whitebox project task directory (Layer B/C and pipeline whitebox artifacts are written here): `{STAGE_WORKSPACE}`
- Layer B mechanic directory: `{MECHANIC_OUTPUT_ROOT}`
- Layer C UI directory: `{UI_OUTPUT_ROOT}`
- Layer pipeline directory: `{PIPELINE_OUTPUT_ROOT}`
- Layer eval directory: `{EVAL_OUTPUT_ROOT}`

Read the relevant `requirement.txt`, task JSONL, reference images, and target-engine documentation in
the case directory. Do not guess the game from the case title alone.

## Tasks for this stage

This is stage one: **generate only a direct-from-model whitebox game**. You must complete the
following and actually write it into the project, not merely return a design description:

1. Decompose the requirement following the planning process in `setting_overview.md`: story,
   chapters/flow, core loop, player input, state, win/loss conditions, UI, scenes, and asset
   dependencies;
2. Build a dependency-aware TODO and save the task plan;
3. Generate a runnable whitebox game using primitives, simple materials, placeholder feedback, and
   code. If the case supplies image input or bound reference images, you must actually look at the
   images; the whitebox should match the corresponding object's appearance as closely as possible,
   including subject type, silhouette, proportions, main color scheme, signature parts, and scene
   spatial relationships, and must not substitute an undifferentiated cube. Simplified textures and
   details are allowed, but the recognizable key features in the reference images must be retained;
4. Generate UI, scenes, mechanics, and the necessary playtest entry points;
5. Reserve stable asset IDs, node/Prefab/Actor slots, attachment points, and animation/audio/VFX
   event interfaces for all later real assets;
6. Build, launch, perform the main player actions and core-loop verification, and record evidence;
7. Check the run results against the Validate, play, and iterate requirements in
   `setting_overview.md`.

## Whitebox-stage restrictions

- Do not call 3D, Motion, Audio, Video/CG, or VFX generation models;
- Do not import stage-two real assets;
- You may use code, primitives, basic materials, and placeholder feedback to complete gameplay. When
  there is image input, "whitebox" does not mean the reference appearance may be ignored: you must
  approximate the image as closely as possible through composed geometry, adjusted proportions, and
  basic color schemes;
- Input images serve only as appearance reference and are not equivalent to importing stage-two real
  assets. Do not paste the image onto a flat plane to pass it off as an interactive 3D object. Pixel-
  level reproduction is not required, and the images must not change the frozen gameplay, collision
  dimensions, or numeric values in the requirement;

- Do not treat "the code was written" as playable; you must build, launch, and perform representative
  actions;
- This direct-generation stage does not run Agent repair; `max_repair_attempts = 0`.

## Output locations and Layer rules

Write the whitebox project, design contracts, plan, whitebox description, and verification evidence
to: `{STAGE_WORKSPACE}`. This is itself the `pipeline/<task_id>/` artifact directory defined by the
README, not a custom `pipeline/whitebox/` stage directory. Write the runner's prompt, packet, logs,
and other control files only to `{GENERATION_CONTROL_ROOT}`. The runnable project and actual game
artifacts must be written to the standard Layers:

- Layer B mechanic project: `{MECHANIC_OUTPUT_ROOT}` (that is, `mechanic/<task_id>/`);
- Layer C UI project/screenshots: `{UI_OUTPUT_ROOT}` (that is, `ui/<task_id>/`);
- End-to-end whitebox project: `{PIPELINE_OUTPUT_ROOT}` (that is, `pipeline/<task_id>/`);
- Evaluation evidence: `{EVAL_OUTPUT_ROOT}` (that is, `eval/<task_kind>/<task_id>/`).

Prefer using `pipeline.common.paths.task_output_dir()` / `eval_output_dir()`; do not hand-create a
second set of output roots. `{RUN_ROOT}` is this run's root; do not write into the case input
directory or modify GameFactory-3A source code.

When calling these path helpers, pass `run_id="{RUN_ID}"` explicitly. Their default run ID is
`default`, which is not this run. Use the provided absolute output directories when environment
variables are unavailable (for example, in manual mode).

At minimum, generate or maintain:

- `generation_plan.md`: requirement, flow, task breakdown, and TODO;
- `asset_slots.json`: stable asset slots and replacement interfaces;
- `placeholder_registry.json`: mapping from whitebox objects to asset IDs;
- `scene_manifest.json`: scenes, nodes, attachment points, and events;
- `mechanic_contract.json`: input, state, events, win/loss, and restart;
- `ui_contract.json`: pages, HUD, prompts, and settlement;
- `generation_report.json`: completed items, risks, build and playtest results;
- `validation/`: build, launch, smoke/playtest, and review evidence.

When finished, do not merely describe the results in your reply: you must write the files into the
canonical task directory and standard Layers listed above. Do not create `pipeline/whitebox/`,
`pipeline/assets/`, or `pipeline/import_repair/`.


## Required delivery contract

After completion, write to `{RUN_ROOT}/delivery.json` (`project_root` is the runnable project directory and `entry` is the actual authored entry; both are relative paths):

```json
{"schema": "bench.delivery.v1", "stage": "stage1", "model": "{MODEL}", "game_id": "{GAME_ID}",
  "run_id": "{RUN_ID}", "engine": "{ENGINE}", "project_root": "<runnable project directory relative to RUN_ROOT>",
  "entry": "<relative to project_root: Godot main scene / Unity scene / UE map or .uproject / Three.js index.html>",
  "created_at": "<ISO8601>", "generator": {"kind": "bench_script", "agent": "{MODEL}", "framework_used": true}}
```
