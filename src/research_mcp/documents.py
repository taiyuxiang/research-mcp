"""Explicit public lookups; metadata is a lead, a snapshot is not a reviewed claim."""

import re
from io import BytesIO
from urllib.parse import quote, urlsplit

from bs4 import BeautifulSoup
from defusedxml import ElementTree
from pypdf import PdfReader

from . import markup, passages, providers
from .network import Refused
from .safety import public, sensitive
from .session import arxiv, current, doi, identity, info_of, matches


def limit(n, low=1, high=100):
    return max(low, min(high, int(n)))


def listings(query='', mode='all', collection='papers', limit=10, offset=0, type=''):
    state = current()
    if collection not in ('papers', 'body', 'web', 'all', 'local'):
        raise Refused('unknown_collection')
    with state.lock:
        rows = list(state.docs.values())
    result = []
    for row in rows:
        if type and row.get('type') != type:
            continue
        if collection == 'web' and row.get('type') not in ('html', 'web'):
            continue
        text = ' '.join(str(v) for v in info_of(row).values())
        if collection in ('body', 'all') or state.mode in ('catalog', 'demo'):
            text += '\n' + '\n'.join(row['pages'])
        if matches(query, text, mode):
            result.append(info_of(row))
    offset = max(0, offset)
    limit = min(100, max(1, limit))
    return dict(
        ok=True,
        collection=collection,
        total=len(result),
        results=result[offset : offset + limit],
        next_offset=offset + limit if offset + limit < len(result) else None,
    )


def location(row):
    return next(
        (
            public(str(row[k]))
            for k in ('url', 'oa_url', 'pmid', 'openalex_id')
            if row.get(k) and public(str(row[k]))
        ),
        ('https://doi.org/' + doi(row.get('doi'))) if doi(row.get('doi')) else '',
    )


def metadata(row):
    result = {}
    for k, value in row.items():
        if not isinstance(value, (str, int, float, bool)) or value == '':
            continue
        if k in ('oa_url', 'url', 'arxiv_id', 'pmid', 'pdf_url', 'openalex_id') and isinstance(value, str):
            if value.startswith('http://arxiv.org/'):
                value = 'https://' + value[7:]
            if value.startswith('http') and not public(value):
                continue
        if isinstance(value, str) and sensitive(value):
            continue
        result[k] = value
    result['url'] = location(result)
    return result


def search(query, sources='auto', max_results=6, year_from=None, abstract_chars=600):
    obj = current()
    q = ' '.join(query.split())
    if not q or len(q) > 600:
        raise Refused("invalid_query")
    n = limit(max_results, 1, 30)
    if year_from is not None and not 1000 <= year_from <= 3000:
        raise Refused('invalid_year')
    if sources in ('auto', ''):
        sources = 'crossref' if obj.network.online else 'local'
    selected = (
        ['openalex', 'europepmc']
        if sources == 'all'
        else list(dict.fromkeys(re.split(r'[,\s]+', sources.lower().strip())))
    )
    methods = {
        'openalex': providers._academic_openalex,
        'europepmc': providers._academic_europepmc,
        'pubmed': providers._academic_pubmed,
        'arxiv': providers._academic_arxiv,
        'crossref': lambda query, n, year: providers._crossref_search(query, n, year, {}),
    }
    if not selected or set(selected) - set(methods) - {'local'}:
        raise Refused('unsupported_provider')
    if set(selected) - {'local'} and not obj.network.online:
        raise Refused('network_disabled')
    reports = {}
    results = {}
    for key in selected:
        try:
            if key == 'local':
                items = listings(q, mode='any', collection='all', limit=100)['results']
                rows = [r for r in items if not year_from or str(r.get('year', '')) >= str(year_from)][:n]
                warnings = []
            else:
                rows, warnings = methods[key](q, n, year_from)
            items = [metadata(row) for row in rows[:n]]
            for item in items:
                if abstract_chars <= 0:
                    item.pop('abstract', None)
            # Never turn a transport failure into a claim of no results.
            safe_warnings = []
            for warning in warnings:
                http = re.search(r'HTTP\s+\d{3}', str(warning))
                safe_warnings.append(key + ': ' + (http[0] if http else 'incomplete provider response'))
            status = 'partial' if items and warnings else 'failed' if warnings else 'ok' if items else 'empty'
        except (ValueError, TypeError, KeyError, OSError, RuntimeError, AttributeError):
            items = []
            safe_warnings = [key + ': provider unavailable']
            status = 'failed'
        reports[key] = {'status': status, 'cached': False, 'warnings': safe_warnings, 'count': len(items)}
        results[key] = items
    answer = providers._assemble_academic(q, results, reports, limit(abstract_chars, 0, 5000))
    answer['ok'] = any(r['status'] != 'failed' for r in reports.values())
    hits = [r for v in answer['results'].values() for r in v if r.get('url')]
    obj.event('文献检索', query=q, hits=[info_of(x) for x in hits], failed=not answer['coverage_complete'])
    return answer


