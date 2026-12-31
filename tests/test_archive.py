"""A loopback-only publishing fixture. The production HTTPS policy never permits loopback."""

import hashlib
import http.client
import io
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from research_mcp.network import Response
from research_mcp.session import Session
from research_mcp.tools import call


def sample_pdf():
    doc = PdfWriter()
    doc.add_metadata({'/Title': 'Synthetic archive test'})
    for label in ['First page of fictional article.', 'Last page. Synthetic data only.']:
        page = doc.add_blank_page(width=400, height=200)
        font = DictionaryObject(
            {
                NameObject('/Type'): NameObject('/Font'),
                NameObject('/Subtype'): NameObject('/Type1'),
                NameObject('/BaseFont'): NameObject('/Helvetica'),
            }
        )
        page[NameObject('/Resources')] = DictionaryObject(
            {NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(('BT /F1 12 Tf 25 90 Td (' + label + ') Tj ET').encode('ascii'))
        page[NameObject('/Contents')] = doc._add_object(stream)
    output = io.BytesIO()
    doc.write(output)
    return output.getvalue()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        data = self.server.article if self.path == '/paper' else b'<html>Not a document</html>'
        self.send_response(200)
        self.send_header('Content-Type', 'application/pdf')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def stop(server):
    server.shutdown()
    server.server_close()


class Archive(unittest.IsolatedAsyncioTestCase):
    def test_operator_import(self):
        from research_mcp.ingest import ingest

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            original = root / 'local-name.pdf'
            original.write_bytes(sample_pdf())
            info = ingest(root / 'archive', 'https://example.org/import', original)
            self.assertTrue(info['file_verified_now'])
            self.assertEqual(info['pages'], 2)
            self.assertNotIn(original.name, str(info))
            reader = Session(workspace=root / 'archive')
            try:
                self.assertEqual(reader.find(info['doc'])['source'], 'operator_import')
                self.assertNotIn(original.name, json.dumps(reader.docs))
            finally:
                reader.close()
            self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(), info['sha256'])

    async def test_acquire_confirm_reopen_and_corruption(self):
        origin = 'https://example.org/paper'
        local = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        local.article = sample_pdf()
        t = threading.Thread(target=local.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        t.start()
        self.addCleanup(stop, local)

        def test_transport(url):
            c = http.client.HTTPConnection('127.0.0.1', local.server_port, timeout=3)
            try:
                c.request('GET', '/paper' if url == origin else '/other')
                response = c.getresponse()
                return Response(response.status, response.read(), response.getheader('Content-Type'), url)
            finally:
                c.close()

        with tempfile.TemporaryDirectory() as folder:
            s = Session(workspace=Path(folder), online=True)
            try:
                with patch.object(s.network, 'get', side_effect=test_transport):
                    bad = await call(s, 'download_fulltext', record='https://example.org/misleading.pdf')
                    self.assertFalse(bad['ok'])
                    self.assertEqual(list(Path(folder).glob('*.pdf')), [])
                    original = await call(
                        s, 'download_fulltext', record=origin, purpose='Fictional acceptance test'
                    )
                    self.assertTrue(original['file_verified_now'], original)
                    self.assertEqual(original['sha256'], hashlib.sha256(local.article).hexdigest())
                    self.assertEqual(original['page_count'], 2)
                    self.assertIn('Last page', original['text'])
                    repeated = await call(s, 'research_collect', record_id=original['record_id'])
                    self.assertEqual(repeated['filename'], original['filename'])
                    self.assertEqual(len(list(Path(folder).glob('*.pdf'))), 1)
                    ticket = await call(s, 'research_delivery', action='begin', requested=1)
                    result = await call(
                        s,
                        'research_delivery',
                        action='confirm',
                        files=[original['filename']] * 2,
                        ticket=ticket['ticket'],
                        identity_verified=True,
                    )
                    self.assertTrue(result['complete'])
            finally:
                s.close()
            reader = Session(workspace=Path(folder))
            try:
                row = await call(reader, 'research_document', doc=original['doc'], page=2)
                self.assertIn('Last page', row['text'])
                (Path(folder) / original['filename']).write_bytes(b'not a PDF')
                refreshed = await call(reader, 'research_refresh')
                self.assertEqual(refreshed['unverified'], [original['record_id']])
                status = await call(
                    reader, 'research_archive', action='reconcile', record_id=original['record_id']
                )
                self.assertFalse(status['records'][0]['file_verified_now'])
            finally:
                reader.close()

    async def test_only_explicit_requests(self):
        s = Session(online=True)
        self.addCleanup(s.close)

        def fake(url, provider=False):
            self.assertTrue(provider)
            self.assertTrue(url.startswith('https://api.crossref.org/works?'))
            return Response(
                200,
                json.dumps(
                    {'message': {'items': [{'title': ['A fictional study of labels'], 'DOI': '10.0000/demo'}]}}
                ).encode(),
                'application/json',
                url,
            )

        with patch.object(s.network, 'get', side_effect=fake) as net:
            await call(
                s,
                'research_flow',
                action='start',
                payload={
                    'kind': 'open',
                    'want': 'How are labels read?',
                    'words': {'en': ['labels']},
                    'overturn': 'No difference',
                },
            )
            net.assert_not_called()
            r = await call(s, 'academic_search', query='labels', sources='crossref')
            self.assertEqual(r['result_count'], 1)
            self.assertEqual(net.call_count, 1)
            await call(
                s,
                'research_flow',
                action='finish',
                payload={'text': 'An [unopened reference](https://example.org/x) is not enough.'},
            )
            self.assertEqual(net.call_count, 1)
