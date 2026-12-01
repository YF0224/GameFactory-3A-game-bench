"""Drive one job's agent session for up to ``job.max_rounds`` rounds.

Round 1 sends the full task prompt and records the session id. Later rounds
resume it by default; the fresh policy starts a new session with a handoff prompt. A round that was
started counts toward the budget even if it timed out or was interrupted;
re-running the scheduler continues with the next round of the same session.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from .jobs import Job, check_disk, locked, now


def run(job: Job, agent, *, first_prompt: Callable[[], str], next_prompt: Callable[[int], str],
        finished: Callable[[int], bool], cwd: Path, env: dict, round_timeout: int,
        on_done: Callable[[], None] | None = None, dry_run: bool = False,
        before_round: Callable[[], None] | None = None, resume_failed: bool = False,
        session_policy: str = 'resume') -> Job:
    with locked(job):
        # Reload after acquiring ownership: another queue may have advanced this job.
        persisted = Job.load(job.root)
        if persisted:
            job.__dict__.update(persisted.__dict__)
        if job.status == 'done' or (job.status == 'failed' and not resume_failed):
            return job
        def checkpoint(operation):
            if operation is None:
                return
            try:
                return operation()
            except BaseException as exc:
                job.status = 'failed'
                job.notes['error'] = f'{type(exc).__name__}: {exc}'
                job.save()
                raise

        if (job.rounds and job.rounds[-1].get('accepted') and job.rounds[-1].get('exit_code') == 0
                and not job.rounds[-1].get('timed_out')
                and (len(job.rounds) >= job.max_rounds or finished(len(job.rounds)))):
            checkpoint(before_round)
            checkpoint(on_done)
            job.status = 'done'
            job.notes.pop('error', None)
            job.save()
            return job
        if len(job.rounds) >= job.max_rounds:
            job.status = 'failed'
            job.notes['error'] = 'round budget exhausted; recovery cannot reset it'
            job.save()
            return job
        if job.rounds and job.rounds[-1].get('ended_at') is None:
            job.rounds[-1].update(ended_at=None, interrupted=True)      # still counts
        if job.rounds and not job.session_id and session_policy == 'resume':
            job.status = 'failed'
            job.notes['error'] = 'round 1 was interrupted before a session id was recorded; cannot resume'
            job.save()
            return job
        job.status = 'running'
        job.save()
        for n in range(len(job.rounds) + 1, job.max_rounds + 1):
            check_disk(job.root)
            checkpoint(before_round)
            prompt = first_prompt() if n == 1 else next_prompt(n)
            folder = job.round_dir(n)
            folder.mkdir(parents=True, exist_ok=True)
            (folder / 'prompt.txt').write_text(prompt, encoding='utf-8')
            if dry_run:
                job.status = 'prepared'
                job.save()
                return job
            record = {'round': n, 'started_at': now(), 'prompt': str(folder / 'prompt.txt')}
            job.rounds.append(record)
            job.save()
            try:
                if n == 1 or session_policy == 'fresh':
                    result = agent.start(prompt, cwd=cwd, log_dir=folder, timeout=round_timeout, env=env)
                else:
                    result = agent.resume(job.session_id, prompt, cwd=cwd, log_dir=folder,
                                          timeout=round_timeout, env=env)
            except BaseException as exc:
                record.update(ended_at=now(), interrupted=isinstance(exc, (KeyboardInterrupt, SystemExit)),
                              error=f'{type(exc).__name__}: {exc}')
                job.status = 'failed'
                job.notes['error'] = record['error']
                job.save()
                raise
            record.update(ended_at=now(), exit_code=result.exit_code, timed_out=result.timed_out,
                          session_id=result.session_id, error=result.error, completed=result.completed)
            if n == 1 or session_policy == 'fresh':
                job.session_id = result.session_id
            elif result.session_id and result.session_id != job.session_id:
                job.status = 'failed'
                job.notes['error'] = f'round {n} ran in session {result.session_id}, not {job.session_id}'
                job.save()
                return job
            job.save()
            if not job.session_id:
                job.status = 'failed'
                job.notes['error'] = f'no session id after round 1: {result.error or "see agent log"}'
                job.save()
                return job
            checkpoint(before_round)
            if not result.completed or result.timed_out or result.exit_code != 0:
                # Preserve the round and session; do not silently spend more calls on transport failures.
                job.status = 'failed'
                job.notes['error'] = result.error or ('agent timed out' if result.timed_out else 'agent call failed')
                job.save()
                return job
            record['accepted'] = True
            job.save()
            if finished(n):
                break
        checkpoint(on_done)
        job.status = 'done'
        job.notes.pop('error', None)
        job.save()
        return job
