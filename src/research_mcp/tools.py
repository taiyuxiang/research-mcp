"""Public tool surface. Connections, source and storage permissions are server options."""

import asyncio
import inspect
import json
import re
import secrets
import time
from urllib.parse import urlencode

from pydantic import TypeAdapter

from . import __version__, documents, flow, jobs, proof
from .network import ARTICLES, METADATA, Refused
from .paging import pack
from .safety import public, sensitive
from .session import ACTIVE, arxiv, current, doi, info_of

TOOLS = {}


def tool(fn):
    TOOLS[fn.__name__] = fn
    return fn


@tool
async def academic_search(
    query: str,
    sources: str = 'auto',
    max_results: int = 6,
    year_from: int | None = None,
    abstract_chars: int = 600,
):
    """Search local data or enabled public providers: crossref, openalex, europepmc, pubmed, arxiv. Hits are not readings."""
    return await asyncio.to_thread(documents.search, query, sources, max_results, year_from, abstract_chars)


def specialist(name, kind):
    if re.fullmatch('NCT[0-9]{8}', name, re.I):
        url = 'https://clinicaltrials.gov/api/v2/studies/' + name.upper()
        level = 'registry'
    elif kind == 'drug' and re.fullmatch(r'[\w .-]{1,80}', name):
        url = 'https://api.fda.gov/drug/label.json?' + urlencode(
            {'search': 'openfda.generic_name:"' + name + '" OR openfda.brand_name:"' + name + '"', 'limit': 1}
        )
        level = 'label'
    elif re.fullmatch(r'W[0-9]{3,16}', name, re.I):
        url = 'https://api.openalex.org/works/' + name.upper()
        level = 'metadata'
    else:
        raise Refused('bad_specialist_identifier')
    r = current().network.get(url, provider=True)
    if r.status_code != 200:
        raise Refused('http_' + str(r.status_code))
    data = r.json()
    if level == 'registry':
        data = data.get('protocolSection', {})
    elif level == 'label':
        data = (data.get('results') or [{}])[0]
    else:
        data = {k: data.get(k) for k in ('id', 'doi', 'title', 'publication_year', 'open_access')}
    return dict(ok=True, level=level, source_url=url, data=data, body_available=False)


@tool
async def oa_lookup(
    identifier: str,
    kind: str = 'auto',
    max_chars: int = 15000,
    search_terms: str = '',
    page_range: str = '',
    fresh: bool = False,
    purpose: str = '',
    interactive: bool = False,
):
    """Read a document, DOI metadata, PMID, PMCID or arXiv text. NCT, OpenAlex ID and kind=drug are registry lookups."""
    if kind == 'drug' or re.fullmatch('(?:NCT[0-9]{8}|W[0-9]{3,16})', identifier, re.I):
        return await asyncio.to_thread(specialist, identifier, kind)
    row = await asyncio.to_thread(documents.lookup, identifier, fresh)
    return documents.read_document(row, max_chars=max_chars, search_terms=search_terms, page_range=page_range)


@tool
async def read_url(
    url: str,
    max_chars: int = 12000,
    search_terms: str = '',
    page_range: str = '',
    fresh: bool = False,
    purpose: str = '',
    interactive: bool = False,
):
    """Open an explicitly supplied catalog URL or permitted HTTPS source."""
    if not public(url):
        raise Refused('unsafe_url')
    row = await asyncio.to_thread(documents.lookup, url, fresh)
    return documents.read_document(row, max_chars=max_chars, search_terms=search_terms, page_range=page_range)


@tool
async def find_fulltext(query: str, max_results: int = 6, source: str = 'auto'):
    """Find candidates. A URL does not establish access, full text or a successful download."""
    if result := current().find(query):
        return dict(ok=True, candidates=[info_of(result)])
    if arxiv(query):
        return dict(
            ok=True, candidates=[{'url': 'https://arxiv.org/pdf/' + arxiv(query), 'arxiv_id': arxiv(query)}]
        )
    if doi(query) and source == 'auto' and current().network.online:
        source = 'europepmc'
    got = await academic_search(query, source, max_results)
    return dict(
        ok=got['ok'],
        candidates=[row for rows in got['results'].values() for row in rows if row.get('url')],
        coverage_complete=got['coverage_complete'],
        source_status=got['source_status'],
    )


