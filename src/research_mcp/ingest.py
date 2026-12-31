"""Optional operator-side import of one shareable PDF. Never exposed as an MCP path tool."""

import argparse
import logging
import sys
from pathlib import Path

from .documents import parse_response
from .network import MAX_BYTES, Response
from .paging import pack
from .safety import public
from .session import Session, doi
from .tools import private_value


def ingest(workspace, source_url, pdf):
    if (
        not public(source_url)
        or private_value(source_url)
        or not pdf.is_absolute()
        or not pdf.is_file()
        or pdf.is_symlink()
        or pdf.stat().st_size > MAX_BYTES
    ):
        raise ValueError('invalid import')
    raw = pdf.read_bytes()
    if not raw.startswith(b'%PDF-'):
        raise ValueError('expected PDF')
    item = parse_response(
        Response(200, raw, 'application/pdf', source_url), source_url, expected=doi(source_url)
    )
    if item['level'] != 'body' or item.get('is_retracted'):
        raise ValueError('not a complete public text')
    # Do not use a local filename or PDF author details as a title.
    item.update(
        source='operator_import',
        title=next(
            (
                s.strip()[:240]
                for s in item['pages'][0].splitlines()
                if len(s.strip()) >= 10 and not private_value(s)
            ),
            'Public document',
        ),
    )
    session = Session(workspace=workspace)
    try:
        doc = session.add_document(item, raw)
        entry = session.register(
            {'url': source_url, 'title': doc['title'], 'doi': doc.get('doi')}, 'operator import'
        )
        saved = session.save_document(doc, entry['record_id'])
        return {
            'ok': True,
            'doc': doc['doc'],
            'sha256': doc['sha256'],
            'pages': doc['page_count'],
            'record_id': saved['record_id'],
            'file_verified_now': session.verify(saved),
        }
    finally:
        session.close()


def main():
    logging.disable(logging.CRITICAL)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--source-url', required=True)
    parser.add_argument('--pdf', type=Path, required=True)
    args = parser.parse_args()
    try:
        print(pack(ingest(args.workspace, args.source_url, args.pdf)))
    except Exception:
        print('Import failed. Check the public link, workspace and readable PDF.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
