"""Search and document events are emitted only by this server instance."""

import re

from . import identity as same
from .safety import public
from .session import current


def key(url='', title='', doi=''):
    ref = re.fullmatch(r'(?:https?://(?:dx\.)?doi\.org/|doi:)?(10\.\d{4,9}/\S+)', str(doi or url).strip(), re.I)
    if ref:
        return 'doi:' + ref[1].lower()
    m = re.search(r'arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,5})', url or '', re.I)
    if m:
        return 'arxiv:' + m[1]
    return same.address(url) or ('title:' + same.squash(title) if title else '')


def here(thread=''):
    return 0


def end(thread=''):
    return current().cursor


def events(thread, since):
    return current().events_since(since)


def _hit(url, title='', doi='', year=''):
    url = public(url) if url else ''
    if not url and doi:
        url = 'https://doi.org/' + doi
    return (
        dict(url=url, title=' '.join(str(title or '').split())[:300], doi=doi or '', year=str(year or ''))
        if url
        else None
    )


def _found(value):
    """Result rows of an academic search, however deep the answer nests them."""
    if isinstance(value, list):
        for v in value:
            yield from _found(v)
    elif isinstance(value, dict):
        if value.get('title') and (
            value.get('doi') or value.get('oa_url') or value.get('url') or value.get('openalex_id')
        ):
            row = _hit(
                value.get('oa_url') or value.get('url') or value.get('openalex_id') or '',
                value['title'],
                value.get('doi') or '',
                value.get('year'),
            )
            if row:
                yield row
            return
        for v in value.values():
            if isinstance(v, (list, dict)):
                yield from _found(v)
