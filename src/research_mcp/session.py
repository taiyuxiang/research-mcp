"""Instance-local state. Only an operator-selected, dedicated workspace can persist an archive."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
import threading
import time
from collections import Counter, OrderedDict
from contextvars import ContextVar
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from .network import Network
from .paging import Pages, pack
from .safety import public, sensitive

ACTIVE = ContextVar('instance')


def current():
    return ACTIVE.get()


def verified_root(path):
    if not path.is_absolute() or path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
        raise ValueError('expected a dedicated absolute workspace')
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker = path / '.research-public'
    if not marker.exists():
        if any(path.iterdir()):
            raise ValueError('workspace must start empty')
        with marker.open('x', encoding='ascii', newline='\n') as f:
            f.write('RESEARCH public archive 1\n')
    if marker.is_symlink() or marker.read_bytes() != b'RESEARCH public archive 1\n':
        raise ValueError("not a public workspace")
    return path.resolve()


def safe_child(root, name):
    p = root / name
    if (
        not re.fullmatch(r'[A-Za-z0-9_.-]+', name)
        or p.is_symlink()
        or getattr(p, 'is_junction', lambda: False)()
        or p.resolve().parent != root
        or (p.exists() and (not p.is_file() or p.stat().st_nlink != 1))
    ):
        raise ValueError('unsafe archive target')
    return p


def doi(value):
    raw = re.sub(r'^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)', '', str(value or '').strip(), flags=re.I)
    return raw.lower() if re.fullmatch(r'10\.\d{4,9}/[-A-Za-z0-9_./:;()+]+', raw) else ''


def arxiv(value):
    s = str(value or '').strip()
    match = re.fullmatch(
        r'(?:https?://(?:www\.)?arxiv\.org/(?:abs|pdf|html)/|arxiv:)?(\d{4}\.\d{4,5}(?:v\d+)?)(?:\.pdf)?',
        s,
        re.I,
    )
    return match[1] if match else ''


def identity(s):
    s = str(s or '').strip().split('#')[0]
    if doi(s):
        return 'doi:' + doi(s)
    if arxiv(s):
        return 'arxiv:' + arxiv(s)
    pm = re.fullmatch(r'(?:https?://pubmed\.ncbi\.nlm\.nih\.gov/|pmid:?)?(\d{1,10})/?', s, re.I)
    if pm:
        return 'pmid:' + pm[1]
    pm = re.fullmatch(r'(?:https?://pmc\.ncbi\.nlm\.nih\.gov/articles/|pmcid:?)?(PMC\d+)/?', s, re.I)
    if pm:
        return pm[1].lower()
    return public(s) or s


def info_of(row):
    allowed = (
        'doc',
        'title',
        'url',
        'year',
        'doi',
        'pmid',
        'pmcid',
        'arxiv_id',
        'authors',
        'level',
        'page_count',
        'sha256',
        'status',
        'source',
        'type',
        'fictional',
        'is_retracted',
        'bytes',
    )
    return {k: row[k] for k in allowed if row.get(k) not in (None, '')}


def aliases(row):
    return {
        identity(row.get(k))
        for k in ('doc', 'url', 'doi', 'pmid', 'pmcid', 'arxiv_id', 'requested_url')
        if row.get(k)
    }


def words(t):
    return re.findall(r"[^\W_]+", str(t).casefold())


def matches(q, t, mode='all'):
    query = words(q)
    if not query:
        return True
    if mode == 'phrase':
        return q.casefold() in t.casefold()
    if mode not in ('all', 'any'):
        raise ValueError('invalid query mode')
    return (all if mode == 'all' else any)(part in t.casefold() for part in query)


class Session:
    def __init__(self, *, online=False, hosts=(), workspace=None, catalog=None, demo=False, executables=None):
        if sum(bool(i) for i in (catalog, demo, online)) > 1:
            raise ValueError('profiles are exclusive')
        if hosts and not online:
            raise ValueError('custom hosts require --online')
        if (catalog or demo) and workspace:
            raise ValueError('catalog and demo are memory-only')
        self.mode = 'online' if online else 'demo' if demo else 'catalog' if catalog else 'offline'
        self.network = Network(online, hosts)
        self.executables = dict(executables or {})
        self.pages = Pages()
        self.lock = threading.RLock()
        self.flow_lock = asyncio.Lock()
        self.usage = Counter()
        self.start = time.time()
        self.runs = OrderedDict()
        self.cursor = 0
        self.events = []
        self.jobs = {}
        self.deliveries = {}
        self.docs = {}
        self.index = {}
        self.blobs = OrderedDict()
        self.seen = set()
        self.workspace = verified_root(Path(workspace)) if workspace else None
        name = ':memory:'
        if self.workspace:
            for file in (
                'archive.sqlite',
                'archive.sqlite-journal',
                'archive.sqlite-shm',
                'archive.sqlite-wal',
            ):
                safe_child(self.workspace, file)
            name = self.workspace / 'archive.sqlite'
        self.db = sqlite3.connect(name, timeout=4, check_same_thread=False)
        try:
            if self.workspace and os.name == 'posix':
                os.chmod(name, 0o600)
            self.db.execute('PRAGMA trusted_schema=OFF')
            self.db.execute(
                'CREATE TABLE IF NOT EXISTS records (id integer primary key, ref text unique, item text not null)'
            )
            self.db.execute('CREATE TABLE IF NOT EXISTS documents (id text primary key, item text not null)')
            if self.workspace:
                for (data,) in self.db.execute('SELECT item FROM documents'):
                    self.add_document(json.loads(data))
            if catalog or demo:
                from .tools import private_value

                location = Path(__file__).with_name('fictional.json') if demo else Path(catalog)
                if not location.is_absolute() or location.stat().st_size > 15_000_000:
                    raise ValueError('invalid catalog')
                rows = json.loads(location.read_text('utf-8-sig'))
                if isinstance(rows, dict):
                    rows = rows.get('documents')
                if not isinstance(rows, list) or not 1 <= len(rows) <= 5000:
                    raise ValueError('invalid catalog')
                for source in rows:
                    if not isinstance(source, dict) or source.get('share') is not True:
                        raise ValueError('unapproved catalog item')
                    row = {
                        k: v
                        for k, v in source.items()
                        if k in {'title', 'url', 'doi', 'authors', 'year', 'pages', 'level', 'type', 'abstract'}
                    }
                    if not isinstance(row.get('title'), str) or not row['title'].strip() or private_value(row):
                        raise ValueError("invalid shareable catalog entry")
                    row.update(source=self.mode, fictional=demo, level=row.get('level', 'body'))
                    self.add_document(row)

        except Exception:
            self.db.close()
            raise

    def close(self):
        for job in self.jobs.values():
            for task in job.tasks.values():
                task.cancel()
        self.db.close()

    def latest(self):
        with self.lock:
            return deepcopy(next(reversed(self.runs.values()))) if self.runs else None

    def load_run(self, rid=''):
        with self.lock:
            run = self.runs.get(rid) if rid else self.latest()
            if not run:
                raise ValueError('unknown run in this connection')
            return deepcopy(run)

    def save_run(self, run):
        with self.lock:
            previous = self.runs.get(run['id'])
            if previous is None:
                if len(self.runs) >= 100:
                    raise ValueError('run limit reached; start a fresh server')
                if self.runs:
                    prior = next(reversed(self.runs.values()))
                    prior['last_events'] = self.events_since(prior['since'])
                    prior['frozen'] = True
            elif previous.get('updated') != run.get('updated'):
                raise ValueError('flow changed; read before retrying')
            run['updated'] = time.time_ns()
            self.runs[run['id']] = deepcopy(run)

    def events_since(self, cursor):
        with self.lock:
            return [deepcopy(e) for e in self.events if e['n'] > cursor]

    def event(self, tool, *, query='', hits=(), opened=(), failed=False, route=None):
        with self.lock:
            self.cursor += 1
            item = dict(
                n=self.cursor,
                tool=tool,
                query=query,
                limited=False,
                failed=failed,
                hits=list(hits),
                opened=list(opened),
            )
            if route:
                item['route'] = route
            self.events.append(item)

    def add_document(self, row, raw=None):
        row = dict(row)
        url = public(row.get('url', '')).split('#')[0]
        if not url:
            raise ValueError('public https source URL required')
        pages = row.get('pages', [])
        if not isinstance(pages, list) or not all(isinstance(p, str) for p in pages) or len(pages) > 800:
            raise ValueError('invalid paper')
        if sum(map(len, pages)) > 3_000_000:
            raise ValueError('text limit')
        if row.get('level') == 'body' and not any(p.strip() for p in pages):
            raise ValueError('empty body')
        if row.get('level') not in ('body', 'excerpt', 'abstract', 'metadata'):
            raise ValueError('invalid content level')
        checksum = sha256(raw if raw is not None else pack(pages).encode()).hexdigest()
        key = 'DOC.' + sha256((url + '\n' + str(row.get('sha256', checksum))).encode()).hexdigest()[:24]
        row.update(url=url, doc=key, pages=pages, page_count=len(pages), sha256=row.get('sha256', checksum))
        if raw is not None:
            row.update(bytes=len(raw))
        with self.lock:
            self.docs[key] = row
            for alias in aliases(row):
                if not alias:
                    continue
                earlier = self.docs.get(self.index.get(alias), {})
                if row['level'] == 'body' or earlier.get('level') != 'body' or row.get('is_retracted'):
                    self.index[alias] = key
            if raw is not None:
                self.blobs[key] = raw
                while sum(map(len, self.blobs.values())) > 80_000_000:
                    self.blobs.popitem(last=False)
        return row

    def find(self, ref):
        with self.lock:
            return self.docs.get(self.index.get(identity(ref)))

    def observe(self, row):
        self.seen.add(row['doc'])
        self.event('打开原文', opened=[dict(info_of(row), readable=row['level'] == 'body')])

    def evidence(self, url):
        from .flow_log import key

        d = self.find(url)
        if not d or d['doc'] not in self.seen:
            return dict(state='blocked', key=key(url), why='open_source_first', text='', location=False)
        level = d['level']
        state = (
            'retracted' if d.get('is_retracted') else {'body': 'read', 'excerpt': 'partial'}.get(level, level)
        )
        return dict(
            state=state,
            key=key(url, '', d.get('doi')),
            text='\n'.join(d['pages']) or d.get('abstract', ''),
            year=str(d.get('year') or ''),
            title=d['title'],
            by_page=d['pages'],
            private=False,
            abstract=d.get('abstract', ''),
            location=state == 'read',
            why=self.mode,
            blank=[],
        )

    def record(self, index):
        row = self.db.execute("SELECT item FROM records WHERE id=?", (index,)).fetchone()
        if not row:
            raise ValueError('record not found')
        return json.loads(row[0])

    def register(self, record, purpose=''):
        if not isinstance(record, dict):
            raise ValueError('invalid record')
        row = {
            k: str(record[k])[:1800]
            for k in ('doi', 'url', 'pmid', 'pmcid', 'arxiv_id', 'title', 'year', 'authors', 'purpose')
            if record.get(k)
        }
        if row.get('url') and not public(row['url']):
            raise ValueError('public URL required')
        if row.get('doi') and not doi(row['doi']):
            raise ValueError('invalid doi')
        ref = next((row[k] for k in ('doi', 'arxiv_id', 'pmcid', 'pmid', 'url') if k in row), '')
        if not ref:
            raise ValueError('missing identifier')
        if not (public(ref) or doi(ref) or arxiv(ref) or re.fullmatch(r'(?:PMC)?\d{1,10}', ref, re.I)):
            raise ValueError('bad identifier')
        if purpose:
            row['purpose'] = purpose[:600]
        if sensitive(pack(row)):
            raise ValueError('credential not accepted')
        with self.lock, self.db:
            existing = self.db.execute('select id,item from records where ref=?', (identity(ref),)).fetchone()
            if not existing:
                overlap = [
                    (i, data)
                    for i, data in self.db.execute('select id,item from records')
                    if aliases(json.loads(data)) & aliases(row)
                ]
                if len(overlap) > 1:
                    raise ValueError('conflicting record identities')
                existing = overlap[0] if overlap else None
            if existing:
                old = json.loads(existing[1])
                for k in ('doi', 'pmid', 'pmcid', 'arxiv_id'):
                    if k in old and k in row and identity(old[k]) != identity(row[k]):
                        raise ValueError('identifier mismatch')
                row = {**old, **row}
                idx = existing[0]
            else:
                idx = self.db.execute(
                    "insert into records(ref,item) values(?,?)", (identity(ref), '{}')
                ).lastrowid
                row.update(status='registered')
            row['record_id'] = idx
            self.db.execute('update records set item=? where id=?', (pack(row), idx))
            return row

    def save_document(self, row, record_id):
        record = self.record(record_id)
        if not aliases(row) & aliases(record):
            raise ValueError('source identity mismatch')
        if record.get('doi') and doi(record['doi']) != doi(row.get('doi')):
            raise ValueError('DOI mismatch')
        if row['level'] != 'body' or row.get('is_retracted'):
            raise ValueError('full text required')
        raw = self.blobs.get(row['doc'])
        if row.get('type') == 'pdf' and raw is None:
            if record.get('doc') == row['doc'] and self.verify(record):
                return record
            raise ValueError('refresh original before saving')
        if self.workspace and raw:
            suffix = 'pdf' if row['type'] == 'pdf' else 'html' if row['type'] == 'html' else 'txt'
            dest = safe_child(self.workspace, row['sha256'] + '.' + suffix)
            if not dest.exists():
                with dest.open('xb') as out:
                    if os.name == 'posix':
                        os.fchmod(out.fileno(), 0o600)
                    out.write(raw)
            if sha256(dest.read_bytes()).hexdigest() != row['sha256']:
                raise ValueError('digest mismatch')
            record['filename'] = dest.name
        record.update(
            doc=row['doc'], sha256=row['sha256'], status='archived' if self.workspace else 'memory_only'
        )
        with self.lock, self.db:
            self.db.execute('insert or replace into documents values(?,?)', (row['doc'], pack(row)))
            self.db.execute('update records set item=? where id=?', (pack(record), record_id))
        return record

    def verify(self, record):
        if not self.workspace or not record.get('filename'):
            return False
        name = record['filename']
        if not re.fullmatch(r'[a-f0-9]{64}\.(pdf|html|txt)', name):
            return False
        p = safe_child(self.workspace, name)
        return (
            p.is_file()
            and p.stat().st_size <= 24 * 1024**2
            and sha256(p.read_bytes()).hexdigest() == record.get('sha256')
        )