@tool
async def download_fulltext(
    record: str | dict,
    out_dir: str = '',
    extract_text: bool = True,
    max_chars: int = 12000,
    search_terms: str = '',
    page_range: str = '',
    purpose: str = '',
    interactive: bool = False,
):
    """Acquire an original. Writes only in the startup workspace. Without a workspace, saved=false."""
    if out_dir:
        raise Refused('workspace_is_fixed')
    return await asyncio.to_thread(
        documents.acquire, record, 0, purpose, extract_text, max_chars, search_terms, page_range
    )


@tool
async def research_collect(
    record: str | dict | None = None, record_id: int = 0, purpose: str = '', interactive: bool = False
):
    """Collect one public work or resume a registered record, without a browser."""
    return await asyncio.to_thread(documents.acquire, record, record_id, purpose)


@tool
async def research_library(
    query: str = '',
    collection: str = 'papers',
    limit: int = 10,
    mode: str = 'all',
    offset: int = 0,
    include_figures: bool = False,
    type: str = '',
):
    """Search this instance only. collection=body includes page text. No directory scanning."""
    if include_figures:
        raise Refused('figures_not_exported')
    return documents.listings(query, mode, collection, limit, offset, type)


@tool
async def research_document(
    doc: str,
    query: str = '',
    page: int = 0,
    start: int = 0,
    mode: str = 'all',
    limit: int = 100,
    purpose: str = '',
):
    """Read a loaded document or locate matching pages. Page numbers start at one."""
    row = current().find(doc)
    if not row:
        raise Refused('unknown_document')
    return documents.read_document(
        row, search_terms=query, page=page, start=start, mode=mode, max_chars=min(limit, 500) * 250
    )


@tool
async def research_batch(
    tasks: list[dict],
    max_chars_per_item: int = 5000,
    mode: str = 'first',
    first_ms: int = 1000,
    deadline_s: float = 32,
    purpose: str = '',
    interactive: bool = False,
):
    """Bounded batch of up to 20 read operations {id,op,...}. Continue pending items using research_job."""
    if mode not in ('first', 'complete'):
        raise Refused('unknown_batch_mode')
    job = jobs.register(tasks, invoke, max_chars_per_item, deadline_s)
    return await job.snapshot(
        min(121, max(1, deadline_s + 1)) if mode == 'complete' else max(0, min(first_ms, 30000)) / 1000,
        mode == 'complete',
    )


@tool
async def research_job(job_id: str, wait_seconds: float = 0, interactive: bool = False):
    """Poll the current job. Does not resubmit work."""
    return await jobs.get(job_id).snapshot(min(40, max(0, wait_seconds)), True)


@tool
async def research_cancel(job_id: str):
    """Stop a batch, retaining completed results. In-flight network requests may finish on a worker."""
    return await jobs.get(job_id).cancel()


@tool
async def research_usage(days: int = 7, scope: str = 'all', include_balances: bool = False, thread: str = ''):
    """Instance counters since start. Does not inspect accounts or host activity."""
    if include_balances or thread or scope not in ('all', 'local', 'session'):
        raise Refused('instance_only')
    s = current()
    visible = {}
    for host, count in s.network.counts.copy().items():
        name = host if host in METADATA | ARTICLES else 'other_allowed_hosts'
        visible[name] = visible.get(name, 0) + count
    return dict(
        ok=True,
        scope='instance_since_start',
        seconds=round(time.time() - s.start, 2),
        tools=dict(s.usage),
        https_by_host=visible,
        flow={
            'runs': len(s.runs),
            'cleared': sum(r.get('completion') in ('ready', 'partial') for r in s.runs.values()),
        },
    )


