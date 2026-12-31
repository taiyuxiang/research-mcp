"""Bounded, instance-local paging. No transport logs or persistent receipt files."""

import json
import secrets
import time
from collections import OrderedDict
from hashlib import sha256

LIMIT = {'public': 24000}


def pack(data):
    return json.dumps(data, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def bytelength(data):
    return len((data if isinstance(data, str) else pack(data)).encode())


class Pages:
    def __init__(self):
        self.cache = OrderedDict()

    def deliver(self, value):
        n = bytelength(value)
        if n <= LIMIT['public']:
            return value
        ref = secrets.token_urlsafe(18)
        if n > 12_000_000:
            return {'ok': False, 'status': 'request_a_smaller_window'}
        self.cache[ref] = (time.monotonic() + 1800, n, value)
        while len(self.cache) > 48 or sum(a[1] for a in self.cache.values()) > 32_000_000:
            self.cache.popitem(last=False)
        return {
            **{
                k: value[k]
                for k in (
                    'ok',
                    'status',
                    'run',
                    'job_id',
                    'deliverable',
                    'exact_reply_sha256',
                    'doc',
                    'record_id',
                )
                if k in value
            },
            'paged': True,
            'research_receipt': {'ref': ref, 'bytes': n},
            'next_start': 0,
        }

    def page(self, ref, start=0, path=None, limit=30000):
        row = self.cache.get(ref)
        if not row or row[0] < time.monotonic():
            self.cache.pop(ref, None)
            return dict(ok=False, status='receipt_unavailable')
        value = row[2]
        if value.get('deliverable') and value.get('exact_reply'):
            from .flow import _load
            from .reply import unchanged

            try:
                good = unchanged(_load(value['run']), value['exact_reply'])
            except (ValueError, KeyError):
                good = False
            if not good:
                return dict(ok=False, status='stale_reply')
        for k in path or []:
            if isinstance(value, dict) and isinstance(k, str) and k in value:
                value = value[k]
            elif isinstance(value, list) and type(k) is int and 0 <= k < len(value):
                value = value[k]
            else:
                return dict(ok=False, status='unknown_result_field')
        data = value if isinstance(value, str) else pack(value)
        if not 0 <= start <= len(data) or limit < 1:
            return dict(ok=False, status='invalid_page_arguments')
        n = min(limit, 30000, len(data) - start)
        while n > 1 and bytelength(pack(data[start : start + n])) > 20000:
            n = n * 3 // 4
        return dict(
            ok=True,
            ref=ref,
            start=start,
            characters=len(data),
            content=data[start : start + n],
            encoding='text' if isinstance(value, str) else 'json',
            sha256=sha256(data.encode()).hexdigest(),
            next_start=start + n if start + n < len(data) else None,
        )
