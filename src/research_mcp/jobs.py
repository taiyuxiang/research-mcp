"""Bounded batch work. Polling an existing ID never resubmits completed calls."""

import asyncio
import secrets
import time

from .network import Refused
from .session import current

ALLOWED = {'academic_search', 'read_url', 'oa_lookup', 'find_fulltext', 'research_library', 'research_document'}


class Batch:
    def __init__(self, tasks, invoke, max_chars, deadline):
        if not 1 <= len(tasks) <= 20:
            raise Refused('batch_size')
        self.id = secrets.token_hex(12)
        self.tasks = {}
        self.ops = {}
        self.created = time.monotonic()
        specs = []
        for i, task in enumerate(tasks):
            ident = str(task.get('id', i))[:60]
            op = task.get('op', '')
            if not ident or ident in self.ops or op not in ALLOWED:
                raise Refused('invalid_batch_item')
            args = dict(task.get('args') or {})
            args.update({k: v for k, v in task.items() if k not in ('id', 'op', 'args')})
            if op in ('read_url', 'oa_lookup'):
                args['max_chars'] = min(max(1, int(args.get('max_chars', max_chars))), max_chars)
            specs.append((ident, op, args))
            self.ops[ident] = op
        gate = asyncio.Semaphore(3)

        async def worker(name, args):
            async def run():
                async with gate:
                    return await invoke(name, args, wrap=False)

            try:
                return await asyncio.wait_for(run(), timeout=deadline)
            except asyncio.TimeoutError:
                return {'ok': False, 'status': 'timeout'}
            except Exception:
                return {'ok': False, 'status': 'failed'}

        for ident, name, args in specs:
            self.tasks[ident] = asyncio.create_task(worker(name, args))

    def finished(self):
        return all(t.done() for t in self.tasks.values())

    async def snapshot(self, wait, complete=False):
        if wait > 0 and not self.finished():
            await asyncio.wait(
                list(self.tasks.values()),
                timeout=wait,
                return_when=asyncio.ALL_COMPLETED if complete else asyncio.FIRST_COMPLETED,
            )
        results = []
        pending = []
        failed = []
        for ident, task in self.tasks.items():
            row = {'id': ident, 'op': self.ops[ident]}
            if not task.done():
                row['status'] = 'pending'
                pending.append(ident)
            else:
                value = {'ok': False, 'status': 'cancelled'} if task.cancelled() else task.result()
                ok = bool(value.get('ok', True))
                row.update(
                    status='done' if ok else value.get('status', 'failed'), result={'ok': ok, 'data': value}
                )
                if not ok or value.get('coverage_complete') is False:
                    failed.append(ident)
            results.append(row)
        return dict(
            ok=True,
            status='pending' if pending else 'partial' if failed else 'done',
            settled=not pending,
            job_id=self.id,
            results=results,
            pending_ids=pending,
            incomplete_ids=failed,
            coverage_complete=not failed and not pending,
        )

    async def cancel(self):
        for t in self.tasks.values():
            if not t.done():
                t.cancel()
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)
        return await self.snapshot(0)


def register(tasks, invoke, max_chars, deadline):
    jobs = current().jobs
    for key, job in list(jobs.items()):
        if job.finished() and (len(jobs) >= 24 or time.monotonic() - job.created > 1800):
            del jobs[key]
    if len(jobs) >= 24 or sum(not b.finished() for b in jobs.values()) >= 3:
        raise Refused('too_many_jobs')
    job = Batch(tasks, invoke, max(1, min(max_chars, 60000)), max(1, min(deadline, 120)))
    jobs[job.id] = job
    return job


def get(job_id):
    if job_id not in current().jobs:
        raise Refused('job_not_found')
    return current().jobs[job_id]
