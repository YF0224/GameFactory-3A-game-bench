# Stage 3 public refinement prompts

This document mirrors stage3_refine_first.md, stage3_refine_next.md,
stage3_refine_status.md, and stage3_refine_engine_ue5.md used by gen/stage3.py.
Use one conversation per game and model. Send the first prompt in round 1 and
continuation prompts in later rounds. Stop when no actionable tasks remain.
The default limit is 10 rounds, each at most 30 minutes.

For prepared projects and filled prompts without model calls, run:

    python scripts/eval/generate.py --stage 3 --models <model> --games <case> --manual

Prompts are written to <WORKSPACE>/.generation/manual/.
The script reads test_data/eval_data/refinement/task/<GameID>/initgame.json to
locate the source and copies it to <WORKSPACE>/project. It combines
mechanic_gamefeel.json, vfx.json, and import.json into <WORKSPACE>/refine_tasks.json,
with resolved asset paths and original requirements. Preserve all task IDs.

## Placeholder values

- {GAME_ID}: full game ID.
- {WORKSPACE}: test_data/outputs/game_refine/<model_dir>/<GameID>/<run_id>.
- {FRAMEWORK_ROOT}: framework root.
- {SETTING_OVERVIEW}: <FRAMEWORK_ROOT>/agent_skills/setting_overview.md.
- {MAX_ROUNDS}: 10; a smaller configured job budget takes precedence.
- {ROUND}: current round, 1 for first prompt and 2–10 for continuation.
- {ROUND_MINUTES}: 30.
- {TASK_IDS}: JSON array of all task IDs in refine_tasks.json.
- {STATUS_EXAMPLE}: strict JSON below with the actual game and round.
- {ENGINE_NOTE}: complete UE instructions below for UE5; empty for other engines.
  Insert this note in both first and continuation prompts.

Example for {STATUS_EXAMPLE}:

    {"game_id": "<actual game ID>", "round": 1, "completed_task_ids": [], "remaining_tasks": [{"task_id": "actual_unfinished_task_id", "actionable": true, "reason": "Specific remaining change or external blocker"}]}

Status instructions are included in both prompts below. Fill all placeholders.
Append provider notes from scripts/eval/config/models.json to the first prompt,
as the automatic agent adapter does.

## UE instructions for ENGINE_NOTE

Build and launch this project with a locally installed Unreal Engine editor and its matching build toolchain. Discover the actual installation and version from local configuration and available engine installations; do not assume a fixed engine version or machine-specific path. Use the same selected installation for building and launching. If several installations exist, prefer the explicitly configured compatible installation; otherwise select a locally available version compatible with the project. If none is available, report the blocker accurately. Repair engine compatibility in the candidate using settings and equivalent APIs actually supported by that installation, including BuildSettingsVersion, IncludeOrderVersion, and compiler/plugin issues. Keep the original delivery read-only. Save and check the actual build-tool exit code and build log before launch; successful echo/tail commands do not prove a build passed. Do not hide compatibility failures by changing the game entry or fabricating gameplay.

## First-round prompt

You are the sole repair agent for game {GAME_ID}. Modify only `{WORKSPACE}/project`; the original author project is read-only.
{ENGINE_NOTE}
Execute these steps sequentially in the same session:
1. Read `{SETTING_OVERVIEW}` completely. Understand the framework, layers, and skill routing. Playtesting is part of the repair–verify–repair loop. Follow only relevant engine and skill routes; do not browse historical batches or investigate unrelated environments.
2. Read `{WORKSPACE}/refine_tasks.json`, the complete task set including original entries, acceptance requirements, asset paths, and all task IDs. Understand every mechanic, gamefeel, import, texture, VFX, motion, rigging, and retarget task and locate its code and assets. Do not infer requirements from filenames or IDs alone.
3. Make the minimum necessary task changes. Follow the overview to the engine playtest skill; build, launch, operate, record, inspect, repair, and verify. Record actual blockers and unverified facts individually and continue other actionable tasks. Do not request or try OS keyboard/mouse or window-activation fallbacks.

You own both refinement and playtesting: discover the locally installed engine matching this project, build and launch with that installation and its toolchain, and run the skill-prescribed playtest. Do not assume a fixed editor version or installation path. If the required engine is unavailable, record the blocker accurately. Independent final evaluation belongs to another script; do not invoke it. Static checks are not playtests.