@tool
async def research_delivery(
    action: str,
    requested: int = 0,
    ticket: str = '',
    files: list[str] | None = None,
    identity_verified: bool = False,
):
    """Begin/status/confirm: count verified archived PDF originals by archive filename after human review."""
    s = current()
    if action == 'begin':
        if not 1 <= requested <= 1000:
            raise Refused('invalid_count')
        ticket = secrets.token_hex(16)
        s.deliveries[ticket] = dict(requested=requested, confirmed=set())
    if ticket not in s.deliveries:
        raise Refused('unknown_ticket')
    entry = s.deliveries[ticket]
    if action == 'confirm':
        if not identity_verified or not files:
            raise Refused('check_identity_first')
        available = {}
        for (raw,) in s.db.execute('select item from records'):
            record = json.loads(raw)
            if record.get('filename', '').endswith('.pdf'):
                available[record['filename']] = record
        if not all(f in available and s.verify(available[f]) for f in files):
            raise Refused('unverified_pdf')
        if len(entry['confirmed'] | set(files)) > entry['requested']:
            raise Refused('too_many_files')
        entry['confirmed'].update(files)
    elif action not in ('begin', 'status'):
        raise Refused('invalid_action')
    return dict(
        ok=True,
        ticket=ticket,
        requested=entry['requested'],
        confirmed=len(entry['confirmed']),
        complete=len(entry['confirmed']) == entry['requested'],
    )


@tool
async def research_archive(
    action: str = 'status',
    records: list[dict] | None = None,
    query: str = '',
    limit: int = 15,
    record_id: int = 0,
    purpose: str = '',
    interactive: bool = False,
):
    """Register, inspect or explicitly collect records. Actions: register, status, why, collect, retry, reconcile."""
    s = current()
    if action == 'register':
        if not records or len(records) > 50:
            raise Refused('need_1_to_50_records')
        return dict(
            ok=True, records=[s.register(row, purpose) for row in records], persistent=bool(s.workspace)
        )
    if action in ('collect', 'retry'):
        return await research_collect(record_id=record_id, purpose=purpose)
    if action == 'why':
        if not purpose.strip():
            raise Refused('missing_purpose')
        return dict(ok=True, record=s.register(s.record(record_id), purpose))
    if action not in ('status', 'reconcile'):
        raise Refused('unknown_archive_action')
    if action == 'reconcile' and not record_id:
        raise Refused('record_id_required')
    if record_id:
        rows = [s.record(record_id)]
    else:
        rows = []
        for (raw,) in s.db.execute('select item from records order by id desc'):
            if query.casefold() in raw.casefold():
                rows.append(json.loads(raw))
            if len(rows) >= min(100, max(1, limit)):
                break
    for record in rows:
        record['file_verified_now'] = s.verify(record)
    return dict(ok=True, records=rows, persistent=bool(s.workspace))


@tool
async def research_refresh(
    target: str = 'library', identifiers: list[str] | None = None, day: str = '', deep: bool = False
):
    """Recheck archive digests, or refresh up to 20 public identifiers with target=metadata."""
    if day or deep:
        raise Refused('no_bulk_crawl')
    if target in ('library', 'archive'):
        s = current()
        records = [json.loads(x[0]) for x in s.db.execute('select item from records')]
        saved = [r for r in records if r.get('filename')]
        return dict(
            ok=True,
            records=len(records),
            files=len(saved),
            unverified=[r['record_id'] for r in saved if not s.verify(r)],
        )
    if target not in ('metadata', 'doi', 'dois') or not identifiers or len(identifiers) > 20:
        raise Refused('specify_identifiers')
    return await research_batch(
        [{'op': 'oa_lookup', 'identifier': identifier, 'fresh': True} for identifier in identifiers],
        mode='complete',
    )


@tool
async def research_health():
    """Inspect version, capabilities and counts; no system paths or environment values."""
    s = current()
    return dict(
        ok=True,
        version=__version__,
        edition='public',
        protocol=14,
        profile=s.mode,
        online=s.network.online,
        persistent_archive=bool(s.workspace),
        documents=len(s.docs),
        proof_tools=sorted(s.executables),
        tools=list(TOOLS),
        capabilities={
            'browser': False,
            'host_history': False,
            'ocr': False,
            'credential_store': False,
            'external_delivery_observation': False,
            'tools_can_select_paths': False,
            'pdf_text': True,
        },
    )


