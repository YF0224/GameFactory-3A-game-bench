# GameFactory-3A Game Benchmark

<p align="center">
  <a href="https://arxiv.org/abs/2612.01413"><img src="https://img.shields.io/badge/arXiv-2612.01413-b31b1b?style=flat-square&logo=arxiv" alt="arXiv 2612.01413" /></a>
  <a href="https://huggingface.co/datasets/YY222/bench"><img src="https://img.shields.io/badge/%F0%9F%A4%97%20Benchmark-3AGameFactory--GameBench-ffd21e?style=flat-square" alt="3AGameFactory-GameBench on Hugging Face" /></a>
  <a href="https://github.com/OpenDCAI/GameFactory-3A"><img src="https://img.shields.io/badge/Framework-GameFactory--3A-181717?style=flat-square&logo=github" alt="GameFactory-3A Framework" /></a>
</p>

<table>
  <tr>
    <td width="100%"><video src="https://github.com/user-attachments/assets/047fc639-d2dc-493d-b307-c9b636bfaa1b" width="100%" controls muted playsinline></video></td>
  </tr>
</table>


Built on **[GameFactory-3A](https://github.com/OpenDCAI/GameFactory-3A)**, our
agentic game development framework for game generation, asset creation, and
engine integration. Visit the framework repository for its tools and agent skills.

**[GameFactory-3A Framework](https://github.com/OpenDCAI/GameFactory-3A)**

Generate whitebox games, evaluate generated assets, and refine existing games with a unified evaluation entry point. Run commands from the repository root.

| Stage | Input |
| --- | --- |
| 1 — Initial game | Full requirements and reference images |
| 2 — Assets | Downloaded or user-supplied assets |
| 3 — Refinement | Source game, modification tasks, and companion assets |

Generation for Stages 1 and 3 uses scripts/eval/generate.py. Evaluation for all three stages uses scripts/eval/evaluate.py. To generate with another agent or model, use the public prompts linked below.

To try evaluation on an existing game, follow [Download and evaluate a Stage 1
example](#download-and-evaluate-a-stage-1-example). Four engine examples are
available; no game generation is needed for this workflow.

## 1. Development machine and engines

| Component | Configuration |
| --- | --- |
| Computer | MacBook Pro, Apple M1 Pro |
| CPU | 10 cores: 8 performance + 2 efficiency |
| Memory | 16 GB unified memory |
| Operating system | macOS 26.6.2, Apple Silicon arm64 |
| Python | 3.11.15 |
| Godot | 4.4.1 stable |
| Unity | 2022.3.62f3c1 |
| Tuanjie | 2022.3.62t12 / 2022.3.62t13 |
| Unreal Engine | 5.4.4 |
| Node.js / ffmpeg | 26.7.0 / 9.0.2 |

## 2. Install dependencies

Use Python 3.11.

~~~bash
python -m pip install -r requirements.txt
export PYTHONPATH="$PWD"
export A3GAME_ASSET_EVAL_ENV="$(python -c 'import sys; print(sys.prefix)')"
~~~

A3GAME_ASSET_EVAL_ENV must point to the interpreter prefix used
for evaluation; some Stage 2 workers check this path. Export these settings again
in a new terminal. Audio dependencies are included in the root requirements.txt.

Install the external tools needed by your selected stages:

| Tool | Purpose |
| --- | --- |
| Coding-agent CLI and account | Generation; Stage 1/3 planning, judgment, and repair |
| Native engine editor and its SDK/build tools | Build, launch, and gameplay recording |
| Node.js and npm | Three.js projects and browser rendering |
| ffmpeg and ffprobe | Audio/video decoding, frames, and previews |
| Chromaprint command fpcalc | Stage 3 imported-audio identity checks |
| Chromium and JavaScript Playwright | Browser recording and asset rendering |

The Codex CLI version used for Stage 1/3 plan, record, and judge workflows is
`codex-cli 0.166.0` (check with `codex --version`). This is the CLI version;
the model is selected separately with `--planner` and `--judge`, as shown below.
To select a specific Codex binary for evaluation, set `A3GAME_CODEX_EXECUTABLE`
to its executable path.

~~~bash
npm --prefix pipeline/eval/assets/renderer install
mkdir -p .tools/playwright-root
npm --prefix .tools/playwright-root install playwright
./.tools/playwright-root/node_modules/.bin/playwright install chromium
export A3GAME_PLAYWRIGHT_ROOT="$PWD/.tools/playwright-root"
~~~

Linux also needs Chromium's system libraries. For macOS native-input/window helpers, optionally install pyobjc-framework-Quartz and pyobjc-framework-Cocoa. The optional imageio-ffmpeg package provides a recorder fallback; system ffmpeg and ffprobe are still required for asset evaluation.

## 3. Configure engine paths

Set the paths before generation or evaluation. Adapt the macOS examples below to your installed editors.

### Godot

A3GAME_GODOT_EXECUTABLE points to the executable, not the application bundle:

~~~bash
export A3GAME_GODOT_EXECUTABLE="/Applications/Godot.app/Contents/MacOS/Godot"
"$A3GAME_GODOT_EXECUTABLE" --version
~~~

If Godot is already on PATH, use its resolved path, for example:

~~~bash
export A3GAME_GODOT_EXECUTABLE="$(command -v godot4)"
~~~

The adapter can also discover godot4 or godot on PATH.

### Unity and Tuanjie

The Stage 1/3 recorder discovers editors and selects the same family as the source project. For explicit installations, set the corresponding executable:

~~~bash
export A3GAME_UNITY_BINARY="/Applications/Unity/Hub/Editor/2022.3.62f3c1/Unity.app/Contents/MacOS/Unity"
export A3GAME_TUANJIE_BINARY="/Applications/Tuanjie/Hub/Editor/2022.3.62t13/Tuanjie.app/Contents/MacOS/Tuanjie"
~~~

Configure only installations you have. A3GAME_UNITY_EDITORS accepts additional editor paths separated by colons on macOS/Linux. Prefer explicit editor binaries over application-bundle roots. Direct UnityClient operations also accept A3GAME_UNITY_ROOT, pointing to the selected editor executable; this is separate from the recorder's per-project family selection.

The editor requires a valid license and any project-specific modules. If Unity/Tuanjie import hangs during job-worker shutdown, A3GAME_UNITY_JOB_WORKER_COUNT=1 limits its import workers. Use A3GAME_ENGINE_NICE=0 when diagnosing priority-sensitive builds/imports.

### Unreal Engine

A3GAME_UE_ROOT points to the installation directory containing Engine/, not to UnrealEditor itself:

~~~bash
export A3GAME_UE_ROOT="/Users/Shared/Epic Games/UE_5.4"
test -d "$A3GAME_UE_ROOT/Engine"
~~~

Install the matching build toolchain, including Xcode and command-line tools on macOS. Use the same compatible installation for building and launching.

### Three.js

Three.js has no native editor path. Install the delivered project's npm dependencies and configure A3GAME_PLAYWRIGHT_ROOT as above. The project supplies its own package.json and authored entry point.

## 4. Configure Qwen for evaluation

Export credentials in your shell. Do not store real keys in tracked files:

~~~bash
export QWEN_API_KEY="<your-DashScope-key>"
export QWEN_BASE_URL="https://dashscope.aliyuncs.com/compatible-mode/v1"
export QWEN_VL_MODEL="qwen3.7-plus"
export QWEN_AUDIO_MODEL="qwen3.8-omni-flash"
~~~

Select models enabled for your endpoint and account. Visual evaluation needs image input; audio observation needs audio input and streaming responses.

For an Alibaba Cloud workspace endpoint, replace the host with your own:

~~~bash
export QWEN_BASE_URL="https://<your-endpoint>.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
~~~

The client also accepts DASHSCOPE_API_KEY and DASHSCOPE_BASE_URL as fallbacks. Supported DashScope /api/v1 URLs are normalized to /compatible-mode/v1. Standard Stage 2 visual judgments and the supplied motion judge use these environment variables. Audio uses QWEN_AUDIO_MODEL for blind observation, followed by the separate requirement judgment.

## 5. Data layout and downloads

~~~text
test_data/
  example/<engine>/<GameID>/example_v1/   # downloaded runnable Stage 1 examples
  eval_data/
    init_game/<GameID>/                   # requirements, tasks, reference images
    asset/<GameID>/assets/<kind>/<TaskID>/ # downloaded or supplied assets
    refinement/
      task/<GameID>/                     # initgame/import/mechanic_gamefeel/vfx JSON
      games/<GameID>/project/             # downloaded source projects
  rubric/<GameID>/                       # frozen evaluation rubrics
  outputs/
    initial_game_gen/<model>/<GameID>/<run>/
    game_refine/<model>/<GameID>/<run>/
    eval_result/{whitebox,asset_eval,refine}/
~~~

Requirements, refinement tasks, and rubrics ship with the repository. Large game/asset payloads are downloaded separately from the YY222/bench Hugging Face dataset. Generation reads general_requirement.txt from eval_data/init_game/.

### Download and evaluate a Stage 1 example

Start with an existing project to try evaluation without generating a game first.
Configure the selected engine and evaluation tools as described above, then run:

~~~bash
python scripts/eval/download/download_bench_data.py --stage 1 --engine three_js --dry-run
python scripts/eval/download/download_bench_data.py --stage 1 --engine three_js
python scripts/eval/evaluate.py --stage 1 \
  --run-dir test_data/example/three_js/G011_cloud_mail_runner/example_v1 --list
python scripts/eval/evaluate.py --stage 1 \
  --run-dir test_data/example/three_js/G011_cloud_mail_runner/example_v1 \
  --judge gpt-6.1-sol --planner gpt-6.1-sol
~~~

| Download `--engine` | Evaluation `--run-dir` | Project version |
| --- | --- | --- |
| `three_js` | `test_data/example/three_js/G011_cloud_mail_runner/example_v1` | Three.js 0.185.0, Vite 5.4 |
| `godot` | `test_data/example/godot/G056_garden_minigolf/example_v1` | Godot 4.4.1 |
| `unity3d` | `test_data/example/unity3d/G004_desert_observatory/example_v1` | Unity 2022.3.62f3 |
| `ue5` | `test_data/example/ue5/G035_rift_expedition/example_v1` | Unreal Engine 5.4.4 (C++ project) |

Choose an engine in the download command and copy its `--run-dir` from the table
into the evaluation command. To download all four examples:

~~~bash
python scripts/eval/download/download_bench_data.py --stage 1
~~~

Use `--games G004,G056` to select individual games. Archives and extracted
files are verified against the dataset manifest; existing edited examples are
never overwritten. Projects download to `test_data/example/` and are ignored by
Git. Requirements and rubrics are read from this repository.

The projects were used in historical evaluations; they are not guaranteed perfect
games or fixed-score fixtures. The latest UE evaluation was manually stopped, and
the Three.js project was evaluated with the earlier gameplay pipeline. A fresh full
evaluation of these downloadable bundles has not been performed. The UE source
was additionally compiled and initialized headlessly with Unreal Engine 5.4.4.
Three.js dependencies are installed by the recorder; Unity resolves its packages,
Godot rebuilds imports, and UE builds from source. Evaluation makes paid model calls.
Anonymous `modelA`–`modelE` delivery labels are supported and do not identify providers;
results retain the anonymous label under `test_data/outputs/eval_result/whitebox/`.

### Download Stage 2 assets

~~~bash
# Preview remote metadata, then download object assets for one game.
python scripts/eval/download/download_bench_data.py --stage 2 --games G001 --scope obj --dry-run
python scripts/eval/download/download_bench_data.py --stage 2 --games G001 --scope obj
~~~

Scopes are obj, scene, cg, audio, and motion. Omit --scope to select all available kinds. Downloaded files retain the remote structure under test_data/eval_data/asset/<GameID>/assets/. --output-root changes this Stage 2 destination; pass the same root as --asset-root during evaluation.

Archives retain their remote format. Unpack asset archives into usable native payloads when required; ZIP presence alone does not make a GLB/video/audio/motion asset evaluable. Remote availability varies by game, provider, and modality.

### Download games and assets for refinement

~~~bash
python scripts/eval/download/download_bench_data.py --stage 3 --games G015 --dry-run
python scripts/eval/download/download_bench_data.py --stage 3 --games G015
~~~

The source collection is outputs/initial_game_gen/gpt_sol6p1/refine_original13_20261104. Source archives are verified and extracted into eval_data/refinement/games/<GameID>/project/. By default, the same command also downloads companion asset folders named in that game's import.json to eval_data/asset/. Games and companion assets use the same resolved dataset revision.

Missing required remote task folders cause an error. Re-running verifies existing downloads and fills missing assets even if the game already exists. --games-only explicitly skips companion assets. --output-root changes the games destination; --asset-output-root changes companion asset storage. For a custom games root, supply the resulting project with generation's --source-project/--engine/--entry or a manifest; for a custom asset root, pass --asset-root during generation.

Use --games G003,G015 for multiple games; omit --games to select all available entries. Use --revision <dataset-commit> to pin the remote data. --dry-run reads remote metadata but does not download payloads or write local data. A preview requires network access.

## 6. Generate an initial game — Stage 1

The scripted examples use the built-in sol alias and require its configured CLI.
For your own agent or model, use the public prompt or manual workflow below.

~~~bash
# Inspect selected jobs without preparing output or calling a model.
python scripts/eval/generate.py --stage 1 --models sol --games G001 --list

# Prepare a job and prompt without calling a model.
python scripts/eval/generate.py --stage 1 --models sol --games G001 --run-id demo_stage1 --dry-run

# Generate the game with the configured CLI.
python scripts/eval/generate.py --stage 1 --models sol --games G001 --run-id demo_stage1
~~~

Input: test_data/eval_data/init_game/G001_port_guard_arena/general_requirement.txt and its companion tasks/references.
Output: test_data/outputs/initial_game_gen/gpt_sol6p1/G001_port_guard_arena/demo_stage1/.
The delivery must contain delivery.json with the real project_root and authored entry. The generation prompt includes this contract.

For multiple cases/models, use comma-separated aliases and a game range:

~~~bash
python scripts/eval/generate.py --stage 1 --models sol,astra --games 1-60 --parallel 1
~~~

Omit a single --run-id for batch generation. Native engines and model accounts must be available for selected jobs.

### Generate through your own agent using prompts

~~~bash
python scripts/eval/generate.py --stage 1 --models sol --games G001 --run-id manual_stage1 --manual
~~~

Send the filled prompt at <RUN_ROOT>/.generation/manual/round_01_prompt.md to your coding agent with repository access. It must perform the requested generation and playtest, write the project to the specified output, and produce delivery.json. To close the manual job bookkeeping afterward:

~~~bash
python scripts/eval/generate.py --stage 1 --models sol --games G001 --run-id manual_stage1 --finalize
~~~

Alternatively, fill [the public Stage 1 prompt](scripts/eval/prompts/stage1_whitebox_public.md) yourself. Keep every input/output placeholder consistent. Manual prompt files do not automatically append provider notes; append any notes configured for the selected provider, as described in the public document.

## 7. Refine a downloaded game — Stage 3

Download the source and required assets first, then run:

~~~bash
python scripts/eval/generate.py --stage 3 --models sol --games G015 --run-id demo_refine --list
python scripts/eval/generate.py --stage 3 --models sol --games G015 --run-id demo_refine
~~~

The script reads initgame.json for the source project, combines mechanic_gamefeel.json, vfx.json, and import.json into the output's refine_tasks.json, and copies the original into the candidate project/ directory. The original stays read-only.

Output: test_data/outputs/game_refine/gpt_sol6p1/G015_garden_revival/demo_refine/.
Refinement uses up to 10 rounds by default, continuing one session and stopping once no actionable tasks remain. --max-rounds selects a smaller budget.

For an explicit batch/source configuration, adapt [the example manifest](scripts/eval/gen/stage3.example.json), then use:

~~~bash
python scripts/eval/generate.py --stage 3 --manifest scripts/eval/gen/stage3.example.json --list
python scripts/eval/generate.py --stage 3 --manifest scripts/eval/gen/stage3.example.json
~~~

Manifest-relative paths resolve from the manifest directory.

### Refine through your own agent using prompts

~~~bash
python scripts/eval/generate.py --stage 3 --models sol --games G015 --run-id manual_refine --manual
~~~

Send round_01_prompt.md from <WORKSPACE>/.generation/manual/ to your agent, then send the later round prompts in the same conversation as needed. The agent edits project/ and maintains repair_status.json and repair_report.md outside project/. Do not run final independent evaluation inside the repair conversation.

Finalize with the actual number of rounds used, for example three:

~~~bash
python scripts/eval/generate.py --stage 3 --models sol --games G015 --run-id manual_refine --finalize --rounds 3
~~~

This writes delivery.json after verifying the original project. The [public Stage 3 prompt](scripts/eval/prompts/stage3_refine_public.md) also contains the current first-round, continuation, status, and UE instructions for manual filling.

## 8. Evaluate Stage 1

~~~bash
python scripts/eval/evaluate.py --stage 1 \
  --run-dir test_data/outputs/initial_game_gen/gpt_sol6p1/G001_port_guard_arena/demo_stage1 \
  --judge gpt-6.1-sol --planner gpt-6.1-sol
~~~

Use --list to inspect selected deliveries before evaluation.

### Anonymous model labels for Stage 1 and Stage 3

Evaluation accepts `modelA`, `modelB`, `modelC`, `modelD`, and `modelE` as anonymous
generation labels. The downloadable examples already use anonymous labels. For
your own delivery, set the relevant fields in its complete `delivery.json`:

~~~json
{
  "model": "modelA",
  "generator": {
    "kind": "external_agent",
    "agent": "anonymous",
    "framework_used": true
  }
}
~~~

Keep the actual GameID, engine, entry, and project paths correct. `--run-dir`
reads the model label from `delivery.json`; no model name is needed in the input
directory path. Scores and reports preserve the anonymous label. The configured
`--judge` and `--planner` select the evaluation models independently.

For batch discovery, place your deliveries under
`test_data/outputs/initial_game_gen/modelA/<GameID>/<RunID>/` for Stage 1 or
`test_data/outputs/game_refine/modelA/<GameID>/<RunID>/` for Stage 3, then use:

~~~bash
python scripts/eval/evaluate.py --stage 1 --models modelA,modelB --games G004,G056 --list
~~~

Downloaded examples remain in `test_data/example/`; evaluate these with
`--run-dir`, which also accepts multiple delivery paths. Anonymous labels are for
evaluation of existing deliveries; scripted generation uses its configured provider
aliases or the public prompts for your chosen agent.

## 9. Evaluate Stage 2

Configure Qwen, metric dependencies, browser support, and weights before scoring.

~~~bash
# Inspect discoverable assets.
python scripts/eval/evaluate.py --stage 2 --scope obj \
  --asset-root test_data/eval_data/asset --games G001 --list

# Run object evaluation.
python scripts/eval/evaluate.py --stage 2 --scope obj \
  --asset-root test_data/eval_data/asset --games G001
~~~

Replace obj with scene, cg, or audio. Audio uses the same evaluation environment:

~~~bash
python scripts/eval/evaluate.py --stage 2 --scope audio \
  --asset-root test_data/eval_data/asset --games G001
~~~

For user-supplied files outside the native directory layout, use --asset-manifest /path/to/manifest.json and --asset-output /path/to/new-results. See the [asset guide](pipeline/eval/assets/README.md) for its schema.

Use --no-sol to run local measurements without paid model judgments.

CLAP uses the Hugging Face cache. A3GAME_CLAP_CACHE selects another cache; HF_HUB_OFFLINE=1 is appropriate only when required weights already exist.

### Humanoid motion

~~~bash
python scripts/eval/evaluate.py --stage 2 --scope motion \
  --games G003 --motion-tasks /path/to/motion_tasks.jsonl \
  --asset-root /path/to/generated_motion_root --run-id motion_demo \
  --motion-config pipeline/eval/assets/motion/runtime.example.json \
  --motion-require-retarget
~~~

Motion needs compatible animation data, task metadata, previews, and the supplied
runtime configuration. Its visual judge uses the Qwen settings above. See
[the runtime configuration](pipeline/eval/assets/motion/runtime.example.json).

## 10. Evaluate Stage 3

~~~bash
python scripts/eval/evaluate.py --stage 3 \
  --run-dir test_data/outputs/game_refine/gpt_sol6p1/G015_garden_revival/demo_refine \
  --judge gpt-6.1-sol --planner gpt-6.1-sol
~~~

## 11. Results, summaries, and batch evaluation

Results default to test_data/outputs/eval_result/:

| Stage | Result directory |
| --- | --- |
| 1 | whitebox/ |
| 2 | asset_eval/ |
| 3 | refine/ |

Evaluation updates scores.md in result and stage directories. To inspect progress
or refresh summaries from existing results without model calls:

~~~bash
python scripts/eval/reports/run_status.py --stage all
python scripts/eval/reports/scores.py --stage all --update
python scripts/eval/reports/scores.py --stage all --format json --output /path/to/scores.json
~~~

The update command also refreshes test_data/outputs/eval_result/scores.md.
For Stage 1/3 batches, list deliveries before launching the selected set:

~~~bash
python scripts/eval/evaluate.py --stage 1 --models sol --games G001,G003 --list
python scripts/eval/evaluate.py --stage 1 --models sol --games G001,G003 --judge gpt-6.1-sol --planner gpt-6.1-sol
~~~

Use --stage 3 for refinement deliveries, or pass multiple explicit paths to --run-dir. Stage 2 selects assets with --games, --scope, and optionally --providers. Check each entry point's --help before a large run. Model quotas, engine compatibility, and native payload availability determine which jobs can complete.

## Citation

```bibtex
@misc{yang20263agamefactorygamebenchbenchmarkevaluatingllms,
  title         = {3AGameFactory-GameBench: A Benchmark for Evaluating LLMs' Real-World Game Development Capabilities},
  author        = {Yang, Yifan and Zeng, Bohan and Zhu, Kaixin and Xiao, Tianqi and Yan, Yuanyi and Liu, Jinhang and Yu, Dongge and Liu, Zhou and Shen, Chengyu and Su, Zeli and Chang, Mingkun and Hua, Daili and Wu, Zihao and Dai, Yifan and Wang, Yuran and Tong, Chengzhuo and Liang, Hao and Ma, Xiaochen and An, Ruichuan and Zhang, Sheng and Wong, Zhen Hao and Chen, Mingrui and Shi, Yang and Gao, Hongcheng and Chang, Heng and Zhang, Jinhao and Bai, Tianyi and Zeng, Zeno and Zhao, Penghao and Peng, Yuanbo and Zhang, Key and Zhao, Qihui and Zhang, Wentao},
  year          = {2026},
  eprint        = {2612.01413},
  archivePrefix = {arXiv},
  primaryClass  = {cs.AI},
  url           = {https://arxiv.org/abs/2612.01413}
}
```

## License

Repository code uses the [Apache License 2.0](LICENSE). Models, downloaded games,
references, and generated assets may have separate terms.
