"""Inspect or prepare a bounded continuation of a current Stage 3 generation job."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import stage3
from .jobs import Job, locked, now
from .paths import write_json


def inspect(run_dir):
    job = Job.load(Path(run_dir).expanduser().resolve())
    if job is None or job.stage != 'stage3':
        raise ValueError('Expected a Stage 3 .generation/job.json; historical batch receipts are unsupported')
    with locked(job):
        job = Job.load(job.root)
        stage3.verify_job(job)
        used = len(job.rounds)
        can_finalize = bool(used and job.rounds[-1].get('accepted')
                            and (used >= job.max_rounds or stage3.finished(
                                job.root, job.notes['task_ids'], round_number=used, game_id=job.game_id)))
        recoverable = (job.status != 'done' and (used < job.max_rounds or can_finalize)
                       and (used == 0 or bool(job.session_id) or job.notes.get('session_policy') == 'fresh'))
        return {'schema': 'bench.stage3-recovery.v1', 'run_dir': str(job.root),
                'model': job.model, 'game_id': job.game_id, 'run_id': job.run_id,
                'status': job.status, 'used_rounds': used, 'max_rounds': job.max_rounds,
                'remaining_rounds': max(0, job.max_rounds - used), 'recoverable': recoverable,
                'can_finalize_without_agent': can_finalize,
                'session_id': job.session_id, 'session_policy': job.notes.get('session_policy', 'resume')}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir', type=Path, required=True)
    parser.add_argument('--apply', action='store_true', help='write a continuation receipt; no agents or engines are started')
    args = parser.parse_args(argv)
    try:
        result = inspect(args.run_dir)
        if args.apply:
            if not result['recoverable']:
                raise ValueError('No recoverable attempt remains; the existing budget and session are preserved')
            owner = Job.load(args.run_dir)
            with locked(owner):
                # Check current state again under ownership, without nested file locks.
                current = Job.load(owner.root)
                stage3.verify_job(current)
                if len(current.rounds) != result['used_rounds'] or current.status != result['status']:
                    raise ValueError('Job advanced during recovery inspection; inspect it again')
                write_json(owner.control / 'recovery.json', {**result, 'prepared_at': now()})
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result['recoverable'] or result['status'] == 'done' else 2
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    raise SystemExit(main())
