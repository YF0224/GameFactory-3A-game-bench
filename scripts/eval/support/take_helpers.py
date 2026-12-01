"""Evidence receipts shared by the targeted recording command."""
import hashlib
import json
import subprocess
from pathlib import Path
from pipeline.eval.whitebox.core import pipeline
from pipeline.eval.whitebox.core.paths import BENCH, read_json

TAKE_FILES = ('plan.json', 'plan_coverage.json', 'record/actions.jsonl', 'record/frame_index.jsonl',
              'record/event_frame_index.jsonl', 'record/event_trace.jsonl', 'record/state_trace.jsonl',
              'record/engine.log')
JUDGE_CODE = ('pipeline/eval/whitebox/judge/judge.py', 'pipeline/eval/whitebox/core/llm.py', 'pipeline/eval/whitebox/evidence/evidence.py',
              'pipeline/eval/refinement/metrics.py', 'pipeline/eval/whitebox/metrics/_formats.py')


def sha(p: Path) -> str | None:
    if not p.is_file():
        return None
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def input_hashes(out: Path, takes: list[int]) -> dict:
    """Everything the new judge must see unchanged."""
    result = {'input/criteria.json': sha(out / 'input' / 'criteria.json'), 'manifest.json': sha(out / 'manifest.json')}
    frames = {}
    for k in takes:
        for name in TAKE_FILES:
            result[f'takes/{k}/{name}'] = sha(out / 'takes' / str(k) / name)
        result[f'evidence_t{k}.json'] = sha(out / f'evidence_t{k}.json')
        if not (out / f'evidence_t{k}.json').is_file():          # e.g. a state-entry take that was not judged
            continue
        for it in read_json(out / f'evidence_t{k}.json')['items']:
            if it['type'] == 'frame':
                raw = Path(it.get('raw') or it.get('path', ''))
                if raw.is_file() and str(raw) not in frames:
                    frames[str(raw)] = sha(raw)
    result['frames'] = {'count': len(frames),
                        'sha256_of_list': hashlib.sha256(json.dumps(sorted(frames.items())).encode()).hexdigest()}
    return result


def git_rev() -> str | None:
    try:
        return subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=BENCH, capture_output=True, text=True).stdout.strip()
    except OSError:
        return None


def credits(out: Path, rows: list, metrics: dict) -> dict:
    v = pipeline.final_verdicts(out, upto=pipeline.BATCH_MAX_TAKES)
    res = {}
    for r in rows:
        if r['id'] in v and r['mode'] != 'static':
            try:
                res[r['id']] = metrics[r['metric']].credit(r, v[r['id']])
            except ValueError:
                res[r['id']] = None
    return res

