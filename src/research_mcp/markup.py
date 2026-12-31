"""Use the same text boundaries for HTML reads, archived pages and XML records.

Inline styling is not a word boundary. A block, a line break or a table cell
is a boundary even when a publisher applies no whitespace around its tags.
"""

from __future__ import annotations

import re

from bs4 import BeautifulSoup, Comment, Doctype, NavigableString, ProcessingInstruction, Tag

BLOCKS = set(
    'address article aside blockquote break br caption dd details div dl dt figcaption figure h1 h2 h3 h4 h5 h6 hr li list-item main ol p paragraph pre section summary table tbody td th thead tr ul'.split()
)
HIDE = set('script style noscript iframe form input button nav footer template svg head'.split())
HIDDEN = re.compile(
    r'(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)(?:\s*!important)?\s*(?:;|$)', re.I
)


def hidden(item):
    return (
        item.name in HIDE
        or item.has_attr('hidden')
        or item.get('aria-hidden') == 'true'
        or bool(HIDDEN.search(item.get('style') or ''))
    )


def flat(s):
    return ' '.join(s.split())


def row(values):
    # Preserve blank corners and intermediate empty cells. No column shifts.
    return '| ' + ' | '.join(flat(v) for v in values) + ' |'


def html(node):
    if isinstance(node, str) and not isinstance(node, NavigableString):
        node = BeautifulSoup(node, 'html.parser')
    parts = []
    queue = [node]
    while queue:
        n = queue.pop()
        if isinstance(n, str):
            if not isinstance(n, (Comment, Doctype, ProcessingInstruction)):
                parts.append(str(n))
            continue
        if not isinstance(n, Tag) or hidden(n):
            continue
        name = n.name.split(':')[-1]
        if name == 'tr':
            cells = n.find_all(['td', 'th'], recursive=False)
            if cells:
                parts.extend(('\n', row(html(v) for v in cells), '\n'))
                continue
        if name in BLOCKS:
            parts.append('\n')
            queue.append('\n')
        queue.extend(reversed(n.contents))
    return '\n'.join(x.strip() for x in ''.join(parts).splitlines() if x.strip())


def xml(node):
    def tag(n):
        return n.tag.rsplit('}', 1)[-1].lower() if isinstance(n.tag, str) else ''

    def emit(x, depth):
        if depth > 180:
            raise ValueError('markup nested too deeply')
        name = tag(x)
        if not name or name in ('style', 'script'):
            return ''
        if name == 'tr':
            cells = [i for i in x if tag(i) in ('td', 'th')]
            if cells:
                return '\n' + row(emit(i, depth + 1) for i in cells) + '\n'
        body = [x.text or '']
        for child in x:
            body.extend((emit(child, depth + 1), child.tail or ''))
        text = ''.join(body)
        return '\n' + text + '\n' if name in BLOCKS else text

    return '\n'.join(flat(line) for line in emit(node, 0).splitlines() if line.strip())


def article_blocks(primary):
    """Extract the outermost text blocks; never emit cells a second time as paragraphs."""
    blocks = {
        'p',
        'h2',
        'h3',
        'h4',
        'h5',
        'h6',
        'li',
        'blockquote',
        'figcaption',
        'pre',
        'tr',
        'dt',
        'dd',
        'caption',
    }
    paragraphs = []
    for node in primary.find_all(list(blocks)):
        if any(p.name in blocks for p in node.parents if p is not primary):
            continue
        if any(hidden(p) for p in node.parents):
            continue
        value = html(node) if node.name in ('pre', 'tr') else flat(html(node))
        # Repeated table rows are not duplicates by definition.
        if value and (node.name == 'tr' or not paragraphs or value != paragraphs[-1]):
            paragraphs.append(value)
    return '\n\n'.join(paragraphs)


def document_root(page):
    """Recognize a stand-alone chapter or structured manual, not search results or a menu."""
    frames = page.select(
        'section.ltx_chapter, section[role="doc-chapter"], #documentation-content > #content, main, [role="main"]'
    )
    if not frames:
        return None
    roots = {id(n) for n in frames}
    nodes = [n for n in frames if not any(id(p) in roots for p in n.parents)]
    if len(nodes) != 1:
        return None
    n = nodes[0]
    if n.select_one(
        'article, [role="search"], [role="feed"], .search-results, .pagination, input[type="password"]'
    ):
        return None
    if len(n.select('h2,h3,h4')) < 2 or not (page.find('h1') or n.get('id') == 'content' and n.find('h2')):
        return None
    if not (n.select_one('section[id], h2[id], h3[id]') or n.get('role') == 'doc-chapter'):
        return None
    paragraphs = [
        flat(html(p))
        for p in n.find_all('p')
        if not p.find_parent(['nav', 'aside', 'footer', 'form']) and not hidden(p)
    ]
    if sum(len(p) >= 36 for p in paragraphs) < 3:
        return None
    chars = sum(map(len, paragraphs))
    links = sum(len(flat(a.get_text())) for a in n.select('p a'))
    if chars < 250 or links * 2 >= chars:
        return None
    return n
