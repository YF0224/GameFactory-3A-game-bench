# Stage 2 asset evaluation

Use `scripts/eval/evaluate.py --stage 2`. Object, scene, CG and audio directory
inputs and explicit manifests use the same evaluation runner. Motion uses a
separate runtime protocol; its integration status must be checked independently.

## Inputs and commands

```sh
python3 -B scripts/eval/evaluate.py --stage 2 --scope audio --games G001 \
  --asset-root /path/to/downloads/outputs --list

python3 -B scripts/eval/evaluate.py --stage 2 \
  --asset-manifest /path/to/full_manifest.json \
  --asset-output test_data/outputs/eval_result/asset_eval/my_run
```

Remove `--list` to evaluate discovered assets. Discovery expects
`<asset-root>/<game>/assets/<kind>/<task>/`, optionally containing provider
subdirectories. It binds native files to source tasks and reference images.
Missing or ambiguous deliveries are reported; incomplete discovered batches
return a nonzero exit code.

A manifest supplies `case_dir`, `assets`, and, for GLB rendering,
`playwright_root` plus an optional `browser`. Each asset has `asset_id`, `kind`
(`3d_object`, `3d_scene`, `cg_video`, `audio`), native file `path`, `sha256`,
and the original source `task`. References include source paths and hashes.
`--scope obj|scene|cg|audio` can filter a manifest.

Configure `QWEN_API_KEY`, `QWEN_BASE_URL`, `QWEN_VL_MODEL` and
`QWEN_AUDIO_MODEL` through environment variables. DashScope `/api/v1` addresses
are mapped to the same host's `/compatible-mode/v1` endpoint. Never put keys in
manifests or reports. DINO reference comparison has been replaced by Qwen.
The main full asset runner uses these Qwen settings; the Stage 1/3 `--judge`
option does not select its model.

## Execution and metrics

```text
evaluate.py -> discovery.py or explicit manifest -> stage2.py
  -> validate frozen rubrics, bind assets/references
  -> pre_judge.py subprocess: evidence and local measurements
  -> task, reference, style, temporal and listening judgments
  -> per-asset complete.json and summary.json
```

- `--asset-phase full` is the default and collects all applicable local and
  model-judged metrics.
- `--asset-phase local` collects local metrics only. The compatibility option
  `--no-sol` also selects local mode for either input route; it makes no paid
  judge calls, but local models may download their weights.
- `--asset-phase smoke` runs generic prompt-adherence and perceptual-quality
  diagnostics. It does not apply the full frozen rubric protocol.
- `--list` validates and lists inputs without scoring.

| Asset | Measurements and judgments |
| --- | --- |
| Object GLB | Mesh/texture diagnostics; six standard and twelve ring views; BRISQUE, NIQE, MUSIQ; palette statistics; task checks; reference comparison; frozen game style |
| Scene GLB | Same evidence/IQA path with scene-specific geometry score policy |
| CG video | Sixteen spatial quality frames; adjacent-frame temporal proxies; task and temporal judgment using timestamped 0.5-second samples including endpoints; task references; frozen style and game scene/character reference comparisons |
| Audio | Complete native and listening waveforms; signal diagnostics; Audiobox PQ/CE/CU/PC; CLAP; blind content observation followed by target comparison; frozen audio style; full-duration listening quality |

Task compliance reads the `3d`, `cg`, and `audio` branches in
`test_data/rubric/<game>/asset/rubric.json`, using the original task IDs.
It does not rely on potentially empty `assets.*.assertions`. CG retains the
existing weighted aggregation, allowed partial credit, unknown denominator,
coverage and conservative lower bound through `judges/scoring.py`.
Audio dialogue follows the ASR path; unsupported dedicated speech-quality
models remain UNVERIFIED rather than being labelled as non-speech.

Frozen game style is the `game_style` field of the same rubric file. It contains
source context, palette, visual/audio criteria, 0–4 anchors, aggregation and
evidence limitations. Evaluation reads it without generating or modifying
standards. The current style judgment is a holistic five-level rating, not a
new weighted per-item score. Missing/empty standards fail before rendering or
judge calls. Requirement source paths are resolved and read by `judges/task_rubric.py`.