def pdf_document(data):
    if not data.startswith(b'%PDF-') or b'%%EOF' not in data[-4096:]:
        raise Refused('invalid_pdf')
    try:
        reader = PdfReader(BytesIO(data), strict=False)
        if reader.is_encrypted or not 0 < len(reader.pages) <= 800:
            raise Refused('unsupported_pdf')
        pages = []
        length = 0
        for page in reader.pages:
            text = page.extract_text(extraction_mode='plain').strip()
            length += len(text)
            if len(text) > 180000 or length > 3_000_000:
                raise Refused('text_limit')
            pages.append(text)
        if not any(pages):
            raise Refused('ocr_required')
        title = str((reader.metadata or {}).get('/Title', '') or '').strip()
        if not title:
            title = next((l for p in pages[:2] for l in p.splitlines() if len(l) > 10), 'PDF')
        return title[:500], pages
    except Refused:
        raise
    except Exception:
        raise Refused('invalid_pdf') from None


def parse_response(response, requested, *, expected=''):
    if response.status_code != 200:
        raise Refused('http_' + str(response.status_code))
    b = response.content
    if not b:
        raise Refused('empty_response')
    if b.startswith(b'%PDF-'):
        title, pages = pdf_document(b)
        kind = 'pdf'
    elif response.mime == 'application/pdf' or urlsplit(requested).path.lower().endswith('.pdf'):
        raise Refused('not_a_pdf')
    elif response.mime in ('text/html', 'application/xhtml+xml'):
        doc = BeautifulSoup(response.text, 'html.parser')
        title = markup.flat(doc.title.get_text(' ', strip=True)) if doc.title else ''
        primary = doc.find('article') or doc.find('main') or doc.body
        if not primary or doc.select_one('input[type=password]'):
            raise Refused('login_or_missing_body')
        body = markup.html(primary)
        if len(body) < 65 or re.search(
            r'(?i)just a moment|access denied|sign in to continue|verify you are human|captcha|page not found|robot check',
            title + ' ' + body[:260],
        ):
            raise Refused('blocked_or_incomplete_page')
        pages = [body]
        kind = 'html'
    elif response.mime == 'text/plain':
        pages = [response.text]
        title = pages[0].splitlines()[0][:200]
        kind = 'text'
    elif response.mime in ('application/xml', 'text/xml', 'application/jats+xml'):
        root = ElementTree.fromstring(b)
        body = root.find('.//body')
        if body is None:
            raise Refused('metadata_only')
        pages = [markup.xml(body)]
        title = (
            markup.xml(root.find('.//article-title'))
            if root.find('.//article-title') is not None
            else 'Article'
        )
        kind = 'xml'
    else:
        raise Refused('unsupported_content')
    front = ' '.join(pages[:2])[:9000]
    ar = arxiv(expected or requested)
    if ar and kind == 'pdf':
        match = re.search(r'arXiv\s*:\s*(\d{4}\.\d{4,5}(?:v\d+)?)', front, re.I)
        if not match or (match[1] != ar if 'v' in ar else match[1].split('v')[0] != ar):
            raise Refused('article_identity_unconfirmed')
    cross = doi(expected)
    if cross and cross not in front.casefold():
        raise Refused('article_identity_unconfirmed')
    title = title or urlsplit(response.url).hostname
    host = urlsplit(response.url).hostname
    abstract_only = host in ('pubmed.ncbi.nlm.nih.gov', 'europepmc.org') or (
        host == 'arxiv.org' and '/abs/' in response.url
    )
    if kind == 'html' and re.search(
        r'(?i)purchase access|subscribe to (read|access)|full text unavailable|sign in for full access', front
    ):
        abstract_only = True
    level = (
        'abstract'
        if abstract_only
        else 'excerpt'
        if sum(not p for p in pages) > max(1, len(pages) // 10)
        else 'body'
    )
    return dict(
        title=title,
        pages=pages,
        type=kind,
        level=level,
        source='https',
        url=response.url.split('#')[0],
        requested_url=requested,
        doi=cross,
        arxiv_id=ar,
        is_retracted=bool(re.match(r'(?i)^retracted[: ]|^retraction[: ]|^撤稿声明', title)),
    )


def lookup(ref, fresh=False):
    service = current()
    ref = ref.strip()
    if not fresh and (stored := service.find(ref)):
        return stored
    if not service.network.online:
        raise Refused('not_in_local_collection')
    key = identity(ref)
    expected = ''
    if ar := arxiv(ref):
        url = 'https://arxiv.org/pdf/' + ar
        expected = ar
    elif key.startswith('doi:') and doi(ref):
        value = doi(ref)
        r = service.network.get('https://api.crossref.org/works/' + quote(value, safe='/'), provider=True)
        if r.status_code != 200:
            raise Refused('http_' + str(r.status_code))
        item = r.json()['message']
        if doi(item.get('DOI')) != value:
            raise Refused('doi_mismatch')
        abstract = markup.html(item.get('abstract', '')) if item.get('abstract') else ''
        date = item.get('issued', {}).get('date-parts') or [[]]
        title = (item.get('title') or ['Untitled'])[0]
        year = str(date[0][0]) if date[0] else ''
        return service.add_document(
            dict(
                title=title,
                source='crossref',
                url='https://doi.org/' + value,
                doi=value,
                level='abstract' if abstract else 'metadata',
                year=year,
                abstract=abstract,
                pages=[],
                type='record',
                is_retracted=bool(re.match('retracted|retraction', title, re.I)),
            )
        )
    elif re.fullmatch(r'pmid:\d+', key):
        url = 'https://pubmed.ncbi.nlm.nih.gov/' + key.split(':')[1] + '/'
    elif re.fullmatch(r'pmc\d+', key):
        url = 'https://www.ebi.ac.uk/europepmc/webservices/rest/' + key.upper() + '/fullTextXML'
    elif public(ref):
        url = public(ref).split('#')[0]
    else:
        raise Refused('unsupported_identifier')
    response = service.network.get(url)
    row = parse_response(response, url, expected=expected)
    if re.fullmatch(r'pmc\d+', key):
        xml = ElementTree.fromstring(response.content)
        ids = {
            n.get("pub-id-type"): str(n.text or "").strip() for n in xml.findall(".//article-meta/article-id")
        }
        if str(ids.get("pmcid") or ids.get("pmc") or "").lower().removeprefix("pmc") != key[3:]:
            raise Refused("article_identity_unconfirmed")
        row.update(
            pmcid=key.upper(),
            doi=doi(ids.get('doi')),
            url='https://pmc.ncbi.nlm.nih.gov/articles/' + key.upper() + '/',
        )
    if key.startswith('pmid:'):
        row['pmid'] = key.split(':')[1]
    return service.add_document(row, response.content)


def read_document(row, *, max_chars=15000, search_terms='', page_range='', page=0, start=0, mode='any'):
    pages = row['pages']
    if start < 0 or page < 0 or page > len(pages):
        raise Refused('invalid_page')
    selected = list(range(1, len(pages) + 1))
    if page_range:
        if not re.fullmatch(r'\d{1,4}(?:-\d{1,4})?(?:,\d{1,4}(?:-\d{1,4})?)*', page_range):
            raise Refused('invalid_range')
        chosen = set()
        for pair in page_range.split(','):
            ab = pair.split('-')
            a, b = int(ab[0]), int(ab[-1])
            if not 1 <= a <= b <= len(pages):
                raise Refused('invalid_range')
            chosen.update(range(a, b + 1))
        selected = sorted(chosen)
    if page:
        selected = [page]
    before_filter = selected
    if len(search_terms) > 500:
        raise Refused("term_limit")
    if search_terms:
        selected = [i for i in selected if matches(search_terms, pages[i - 1], mode)]
    suggestions = {}
    if search_terms and not selected and pages:
        source = '\n\n'.join('[Page ' + str(i) + ']\n' + pages[i - 1] for i in before_filter)
        suggestions = {
            'notice': passages.NOTE,
            'nearest': passages.nearest(source, search_terms, min(max_chars, 2500)),
        }
    content = '\n\n'.join('[Page ' + str(i) + ']\n' + pages[i - 1] for i in selected)
    if not pages:
        content = row.get('abstract', '')
    end = start + limit(max_chars, 1, 160000)
    current().observe(row)
    return dict(
        ok=True,
        **info_of(row),
        source_url=row['url'],
        body_available=row['level'] == 'body',
        text=content[start:end],
        page_numbers=selected,
        matched=bool(selected) if search_terms else None,
        total_chars=len(content),
        next_start=end if end < len(content) else None,
        truncated=end < len(content),
        retrieval='snapshot',
        page_count_total=len(pages),
        **suggestions,
    )


def acquire(
    record, record_id=0, purpose='', extract_text=True, max_chars=12000, search_terms='', page_range=''
):
    s = current()
    if record_id:
        target = s.record(record_id)
    elif isinstance(record, dict):
        target = record
    elif isinstance(record, str):
        target = {'identifier': record}
    else:
        raise Refused('missing_record')
    ref = next(
        (
            target[k]
            for k in ('doc', 'identifier', 'arxiv_id', 'pmcid', 'pdf_url', 'oa_url', 'url', 'doi', 'pmid')
            if target.get(k)
        ),
        None,
    )
    if not ref:
        raise Refused('missing_identifier')
    row = lookup(str(ref))
    if row['level'] != 'body' and doi(ref) and s.network.online:
        # Resolve only an exact public identifier with an openly accessible full text.
        loc = search('DOI:"' + doi(ref) + '"', 'europepmc', 3)
        match = next(
            (v for v in loc['results']['europepmc'] if doi(v.get('doi')) == doi(ref) and v.get('pmcid')), None
        )
        if match:
            candidate = lookup(match['pmcid'])
            if doi(candidate.get('doi')) == doi(ref):
                row = candidate
    expected = doi(target.get('doi'))
    if expected and row.get('doi') != expected and expected not in ' '.join(row['pages'][:2]).casefold():
        raise Refused('article_identity_unconfirmed')
    if row['level'] != 'body' or row.get('is_retracted'):
        return dict(ok=False, status='fulltext_unverified', record=info_of(row), saved=False)
    if expected and not row.get('doi'):
        row = dict(row, doi=expected)
    if not record_id:
        record_id = s.register(info_of(row), purpose)['record_id']
    registered = s.save_document(row, record_id)
    answer = read_document(row, max_chars=max_chars, search_terms=search_terms, page_range=page_range)
    if not extract_text:
        answer.pop('text', None)
    answer.update(
        record_id=record_id,
        saved=bool(s.workspace),
        file_verified_now=s.verify(registered),
        archive_status=registered['status'],
        filename=registered.get('filename'),
    )
    return answer
