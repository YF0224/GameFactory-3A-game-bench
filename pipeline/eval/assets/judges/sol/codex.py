"""Compatibility shim: pipeline.game_eval.sol_whitebox.codex -> pipeline.eval.assets.codex"""
from pipeline.eval.assets.judges.codex import validate_schema, call_codex

# Schema helper constructors used in priority_assets files
def obj(**properties):
    """Create a JSON Schema object definition."""
    return {"type": "object", "properties": properties, "required": list(properties.keys())}

def arr(item_schema):
    """Create a JSON Schema array definition."""
    return {"type": "array", "items": item_schema}

def S(description=""):
    """String schema field."""
    return {"type": "string", "description": description} if description else {"type": "string"}

def N(description=""):
    """Number schema field."""
    return {"type": "number", "description": description} if description else {"type": "number"}

def B(description=""):
    """Boolean schema field."""
    return {"type": "boolean", "description": description} if description else {"type": "boolean"}

def saved_model_response(root, name):
    """Load a previously saved model response JSON by name."""
    import json
    path = root / "model_responses" / f"{name}.json"
    if path.exists():
        return json.loads(path.read_text())
    return None

__all__ = ["validate_schema", "call_codex", "obj", "arr", "S", "N", "B", "saved_model_response"]


# Shared transport for the historical object and CG judges.
import fcntl
import os
import shlex
import subprocess
import time
from pathlib import Path
from pipeline.eval.assets.support.common import OUTPUTS, dump
MODEL = 'gpt-6.1-sol'
def active_api_processes():
    result = subprocess.run(['ps', '-axo', 'pid=,ppid=,command='], capture_output=True, text=True, check=True)
    whitebox = []; sol = []
    for line in result.stdout.splitlines():
        try:
            pid, ppid, command = line.strip().split(None, 2); args = shlex.split(command)
        except ValueError:
            continue
        if 'pipeline.eval.whitebox.batch' in args:
            whitebox.append(int(pid))
        if 'exec' in args and '--model' in args and MODEL in args and any('codex' in Path(a).name for a in args[:2]):
            sol.append({'pid': int(pid), 'ppid': int(ppid)})
    # A wrapper and native binary in the same invocation count once.
    pids = {p['pid'] for p in sol}
    roots = [p for p in sol if p['ppid'] not in pids]
    return {'whitebox_batch_pids': whitebox, 'sol_invocations': roots}


def invoke(root, name, prompt, schema, images):
    (root / 'input').mkdir(parents=True, exist_ok=True)
    OUTPUTS.mkdir(parents=True, exist_ok=True)
    with (OUTPUTS / '.asset_sol.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # asset_eval itself is strictly serial
        snapshot = active_api_processes()
        # The unmodified whitebox pipeline has nested two-worker pools and does
        # not participate in a shared semaphore. A momentarily free slot is NOT
        # a reservation. Defer rather than race it or alter/stop that batch.
        if snapshot['whitebox_batch_pids'] or snapshot['sol_invocations']:
            folder = root / 'model_calls' / name
            folder.mkdir(parents=True, exist_ok=True)
            (folder / 'prompt.txt').write_text(prompt)
            dump(folder / 'schema.json', schema)
            reason = 'api_concurrency_unavailable: uncoordinated whitebox/sol process active; cannot reserve capacity without modifying background batch'
            dump(folder / 'invocation.json', {'status': 'NOT_INVOKED', 'model_requested': MODEL,
                 'failure_label': 'api_concurrency_unavailable', 'reason': reason, 'process_snapshot': snapshot,
                 'images': [str(p) for p in images], 'timeout': 600, 'max_attempts': 2})
            dump(folder / 'response_absent.json', {'reason': 'No API invocation; no response or judgment fabricated.'})
            return None, reason
        os.environ['A3GAME_SOL_REASONING_EFFORT'] = 'medium'
        for attempt in range(2):
            try:
                result = call_codex(root, name=name if not attempt else name + '_network_retry', prompt=prompt,
                                    schema=schema, model=MODEL, images=images, timeout=600, max_attempts=1)
                validate_schema(result, schema)
                return result, None
            except Exception as exc:
                # call_codex internal retries disabled: at most one total retry,
                # and only for 502/connection interruptions, never code-filled output.
                logs = ''
                for p in (root / 'model_calls').glob(f'{name}*/*'):
                    if p.name in ('stderr.log', 'events.jsonl'):
                        with p.open('rb') as f:
                            f.seek(max(0, p.stat().st_size - 32000)); logs += f.read().decode('utf-8', errors='replace')
                transport = any(token in (logs + str(exc)).lower() for token in (
                    '502', 'stream disconnected', 'connection reset', 'stream interrupted', 'connection closed', 'unexpected eof'))
                if attempt == 0 and transport:
                    dump(root / 'model_calls' / 'network_retry_policy.json', {'reason': str(exc), 'retry': 1, 'max_total_attempts': 2})
                    time.sleep(2)
                    continue
                label = 'sol_transport_failure' if transport else 'sol_invalid_response_or_invocation'
                return None, label + ': ' + str(exc)