Cover every task and its original acceptance requirements, rather than producing only a plan or report. All tasks share at most {MAX_ROUNDS} rounds, with early completion allowed. After each round update repair_status.json outside project/. Record the actual playtest entry, actions, observations, screenshot/log paths, and unverified items. Never fabricate playtests, statuses, images, asset outcomes, or PASS. Report tool failures accurately. Do not weaken requirements or merely copy assets without connecting real slots. Preserve gameplay, entry points, IDs, components, and existing features. Do not modify the original project, evaluation tools, dataset, or files outside the workspace.

Playtests must exercise affected player actions and record, inspect, and recheck actual game images. Check asset appearance, proportions, orientation, deformation, textures, and materials in game. Check motion skeletons, skinning, bindings, retargeting, and actual playback. Check VFX trigger/stop timing, shape, and attachment under real actions. For unrigged characters requiring binding, read `{FRAMEWORK_ROOT}/agent_skills/asset_qa/motion/SKILL.md` and follow it. Preserve accurate blockers for unavailable assets or unsupported tools. Respect shared locks, native input rules, and process cleanup. Do not modify formal evaluation tools or launch nested agents.

In `{WORKSPACE}/repair_report.md`, record actual changed files, playtest observations, resolved/unresolved tasks, and external blockers individually.

The limit is {MAX_ROUNDS} rounds, not a requirement to use them all. Stop once all actionable changes are complete. At round end write repair_status.json in the workspace outside project/, using strict JSON: {STATUS_EXAMPLE}. Every task ID must occur exactly once in completed_task_ids or remaining_tasks. Full IDs: {TASK_IDS}. actionable means a concrete change can still be made in this project. For missing external resources or tools, use false and give the actual reason. This status controls editing continuation; it is not proof of runtime success or an evaluation score. Do not make unrelated changes to fill rounds.
This round has at most {ROUND_MINUTES} minutes. Return as soon as actionable work is done. Reserve time to save changes, repair_status.json, repair_report.md, genuine evidence, and clean up engine processes owned by this round. Timed-out or interrupted calls still consume an attempt. Subsequent rounds continue in the same session; never reset the budget. Do not invoke final independent evaluation or a judge; repair status is not a formal benchmark score.


## Continuation prompt

Continue repairing {GAME_ID}, round {ROUND}/{MAX_ROUNDS}; continue this session. Reuse the framework and playtest routes from `{SETTING_OVERVIEW}` (reread if context is missing). Read refine_tasks.json, repair_report.md, repair_status.json, and existing playtest evidence. Make minimum necessary changes for unfinished tasks and previously observed issues, then run real playtests of affected flows according to the skills. Preserve valid earlier changes. Do not redo verified tasks, fabricate evidence, weaken requirements, or rely only on static checks. Update repair_report.md and repair_status.json.{ENGINE_NOTE}
The limit is {MAX_ROUNDS} rounds, not a requirement to use them all. Stop once all actionable changes are complete. At round end write repair_status.json in the workspace outside project/, using strict JSON: {STATUS_EXAMPLE}. Every task ID must occur exactly once in completed_task_ids or remaining_tasks. Full IDs: {TASK_IDS}. actionable means a concrete change can still be made in this project. For missing external resources or tools, use false and give the actual reason. This status controls editing continuation; it is not proof of runtime success or an evaluation score. Do not make unrelated changes to fill rounds.
This round has at most {ROUND_MINUTES} minutes. Return as soon as actionable work is done. Reserve time to save changes, repair_status.json, repair_report.md, genuine evidence, and clean up engine processes owned by this round. Timed-out or interrupted calls still consume an attempt. Subsequent rounds continue in the same session; never reset the budget. Do not invoke final independent evaluation or a judge; repair status is not a formal benchmark score.


## Finishing

Finalize the manual job using its original model, game, run ID and rounds used:

    python scripts/eval/generate.py --stage 3 --models <model> --games <case> --run-id <run_id> --finalize --rounds <used_rounds>

The script verifies the original project and writes delivery.json. The agent
maintains repair_status.json and repair_report.md; status is not a benchmark score.
Run independent evaluation separately:

    python scripts/eval/evaluate.py --stage 3 --run-dir <WORKSPACE>