Absent reference images are N/A. A task-reference comparison is exposed as
`task_reference_comparison`; unproven generator use keeps
`input_reference_consistency` UNVERIFIED. CG game-reference consistency is
reported separately and does not claim input conditioning.

Raw BRISQUE/NIQE/MUSIQ remain separate from custom normalized indices.
Current `basic_quality` uses spatial quality for object/scene, an equal mean
of spatial and temporal quality for CG, and normalized Audiobox PQ for audio
(`100 * clip((PQ - 1) / 9, 0, 1)`). Audio signal/listening diagnostics do not
replace Audiobox PQ. Geometry diagnostics and the existing geometry/MUSIQ
composite are also retained separately. Temporal proxies do not establish
motion correctness or official VBench results.

## Dependencies and outputs

All evaluation dependencies, including audio aesthetics, are maintained in the
repository-root requirements.txt. Torch and torchaudio share the same pinned
version. audio/requirements.txt forwards to the root file for compatibility.
Use --asset-metric-python only to select a separate compatible interpreter.
Audio-only collection does not
initialize ImageQuality or require pyiqa/trimesh metadata.

Install renderer packages with
`npm install --prefix pipeline/eval/assets/renderer`; provide Playwright,
Chromium and ffmpeg/ffprobe. `--asset-playwright-root` and `--asset-browser`
configure directory-discovered GLB runs. Audiobox checkpoints are cached under
`~/.cache/GameFactory/audiobox-aesthetics/checkpoint.pt`; set
`AUDIOBOX_CHECKPOINT` to reuse an existing checkpoint. Record checkpoint hashes;
do not commit weights.

Results must be beneath `test_data/outputs/eval_result/asset_eval/<run>/`.
Directory batches write `discovery.json`, `input_manifest.json` and `metrics/`
per game. The metric runner writes `manifest.json`, `style_rubric.json`,
`game_context.json`, `environment.json`, per-asset `local.json` and
`complete.json`, plus local/full summaries and evidence/model responses.
Asset and reference bindings are immutable within a run. Changing the standard
requires a new output directory. Completed records are cached; a resumed run
is not automatically a fresh judge run.

The summary currently declares `official_scores=false` and `overall=null`.
Execution errors produce a nonzero exit; N/A or insufficient evidence must not
be silently converted to zero. Successful collection is not formal validation
of every benchmark dimension.

## Code ownership

- `operators/*/metrics/`: raw measurements and model inference. For geometry,
  use `measure_geometry`; benchmark `geometry_quality` and
  `scene_geometry_quality` remain in `obj/quality.py`.
- `support/discovery.py`: source-task and native-asset input binding.
- `stage2.py`, `pre_judge.py`: evaluation orchestration and local worker.
- `obj/`, `cg/`, `audio/`, `motion/`: modality-specific evidence, policies and
  judgments; `judges/`: judge transports and scoring helpers.
- `support/`: shared input discovery, evidence preparation, measurement summaries,
  bounded worker execution and environment reporting. Import individual modules.
- `support/common.py`, `support/resources.py`, `support/provenance.py`: shared
  paths and I/O, resource coordination, and input/delivery attribution.
- `judges/task_rubric.py`, `judges/quality_normalization.py`,
  `judges/constants.py`: frozen checks and scoring policies.

Historical batch runners, reassessment/replay tools and duplicate structural
probe files were removed after extracting live helpers and checking imports.
The package no longer imports an old runner at initialization. See
`docs/gamebench/stage2-flow-and-cleanup.md` for scope and validation.

The top level contains only the package initializer, README and the two Stage 2
runner modules. Support code and score policy modules have no root-level
forwarding wrappers; use their package paths directly. Repository-relative
paths are anchored through `support.common.FRAMEWORK`.

Native benchmark asset inputs default to `test_data/eval_data/asset/`, with layout
`<GameID>/assets/<kind>/<task_id>/<provider>/...` (provider is optional). Override
with `--asset-root` or `A3GAME_ASSET_INPUT_ROOT`. Download to this layout using
`scripts/eval/download/download_bench_data.py --stage 2`; `--output-root` controls
the download destination. Results remain under `test_data/outputs/eval_result/`.
