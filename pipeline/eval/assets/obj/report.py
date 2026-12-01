from __future__ import annotations
from collections import Counter, defaultdict
import csv
import json
import platform
from pathlib import Path
import statistics
from ..support.common import dump
from ..judges.constants import GEOMETRY_FORMULA, QUALITY_FORMULA, VABENCH


def cells(row):
    c = row['columns']
    return {'input_score': c['input']['score'], 'style_sol_0_4': c['style']['score'],
            'palette_mean_deltaE2000': c['style'].get('palette', {}).get('weighted_mean_deltaE2000'),
            'palette_fraction_lt10': c['style'].get('palette', {}).get('pixel_fraction_deltaE_lt10'),
            'quality_index_0_100': c['quality']['score']}


def summary(values):
    known = [v for v in values if v is not None]
    return {'mean': statistics.mean(known) if known else None, 'known': len(known), 'null': len(values) - len(known),
            'coverage': len(known) / len(values) if values else None}


def format_summary(s):
    return f"{s['mean']:.4f} ({s['known']}/{s['known'] + s['null']}; null={s['null']})" if s['mean'] is not None else f"null (0/{s['null']})"


def write_reports(out, rows, inventory, metadata, dispersion):
    fields = ['game', 'task_id', 'provider', 'scope', 'input_mode', 'delivered', 'input_score', 'style_sol_0_4',
              'palette_mean_deltaE2000', 'palette_fraction_lt10', 'quality_index_0_100', 'failure_label', 'notes']
    with (out / 'scores.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, fields); writer.writeheader()
        for row in rows:
            # Literal null, not a fake zero or an ambiguous empty numeric cell.
            values = {**{k: row[k] for k in fields if k in row}, **cells(row), 'notes': ' | '.join(row['notes'])}
            writer.writerow({k: ('null' if v is None else v) for k, v in values.items() if k in fields})
    groups = defaultdict(list)
    for row in rows:
        # Never average image and text input adherence together.
        groups[row['game'], row['provider'], row['scope'], row['input_mode']].append(row)
    judging = ('Reusing historical judgments; Sol was not called in this run' if metadata.get('source_run') else
               ('Skipped' if metadata.get('no_sol') else 'See per-asset JSON (preflight makes no calls)'))
    body = ['# 3D asset evaluation results', '', 'Report three independent columns without a combined total. Group column 1 by image/text input; do not average across input modes.',
            'Column 2 retains Sol style score, palette Delta-E, and palette coverage as three independent quantities, without mixing them into one scalar.',
            'Means describe only delivered assets with known values. Parentheses show known/planned counts and null counts; these do not establish quality over the complete asset set.', '',
            f"- Run: `{out}`", f"- Status: {metadata['status']}",
            f"- Records: {len(rows)}; delivered: {sum(r['delivered'] for r in rows)}; excluded undelivered provider rows: {len(metadata.get('excluded_missing_asset_rows', []))}; elapsed: {metadata.get('elapsed_seconds', 0):.1f}s.",
            f"- Test mode: {metadata.get('mode', 'metrics')}; API calls: {metadata.get('api_calls', 0)}; rubric judgments: {judging}.",
            'Metadata preflight does not establish successful rendering, inference, or scoring; null does not mean zero.', '',
            '| Game | Provider | Scope | Input mode | Column 1: input adherence | Column 2: Sol (0–4) | Palette Delta-E (lower is better) | Fraction Delta-E<10 (higher is better) | Column 3: quality (0–100) |',
            '|---|---|---|---|---|---|---|---|---|']
    aggregated = []
    for (game, pro, scope, mode), group in sorted(groups.items()):
        agg = {k: summary([cells(r)[k] for r in group]) for k in cells(group[0])}
        aggregated.append(dict(game=game, provider=pro, scope=scope, input_mode=mode, metrics=agg))
        order = ['input_score', 'style_sol_0_4', 'palette_mean_deltaE2000', 'palette_fraction_lt10', 'quality_index_0_100']
        body.append('| ' + ' | '.join([game, pro, scope, mode] + [format_summary(agg[k]) for k in order]) + ' |')
    body += ['', '## Null values and failure reasons', '']
    null_counts = {k: summary([cells(r)[k] for r in rows]) for k in cells(rows[0])} if rows else {}
    for key, values in null_counts.items():
        body.append(f"- {key}: {values['known']} known, {values['null']} null.")
    for label, count in Counter(r['failure_label'] for r in rows if r['failure_label']).items():
        body.append(f'- {label}: {count} rows.')
    body += ['', 'See per-asset JSON notes and the appendix failure list for reasons. Code never fills in missing model outputs.',
             '', '## Game-level style dispersion', '']
    for item in dispersion:
        body.append(f"- {item['game']} / {item['provider']} / {item['scope']}: n={item['n']}, mean distance={item['mean']}, variance={item['variance']}; outliers={item['outliers']}.")
    body += ['This statistic also depends on asset-category differences and must not be interpreted as a pure style metric.', '', '## Stage progress', '',
             f"Scope in this run={','.join(sorted({r['scope'] for r in rows}))}: {len(rows)} planned records; {sum(r['delivered'] for r in rows)} deliveries; elapsed {metadata.get('elapsed_seconds', 0):.1f}s; see the table above for null counts.",
             'This run evaluates Obj/Scene using the complete priority list explicitly authorized by the user.',
             'Motion and VFX are not implemented here; no GUI engine is started and generation code is not changed.']
    (out / 'report.md').write_text('\n'.join(body) + '\n')
    appendix = ['# Methods and audit appendix', '', '## Data inventory', '',
                f"- Games: {inventory['games']}; W06 with hex palette: {inventory['palette_games_count']}; without palette: {inventory['no_palette_games']}.",
                f"- Task/rubric coverage: `{json.dumps(inventory['coverage'], ensure_ascii=False)}`.",
                '- Rubrics map by task suffix: G001_obj_005 -> G001_port_guard_arena_obj_005.json; short task_id filenames are also supported.',
                f"- Rubric/prompt mismatch audit: {len(inventory['rubric_prompt_mismatches']) if inventory.get('rubric_content_audited', True) else 'Not performed (rubric content reading skipped in this run)'}. Task prompts must not be silently overwritten.", '',
                '### Providers (actual metadata/directories, not guessed from extensions)', '']
    for item in inventory['providers']:
        appendix.append(f"- {item['kind']} / {item['provider']}: {item['deliveries']}; {item['classification']}.")
    appendix += [str(inventory['scene_note'] or ''), '', '## Metric definitions and limitations', '',
        '- Column 1, image input: Qwen VL (qwen3.7-plus) visual fidelity over four dimensions (subject/layout/appearance/details), each rated 0–4. The mean multiplied by 25 gives 0–100, then normalized to 0–1 and stored in dinov2_cosine_max for downstream compatibility.',
        '- Preserve reference alpha when available. DINO requires RGB, so alpha on both images is composited onto fixed neutral RGB(196,202,209). Without alpha, do not infer a reference mask; composite renders onto the per-channel median RGB of the one-pixel reference border, leaving the reference unchanged.',
        '- Silhouette IoU is not computed in this version: cameras are not registered and reference masks are not guaranteed; report null with an explanation.',
        '- Column 1, text input: Sol outputs every rubric check individually. Only requirement_compliance contributes to input adherence; G/Q dimensions remain audit data so style and traditional quality do not leak into column 1. score=PASS/(PASS+FAIL); report UNVERIFIED separately; null when the denominator is zero or no rubric exists.',
        '- PARTIAL from the original rubric is unused; the prompt asks the model to return UNVERIFIED for UNKNOWN. Code does not fill fields, rename judgments, or add scores. Uncalibrated still frames cannot verify metric height or dynamic glow/rotation.',
        '- Six standard views: V01_front(0,0), V02_back(180,0), V03_left(270,0), V04_right(90,0), V05_top(0,89), V06_three_quarter(45,15). Sol image labels at the top are excluded from pixel metrics.',
        '- Rendering reuses priority_assets/renderer/render.mjs; configuration patches set only alpha/transparency, views, paths, and screenshot parameters. Lighting, materials, decoding, native geometry, and normalization remain unchanged. Archive the original source hash and configuration patch without editing the original implementation.',
        '- Palette: foreground alpha>=243 across six views; convert sRGB to Lab(D65), then fit k-means on at most 50000 deterministically uniform pixels (k=5,n_init=10,seed=0; k=1 for a solid-color image). Assign all foreground pixels to the nearest Lab center and weight nearest W06-palette Delta-E2000 by actual pixel fractions. Separately compute the actual fraction of all foreground pixels whose nearest palette Delta-E<10, without approximating fractions by centers. Both metrics are null without W06 hex colors.',
        '- Game-level style dispersion: average each asset six-view DINO CLS unit vectors and normalize again; within the same game/provider/scope, compute the population mean and variance of unique pairwise cosine distances. An outlier has mean asset distance greater than the mean of these distances plus two standard deviations. Null for n<2; excluded from per-asset scores.',
        '- MUSIQ: raw pyiqa musiq six-view mean/100; do not substitute an incomplete-view mean. BRISQUE/NIQE are reference diagnostics only. NIQE float64 uses CPU; other metrics prefer MPS, with logged CPU fallback for unsupported operators.',
        '- Geometry: trimesh process=False; count triangle instances with node transforms. Area <= (maximum model axis span*1e-8)^2 is degenerate. Topology diagnostics temporarily weld coincident UV-seam vertices at relative precision 1e-10; edges with adjacent face count !=2 (including boundaries) are nonmanifold. Input meshes are not changed. Check dimensions of every image referenced by textures rather than trusting metadata.',
        '- Object geometry formula: ' + GEOMETRY_FORMULA,
        '- Scene geometry formula (0–100): 100*(1 - 0.375*min(degenerate_face_ratio/0.01,1) - 0.375*min(nonmanifold_edge_ratio/0.10,1) - 0.25*(1-texture_match_fraction)). Remove the target triangle-count deviation term and normalize remaining original weights proportionally. Thresholds: 1% degenerate faces, 10% nonmanifold edges; adjacent face count !=2 includes boundaries as originally defined.',
        '- Traditional quality formula: ' + QUALITY_FORMULA,
        '- Weights are engineering presets from the original implementation, not general perceptual scores calibrated to human MOS. Object scores are null when required terms are missing, without weight redistribution. Scene removes only the target face-count term and renormalizes remaining weights.',
        '', '## Sol calls and shared concurrency', '',
        '- Import only whitebox_eval.codex.call_codex; model=gpt-6.1-sol, reasoning=medium, images contain six labeled views, timeout=600 seconds.',
        '- asset_eval is serial and uses a cross-process file lock. Retry 502/disconnected streams at most once; internal call_codex retries are disabled. No model substitution or code-based JSON repair.',
        '- The active read-only whitebox batch has nested pools without a shared semaphore; temporary idleness does not reserve a slot. When a batch or other Sol activity is detected, skip the call and mark api_concurrency_unavailable. Do not modify, stop, or throttle that batch. Record missing responses in response_absent.json rather than fabricating them.',
        '', '## Game input character references', '',
        '- Matching: use an explicit 3D object task role (character/player/enemy/npc, etc.) plus image_path, verifying the file is under test_samples. For video, Sol must identify a candidate reference and protagonist region; stop if no match is available, without guessing from names.']
    for game, refs in sorted(inventory['character_references'].items()):
        if game in {r['game'] for r in rows}:
            for ref in refs:
                appendix.append(f"- {game} / {ref['task_id']} / {ref['role']}: `{ref['path']}`")
    appendix += ['', '## Generation context checks (without changing generators)', '',
                 '- Check only exact verbatim inclusion of the complete synopsis in the base task prompt; absence does not establish a semantic lack of world context.',
                 '- Actual object metadata also includes shared_prompt/context_excerpt; video requests also contain GAME CONTEXT. Inspect the base task separately from the prompt actually sent to the service. Locally retained full_context alone does not prove all verbatim content was transmitted.',
                 '```json', json.dumps(inventory['generation_context_audit'], ensure_ascii=False, indent=2), '```',
                 '```json', json.dumps(inventory['generation_context_examples'], ensure_ascii=False, indent=2), '```',
                 '', '## VABench alignment', '',
                 VABENCH['alignment_status'],
                 '', '## Models, dependencies, and devices', '',
                 'See environment.json / requirements.lock.txt for complete versions and models.json for DINO revision/processor; weights are not written into input directories.',
                 'Qwen VL API: qwen3.7-plus via gateway',
                 'Official pyiqa implementation: https://github.com/chaofengc/IQA-PyTorch',
                 'Additional video/audio dependencies are not yet installed; do not fall back to the base environment. video.py/audio.py contain only stage helpers; complete downstream evaluation is not yet implemented or accepted.',
                 '', '## Failures', '']
    appendix += ['', '## Scene packages and provider attribution', '']
    for bundle in inventory.get('scene_bundle_deliveries', []):
        appendix.append(f"- {bundle['task_id']}: `{bundle['archive_path']}`; {bundle['reason']}")
    for r in rows:
        if r['failure_label']:
            appendix.append(f"- {r['task_id']} / {r['provider']}: {r['failure_label']}; " + ' | '.join(r['notes']))
    (out / 'appendix.md').write_text('\n'.join(appendix) + '\n')
    dump(out / 'aggregate.json', {'groups': aggregated, 'metric_coverage': null_counts, 'style_dispersion': dispersion})
    dump(out / 'run.json', metadata)
