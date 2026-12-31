"""Offline acceptance tests. No browser, accounts, real papers, solver install or network access."""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from research_mcp import tools
from research_mcp.network import Network, Refused, safe_addresses
from research_mcp.safety import public
from research_mcp.session import Session

URL = 'https://example.org/study/labels'
QUOTE = 'The median search time fell from 18 seconds to 12 seconds.'
CLAIM = 'the median search time fell from 18 seconds to 12 seconds.'
BODY = 'In the [fictional study](' + URL + '), ' + CLAIM
FINISH = {'text': BODY, 'main_answer': CLAIM, 'load': [{'claim': CLAIM, 'rests_on': [URL]}]}


class Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.s = Session(demo=True)
        self.addCleanup(self.s.close)

    async def call(self, name, **args):
        return await tools.call(self.s, name, **args)

    async def flow(self, action, run='', **kw):
        return await self.call('research_flow', action=action, run=run, payload=kw)

    async def prepare(self, quote=QUOTE, page='p. 2', **extra):
        run = (await self.flow('start', want='How did the median change?', kind='named', **extra))['run']
        await self.call('read_url', url=URL)
        r = await self.flow(
            'note',
            run,
            read=[
                dict(
                    url=URL,
                    quote=quote,
                    effect='supports',
                    place=page,
                    says='The median fell.',
                    limits='The testing order was fixed.',
                )
            ],
            answer='The median fell.',
            moved=True,
        )
        self.assertTrue(r['ok'], r)
        return run

    async def test_contract_and_revision(self):
        run = await self.prepare()
        a = await self.flow('finish', run, **FINISH)
        self.assertTrue(a['deliverable'], a)
        self.assertFalse(a['chat_verified'])
        self.assertEqual(a['exact_reply_sha256'], hashlib.sha256(BODY.encode()).hexdigest())
        self.assertEqual((await self.flow('show', run, step='direct'))['exact_reply'], BODY)
        self.assertFalse((await self.flow('show', run, step='reply', text=BODY + '!'))['ok'])
        self.assertFalse((await self.flow('delivery_check', run))['chat_verified'])
        new = await self.flow('redo', run, **{'from': 'answer', 'change': {}})
        self.assertTrue(new['ok'], new)
        self.assertNotEqual(new['run'], run)
        self.assertFalse((await self.flow('show', run, step='direct'))['ok'])

    async def test_bad_quote_or_page(self):
        for quote, page in [('The median increased to 88 seconds.', 'p. 2'), (QUOTE, 'p. 1')]:
            run = await self.prepare(quote=quote, page=page)
            self.assertFalse((await self.flow('finish', run, **FINISH)).get('deliverable'), page)

    async def test_missing_answer_and_coverage(self):
        run = await self.prepare(asks=['What about order?'])
        final = await self.flow('finish', run, **FINISH)
        self.assertIn('Q1', final['coverage_missing'])
        self.assertFalse(final['deliverable'])
        bad = dict(FINISH, main_answer='Not present', coverage={'Q1': CLAIM})
        self.assertFalse((await self.flow('finish', run, **bad))['deliverable'])
        self.assertFalse((await self.flow('note', run, local_parts=['private']))['ok'])

    async def test_explicit_events(self):
        r = await self.flow(
            'start',
            kind='open',
            want='Which shelf labels help?',
            words={'en': ['shelf labels']},
            overturn='Counterbalanced trials are equal.',
        )
        self.assertEqual(self.s.cursor, 0)
        got = await self.call(
            'research_batch',
            tasks=[
                {'op': 'academic_search', 'query': q} for q in ['shelf labels', 'counterbalanced replication']
            ],
            mode='complete',
        )
        self.assertTrue(got['settled'])
        self.assertEqual((await self.call('research_job', job_id=got['job_id']))['results'], got['results'])
        self.assertTrue((await self.call('research_cancel', job_id=got['job_id']))['settled'])
        res = await self.flow('look', r['run'])
        self.assertEqual(sum(res['searched'].values()), 2)
        self.assertTrue(res['only_your_words'] or res.get('both'))
        self.assertFalse((await self.call('research_batch', tasks=[{'op': 'research_archive'}]))['ok'])

    async def test_correction_and_stale_draft(self):
        run = await self.prepare()
        self.assertTrue((await self.flow('finish', run, **FINISH))['deliverable'])
        token = (await self.flow('update', run))['pending_input']
        self.assertFalse((await self.flow('show', run, step='direct'))['ok'])
        previous = await self.flow(
            'note', run, input_review={'version': 'old', 'action': 'revised', 'targets': ['M']}
        )
        self.assertFalse(previous['ok'])
        corrected = await self.flow(
            'note',
            run,
            input_review={'version': token, 'action': 'added', 'targets': ['Q1']},
            asks=['Was testing order controlled?'],
        )
        self.assertTrue(corrected['ok'], corrected)
        self.assertIn('Q1', (await self.flow('finish', run, **FINISH))['coverage_missing'])

    async def test_changed_source_does_not_reuse_a_seal(self):
        run = await self.prepare()
        self.assertTrue((await self.flow('finish', run, **FINISH))['deliverable'])
        self.s.add_document({'title': 'Correction', 'url': URL, 'pages': ['Different'], 'level': 'body'})
        self.assertFalse((await self.flow('show', run, step='direct'))['ok'])

    async def test_cyclic_dependency_is_not_evidence(self):
        run = await self.prepare()
        loop = [
            dict(id='C1', claim=CLAIM, rests_on=[URL], needs=['C2'], why='depends on C2'),
            dict(id='C2', claim=CLAIM, rests_on=[URL], needs=['C1'], why='depends on C1'),
        ]
        result = await self.flow('finish', run, **dict(FINISH, load=loop))
        self.assertFalse(result['deliverable'])
        self.assertTrue(any('循环' in r['what'] for r in result['fix']))

    async def test_archive_memory(self):
        a = await self.call('research_archive', action='register', records=[{'url': URL}, {'url': URL}])
        self.assertEqual(len({x['record_id'] for x in a['records']}), 1)
        b = await self.call('research_collect', record_id=1)
        self.assertEqual(b['archive_status'], 'memory_only')
        self.assertFalse(b['saved'] or b['file_verified_now'])
        self.assertFalse((await self.call('download_fulltext', record=URL, out_dir='other'))['ok'])
        self.assertFalse(
            (await self.call('research_delivery', action='confirm', ticket='bad', files=['other']))['ok']
        )
        self.assertEqual((await self.call('research_refresh'))['files'], 0)

    async def test_read_pages_and_abstract(self):
        r = await self.call('oa_lookup', identifier=URL, page_range='2')
        self.assertIn(QUOTE, r['text'])
        self.assertNotIn('Every participant', r['text'])
        row = await self.call('research_document', doc=r['doc'], query='paper labels')
        self.assertEqual(row['page_numbers'], [1])
        nearby = await self.call('research_document', doc=r['doc'], query='shelf inventory logistics')
        self.assertFalse(nearby['matched'])
        self.assertTrue(nearby['nearest'] and not nearby['text'])
        self.assertFalse((await self.call('read_url', url=URL, page_range='5'))['ok'])
        a = await self.call('oa_lookup', identifier='https://example.org/study/abstract')
        self.assertFalse(a['body_available'])
        self.assertFalse((await self.call('download_fulltext', record=a['doc']))['ok'])
        self.assertGreater((await self.call('research_library', query='labels'))['total'], 0)
        self.assertTrue((await self.call('find_fulltext', query='labels'))['candidates'])

    async def test_paged_and_isolation(self):
        url = 'https://example.org/long'
        s = self.s
        s.add_document({'title': 'Long', 'level': 'body', 'url': url, 'pages': ['测试' * 20000]})
        r = await self.call('read_url', url=url, max_chars=60000)
        ref = r['research_receipt']['ref']
        offset = 0
        parts = []
        while offset is not None:
            page = await self.call('research_page', ref=ref, path=['text'], start=offset)
            parts.append(page['content'])
            offset = page['next_start']
        self.assertEqual(''.join(parts), '[Page 1]\n' + '测试' * 20000)
        other = Session()
        self.addCleanup(other.close)
        self.assertFalse((await tools.call(other, 'research_page', ref=ref))['ok'])
        self.assertFalse((await self.call('research_page', ref=ref, thread='another'))['ok'])
        self.assertFalse((await self.call('research_page', ref=ref, path=['missing']))['ok'])

    async def test_no_network_on_start_read_or_finish(self):
        s = Session()
        self.addCleanup(s.close)
        with patch('socket.getaddrinfo', side_effect=AssertionError('network')) as dns:
            for name, params in [
                ('academic_search', {'query': 'test', 'sources': 'arxiv'}),
                ('read_url', {'url': URL}),
                ('oa_lookup', {'identifier': '10.0000/demo'}),
                ('research_collect', {'record': URL}),
            ]:
                self.assertFalse((await tools.call(s, name, **params))['ok'])
            self.assertFalse((await self.call('read_url', url=URL, interactive=True))['ok'])
            await self.flow('start', want='Demo?', kind='fact')
            await self.flow('finish', **FINISH)
            dns.assert_not_called()
        self.assertFalse((await self.call('research_proof', variables={}, premises=[], goal='x'))['lean'])

    async def test_private_inputs_rejected_without_echo(self):
        for value in [
            'test' + '@example.invalid',
            'https://example.org/path?token=do-not-forward',
            'file:' + '///private',
            'Bearer ' + 'a' * 30,
            # Synthetic URL userinfo; no account or network access is required.
            'https://' + 'sample:placeholder' + '@' + 'example.invalid/path',
        ]:
            r = await self.call('academic_search', query=value)
            self.assertFalse(r['ok'])
            self.assertNotIn(value, str(r))
        self.assertFalse((await self.call('read_url', url=URL, session='x'))['ok'])
        self.assertNotIn('do-not-forward', json.dumps(await self.call('research_usage')))

    def test_host_scope(self):
        net = Network(True)
        for bad in (
            'http://example.org/',
            'https://localhost/',
            'https://127.0.0.1/',
            'https://example.org/%3Fsession%3Dabc',
            'https://example.org:8899/',
            'https://[::1]/',
        ):
            self.assertFalse(public(bad))
        with self.assertRaises(Refused):
            net._allow('https://example.org/')
        with patch('socket.getaddrinfo', return_value=[(2, 1, 6, '', ('127.0.0.1', 443))]):
            with self.assertRaises(Refused):
                safe_addresses('example.org')

    def test_ambient_state_ignored_and_explicit_catalog(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source = root / 'catalog.json'
            data = [{'url': URL, 'title': 'Demo', 'pages': ['Read only'], 'share': False}]
            source.write_text(json.dumps(data), encoding='utf8')
            with self.assertRaises(ValueError):
                Session(catalog=source)
            data[0]['share'] = True
            source.write_text(json.dumps(data), encoding='utf8')
            with patch.dict(os.environ, {'RESEARCH_DATA_DIR': d, 'RESEARCH_LITERATURE_DIR': d}):
                s = Session()
                self.assertEqual(s.docs, {})
                s.close()
                self.assertEqual(list(root.iterdir()), [source])
            s = Session(catalog=source)
            self.assertEqual(len(s.docs), 1)
            s.close()
            with self.assertRaises(ValueError):
                Session(online=True, catalog=source)
            with self.assertRaises(ValueError):
                Session(workspace=root)
