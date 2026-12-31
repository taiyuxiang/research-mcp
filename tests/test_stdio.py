"""End-to-end public protocol test with artificial data and no credentials."""

import json
import sys
import unittest
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

EXPECTED = set(
    """academic_search oa_lookup read_url research_batch research_job research_cancel
find_fulltext download_fulltext research_collect research_usage research_delivery research_library
research_document research_health research_proof research_refresh research_archive research_flow research_page""".split()
)


def command(demo):
    # During a checkout test, import only the unpacked src tree, not the user's configuration.
    src = Path(__file__).resolve().parents[1] / 'src'
    if (src / 'research_mcp').is_dir():
        argv = [
            '-I',
            '-B',
            '-c',
            'import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module("research_mcp",run_name="__main__")',
            str(src),
        ]
    else:
        argv = ['-I', '-B', '-m', 'research_mcp']
    if demo:
        argv += ['--demo']
    return StdioServerParameters(command=sys.executable, args=argv, env={'PYTHONUTF8': '1'})


class Protocol(unittest.IsolatedAsyncioTestCase):
    async def test_all_handlers(self):
        async with stdio_client(command(True)) as (rcv, send), ClientSession(rcv, send) as c:
            init = await c.initialize()
            self.assertEqual(init.serverInfo.version, '7.9.1')
            published = {t.name for t in (await c.list_tools()).tools}
            self.assertEqual(published, EXPECTED)
            seen = set()

            async def ask(name, expected=True, **args):
                seen.add(name)
                r = await c.call_tool(name, args)
                self.assertFalse(r.isError)
                d = r.structuredContent or json.loads(r.content[0].text)
                self.assertEqual(d['ok'], expected, (name, d.get('status')))
                return d

            self.assertFalse((await ask('research_health'))['online'])
            self.assertEqual((await ask('research_flow', action='help'))['protocol'], 14)
            url = 'https://example.org/study/labels'
            await ask('academic_search', query='labels')
            await ask('find_fulltext', query='labels')
            await ask('oa_lookup', identifier=url)
            await ask('read_url', url=url)
            batch = await ask('research_batch', tasks=[{'op': 'read_url', 'url': url}], mode='complete')
            await ask('research_job', job_id=batch['job_id'])
            await ask('research_cancel', job_id=batch['job_id'])
            await ask('research_library', query='shelf')
            await ask('research_document', doc=url, page=1)
            a = await ask('research_archive', action='register', records=[{'url': url}])
            await ask('research_collect', record_id=a['records'][0]['record_id'])
            self.assertFalse((await ask('download_fulltext', record=url))['saved'])
            await ask('research_delivery', action='begin', requested=1)
            await ask('research_refresh')
            await ask('research_usage')
            await ask('research_page', expected=False, ref='not-issued')
            proof = await ask(
                'research_proof',
                expected=False,
                variables={'x': ['Int', 'count']},
                premises=['x>0'],
                goal='x>=1',
            )
            self.assertFalse(proof['lean'])
            self.assertEqual(seen, published)

    async def test_default_empty_offline(self):
        async with stdio_client(command(False)) as (rcv, send), ClientSession(rcv, send) as c:
            await c.initialize()
            h = (await c.call_tool('research_health', {})).structuredContent
            self.assertEqual((h['documents'], h['online'], h['persistent_archive']), (0, False, False))
            self.assertFalse(
                (await c.call_tool('read_url', {'url': 'https://example.org/'})).structuredContent['ok']
            )
