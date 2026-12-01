# Generation, evaluation, and reports

`generate.py` generates Stage 1 whitebox games and Stage 3 refinements.
`evaluate.py` evaluates Stage 1 games, Stage 2 assets, and Stage 3 refinements.
`reports/` reads existing results without starting engines or calling models.

## Requirements

Run commands from the repository root. Install the repository Python dependencies and
the additional dependencies required by the selected asset modality or engine adapter.
Use a locally installed engine compatible with the source project; configure its path
through the corresponding adapter when automatic discovery cannot find it.
Generation and model-based evaluation require the configured provider credentials and
agent CLI/runtime. See [the benchmark guide](../../docs/gamebench/README.md) for setup,
engine requirements, model configuration, and evaluation protocols.
Never store provider credentials in manifests or source files.

## Download benchmark inputs

```bash
python scripts/eval/download/download_bench_data.py --stage 2 --games G001 --scope obj --dry-run
python scripts/eval/download/download_bench_data.py --dry-run
python scripts/eval/download/download_bench_data.py --games G003,G015
```

Stage 2 downloads default to `test_data/eval_data/asset/<GameID>/assets/...`.
Use `--stage 2 --games G001 --scope obj` to select assets. `--output-root` overrides
the download root for either stage; use the same root with evaluator `--asset-root`.

For Stage 3, the downloader reads the frozen 13-game source manifest from `YY222/bench`, pins
its commit, verifies each archive and file, and extracts projects to
`test_data/eval_data/refinement/games/<GameID>/project/`. It never overwrites a
changed source project. `--dry-run` reads metadata only and writes no files.
Requirements and reference images live in `test_data/eval_data/init_game/<GameID>/`;
refinement task JSONs live in `test_data/eval_data/refinement/task/<GameID>/`.
Each `initgame.json` selects the downloaded source project and records its
Hugging Face archive and revision. Default generation uses that selection;
explicit manifest projects override it. No historical source receipts are required.

## Generate

```bash
python scripts/eval/generate.py --stage 1 --models sol --games G001 --dry-run
python scripts/eval/generate.py --stage 1 --models sol --games G001
python scripts/eval/generate.py --stage 3 --manifest scripts/eval/gen/stage3.example.json --list
python scripts/eval/generate.py --stage 3 --manifest /path/to/manifest.json --dry-run
python scripts/eval/generate.py --stage 3 --manifest /path/to/manifest.json
python scripts/eval/generate.py --stage 3 --manifest /path/to/manifest.json --resume-failed
```

Stage 3 manifests use `bench.stage3-generation.v1`; relative paths resolve from the
manifest directory. Models use `config/models.json`. Stage 3 generation reads original
modification tasks under `test_data/eval_data/refinement/task/<game>/`; evaluation
reads the corresponding frozen rubric. Generation supports at most ten cumulative
attempts. `--manual` prepares prompts; `--finalize --rounds N --run-id ID` finalizes a
manual delivery. Inspect generation recovery with
`python -m scripts.eval.gen.stage3_recovery --run-dir /path/to/run`.
Its `--apply` option saves a recovery receipt without starting a model or engine.

## Evaluate

```bash
python scripts/eval/evaluate.py --stage 1 --run-dir /path/to/whitebox-run
python scripts/eval/evaluate.py --stage 2 --asset-manifest /path/to/manifest.json --asset-output /path/to/new-results
python scripts/eval/evaluate.py --stage 2 --scope obj --asset-root test_data/eval_data/asset --games G001 --no-sol
python scripts/eval/evaluate.py --stage 3 --run-dir /path/to/refined-run
```

Use `--list` to inspect selected inputs. `--no-sol` skips paid asset judgments.
Motion has additional runtime and evidence requirements; see the evaluator help.
The evaluator checks game deliveries and drafts and automatically approves missing
Stage 1/3 standards. A failed preparation or recording is a harness error; missing
scores remain null. Stage 2 diagnostic collections must not be reported as official totals.

## Progress and scores

```bash
python scripts/eval/reports/run_status.py --stage all
python scripts/eval/reports/scores.py --stage 1
python scripts/eval/reports/scores.py --stage 2 --root /path/to/asset-results
python scripts/eval/reports/scores.py --stage 3 --model sol --output /path/to/scores.md
python scripts/eval/reports/scores.py --stage all --format json --output /path/to/scores.json
```

Both reports accept `--root`, `--stage`, `--model`, and `--run-suffix`. The default
root is `test_data/outputs/eval_result`. Reports preserve original dimension names, scales,
coverage, nulls, and provisional/diagnostic information; they do not recalculate
scores or average different protocols. `--output` writes only the requested report.

## Layout

- `gen/`: generation jobs, agent sessions, Stage 3 queues and recovery.
- `reports/`: shared result reader, progress display, and scores for all stages.
- `support/`: helpers retained for targeted recording receipts.
- `extra_take.py`: manual targeted recording tool, separate from normal evaluation.
- `_common.py`: shared CLI bootstrap and game/model selection.
- `config/`, `prompts/`: generation configuration and prompts.
- `download/`: verified Stage 3 source-project download and extraction; `--dry-run` reads metadata only.

Generated whitebox games live under `test_data/outputs/initial_game_gen/`;
refined games live under `test_data/outputs/game_refine/<model>/<game>/<run>/`.
Downloaded benchmark assets live under `test_data/eval_data/asset/`.
Evaluation results live under `test_data/outputs/eval_result/`. Original generation tasks,
frozen rubrics, and evaluation outputs have separate roles.
