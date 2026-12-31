"""Local Markdown citation layout: no network, user data store, or text edits.

A citation may have to follow punctuation. Check detached source labels,
not the mere presence of punctuation. Never move or drop links automatically.
"""

import re

LINK = re.compile(
    r'(?<!!)(?<!\\)\[([^\[\]\n]+)\]\(<?https?://(?:[^()\s<>]|\([^()\s]*\))+>?(?:\s+"[^"\n]*")?\)', re.I
)
CODE = re.compile(r'(\x60+)([^\x60\n]*?)\1')
FENCE = re.compile(r'^\s{0,3}(\x60{3,}|~{3,})')
TOKEN = re.compile(r'\x00(\d+)\x00')
GROUP = re.compile(r'\x00\d+\x00(?:[\s·•、,，;/；&+／]*\x00\d+\x00)*')
BYLINE = re.compile(
    r'(?:^.{0,68}(?:,\s*|，\s*|[（(]|\bet al\.?\s+)(?:19|20)\d{2}[a-z]?[)）]?$|^《[^》]+》$)', re.I
)
GUIDE = (
    '保留网址和原文定位，把能指认依据的短语写进论述。须紧跟前句句末标点时保持原位，'
    '让链接自然接入已有的解释或比较，并核对它确实支持前句。不要只挪标点、删依据或添空话。'
    '指定书目、取件、原样引用、单句已完整且引文位置受限或误报，用 explain 按 where 说明。'
)


def _lines(text):
    fence = None
    for i, line in enumerate(text.splitlines(), 1):
        if fence:
            if line.strip().rstrip(fence[0]) == '' and len(line.strip()) >= len(fence):
                fence = None
            continue
        f = FENCE.match(line)
        if f:
            fence = f[1]
            continue
        if '](http' not in line.lower() and '](<http' not in line.lower():
            continue
        if line.lstrip().startswith((':client-', '<!--')):
            continue
        yield i, CODE.sub('◊', line.replace('\x00', ''))


def _reason(before, after, labels, table):
    before = re.sub(r'^\s*(?:(?:>\s*)+|#{1,6}\s+|(?:[-+•]|\d+[.)、])\s+)*', '', before).strip()
    after = after.strip()
    if after and not re.match(r'^[。！？!?；;.）)】\]”」]', after):
        return ''
    end = before.rstrip('”’"」』）)】 \t')
    if end and end[-1] in '。！？!?；;.…':
        return '句后另挂来源'
    if before.endswith(('（', '(', '【')):
        return '括号内单挂来源'
    if before.endswith(('出处：', '来源：', '参考：', '参考资料：', '参考文献：', '来源:', '出处:')):
        return '另列出处'
    if not before:
        if table and len(labels) == 1 and len(labels[0]) < 56:
            return ''
        if any(len(x) > 50 and re.search(r'[，。；！？,:：;!?]|\.\s', x) for x in labels):
            return '整段论述做成链接'
        # A self-contained short datum followed by punctuation is ambiguous.
        if len(labels) == 1 and after and not BYLINE.fullmatch(labels[0]):
            return ''
        return '来源独占一行' if not table else '表格里只列出处'
    if len(labels) > 1 and not after:
        return '段尾并排列出处'
    if any(BYLINE.fullmatch(x) for x in labels) and (
        before.endswith(('，', ',', '：', ':')) or any(re.search(r'[,，]\s*(?:19|20)\d{2}', x) for x in labels)
    ):
        return '句尾附署名或篇名'
    return ''


def issues(text):
    """One finding per citation cluster. Inspect table cells, not whole rows."""
    for lineno, line in _lines(text):
        found = []

        def replace(m):
            found.append(m[1].strip())
            return f'\x00{len(found) - 1}\x00'

        line = LINK.sub(replace, line).replace('**', '').replace('__', '').replace('~~', '')
        line = re.sub(r'\*(?=\x00\d+\x00)|(?<=\x00)\*', '', line)
        cells = re.split(r'(?<!\\)\|', line)
        for cell in cells:
            for g in GROUP.finditer(cell):
                indices = [int(x) for x in TOKEN.findall(g[0])]
                labels = [found[n] for n in indices]
                reason = _reason(cell[: g.start()], cell[g.end() :], labels, len(cells) > 1)
                if not reason:
                    continue
                loc = f'第{lineno}行第{indices[0] + 1}处'
                yield dict(
                    what=loc + '：' + reason,
                    where=loc + ' ' + (' · '.join(labels))[:84],
                    kind='citation_layout',
                    count=len(labels),
                )


def check(text):
    errors = list(issues(text))
    return dict(
        ok=not errors,
        groups=len(errors),
        links=sum(e['count'] for e in errors),
        fix=errors,
        **({'how': GUIDE} if errors else {}),
    )