@tool
async def research_proof(variables: dict, premises: list[str], goal: str, model: dict | None = None):
    """Check a typed formula with explicitly configured Z3 and Lean. No executable path or raw program input."""
    return await asyncio.to_thread(proof.verify, variables, premises, goal, model)


@tool
async def research_flow(action: str, run: str = '', payload: dict | None = None, thread: str = ''):
    """Protocol 14: help / start / look / note / finish / show / redo / update / delivery_check. Only observed sources."""
    if thread:
        raise Refused('instance_only')
    return await flow.flow(action, run, payload)


@tool
async def research_page(
    ref: str, start: int = 0, path: list | None = None, limit: int = 30000, thread: str = ''
):
    """Continue a paged receipt using ref, optional path, and next_start."""
    if thread:
        raise Refused('instance_only')
    return current().pages.page(ref, start, path, limit)


def input_schema(fn):
    signature = inspect.signature(fn)
    props = {}
    fixed = {
        'thread',
        'interactive',
        'include_figures',
        'out_dir',
        'include_balances',
        'day',
        'deep',
        'days',
        'scope',
    }
    for name, param in signature.parameters.items():
        if name in fixed:
            continue
        spec = TypeAdapter(param.annotation).json_schema()
        if param.default is not inspect.Parameter.empty:
            spec['default'] = param.default
        props[name] = spec
    return {
        'type': 'object',
        'properties': props,
        'required': [name for name, p in signature.parameters.items() if p.default is inspect.Parameter.empty],
        'additionalProperties': False,
    }


SIGNATURES = {n: inspect.signature(f) for n, f in TOOLS.items()}


def private_value(value):
    if isinstance(value, dict):
        return any(
            re.fullmatch(
                r'(?i)(?:password|access_token|api[-_]?key|cookie|authorization|proxy|impersonate|client_secret|session_id|client_session|user_agent)',
                k,
            )
            or private_value(v)
            for k, v in value.items()
        )
    if isinstance(value, list):
        return any(map(private_value, value))
    if not isinstance(value, str):
        return False
    if sensitive(value):
        return True
    return bool(
        re.search(
            r'(?i)\b[A-Z]:[\\/]|file://|(?:[/\\](?:users|home|appdata)[/\\])|\\\\[A-Za-z0-9_.-]+\\|[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?:\b(?:password|authorization|api[_-]?key|access[_-]?token|sessionid|cookie)\s*[:=]\s*\S+)|(?:sk-|gh[pousr]_|github_pat_)[a-z0-9_-]{18,}|-----BEGIN [ A-Z]*PRIVATE KEY',
            value,
        )
    )


async def invoke(name, args, wrap=True):
    instance = current()
    try:
        if name not in TOOLS:
            return dict(ok=False, status='unknown_tool')
        if len(pack(args)) > 250000 or private_value(args):
            raise Refused('private_or_oversized_input')
        if args.get('interactive'):
            raise Refused('interactive_access_unavailable')
        signature = SIGNATURES[name]
        bound = signature.bind(**args)
        params = {
            k: TypeAdapter(signature.parameters[k].annotation).validate_python(v, strict=True)
            for k, v in bound.arguments.items()
        }
        instance.usage[name] += 1
        result = await TOOLS[name](**params)
        if not isinstance(result, dict):
            raise Refused('unexpected_result')
        if instance.mode == 'demo':
            result['fictional'] = True
        return instance.pages.deliver(result) if wrap and name != 'research_page' else result
    except Refused as exc:
        return dict(ok=False, status=str(exc))
    except (TypeError, KeyError, ValueError, OverflowError, IndexError, RecursionError):
        return dict(ok=False, status='invalid_input_or_unavailable_source')
    except Exception:
        return dict(ok=False, status='operation_failed', detail='No local exception detail is exposed.')


async def call(session, name, /, **kwargs):
    token = ACTIVE.set(session)
    try:
        return await invoke(name, kwargs)
    finally:
        ACTIVE.reset(token)
