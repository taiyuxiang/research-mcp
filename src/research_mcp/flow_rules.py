"""What a program can settle by counting and comparing. It never judges wording or meaning.

Whether a search was left open, whether two ways of searching met, whether the answer has
stopped moving, whether a link opens, whether a number stands in its source.
"""

import ast
import math
import re

from . import identity as same

CJK = '\u3400-\u9fff'
OPERATOR = re.compile(
    r'(?i)(?:^|\s)(?:site|inurl|intitle|filetype|author|doi|cache):|https?://|\b10\.\d{4,9}/|\barxiv[: ]?\d{4}\.\d{4,5}'
)
QUOTED = re.compile(r'"([^"]{3,})"|“([^”]{3,})”|《([^》]{2,})》|「([^」]{3,})」')
SMALL = set(
    'a an and are as at be been by can did do does for from has have how if in into is it its many more most not of on one or other over '
    'out own same single so some such than that the their them there these they this to too under up very was were what when where which who why '
    'will with within without would you your ever any all about between across explain explained people person new used using use'.split()
)
UPPER = set(
    'AI AGI ML LLM LLMs GPU CPU IQ DNA RNA UK US USA EU UN GDP PhD CEO API VR AR OCR PDF NASA FDA WHO STEM HIV MRI EEG fMRI English Chinese '
    'American European Western Eastern Asian African Greek Roman Christian Islamic Buddhist Marxist Earth Internet January February March April '
    'May June July August September October November December China Canada America Europe Japan'.split()
)


def tokens(text):
    """Content words of any language: Latin words by their stem, Chinese by pairs of characters."""
    text = str(text or '')
    stem = lambda w: (w[:-1] if len(w) > 3 and w.endswith('s') and not w.endswith('ss') else w)[:6]
    out = [
        stem(w.casefold())
        for w in re.findall(r"[^\W\d_]{2,}", re.sub(f'[{CJK}]', ' ', text))
        if w.casefold() not in SMALL
    ]
    for run in re.findall(f'[{CJK}]{{2,}}', text):
        run = re.sub(
            '有没有|没有人|什么|怎么|为什么|是否|哪些|如何|这个|那个|我们|他们|可以|一个|的|了|吗|呢|和|与|把|被|在|是|过|里|人',
            ' ',
            run,
        )
        out += [part[i : i + 2] for part in run.split() for i in range(max(1, len(part) - 1)) if len(part) > 1]
    return out


def names_in(text, known=''):
    """Words that look like a person's, a book's or a site's name and that the user did not write."""
    known = same.squash(known)
    found = [
        m[0]
        for m in re.finditer(
            r"\b[A-Z][\w'’-]+(?: et al\.?,?| (?:and|&) [A-Z][\w'’-]+)? (?:1[89]|20)\d\d\b", str(text or '')
        )
        if same.squash(m[0].split()[0]) not in known
    ]
    for i, m in enumerate(re.finditer(r"[A-Z][\w'’-]+(?:\s+[A-Z][\w'’-]+)*", str(text or ''))):
        words = m[0].split()
        if len(words) == 1 and (
            m.start() == 0 or words[0] in UPPER or (words[0].isupper() and len(words[0]) <= 5)
        ):
            continue
        if all(w in UPPER for w in words) or same.squash(m[0]) in known:
            continue
        found.append(m[0])
    return found


def fence(query, known=''):
    """Why a query is not an open one, or ''."""
    if OPERATOR.search(query):
        return '限定了网站或编号'
    for q in QUOTED.finditer(query):
        phrase = next(g for g in q.groups() if g)
        if same.squash(phrase) not in same.squash(known):
            return '引了整句或题名'
    if named := names_in(query, known):
        return '带了名字：' + '、'.join(named[:2])
    return ''


def route(query, limited, declared, learned, known=''):
    """plain: the question's own words. learned: words met while reading. memory: anything the AI brought along itself."""
    if limited:
        return 'memory', '限定了网站'
    if not str(query).strip():
        return 'memory', ''
    own = set(tokens(declared)) | set(tokens(known))
    fresh = set(tokens(learned)) - own
    why = fence(query, known + '\n' + learned)
    if why:
        return 'memory', why
    # Another way of saying the question is still open; a query with next to none of its words came from memory.
    words = list(dict.fromkeys(tokens(query)))
    shared = sum(w in own or w in fresh for w in words)
    # Chinese is cut into pairs of characters, so the same share of meaning gives a smaller share of pieces.
    least = 0.1 if sum(bool(re.match(f'[{CJK}]', w)) for w in words) > len(words) / 2 else 0.15
    if words and (shared < min(2, len(words)) or shared < least * len(words)):
        return 'memory', '几乎没有用户的词，也不是读到的'
    return ('learned' if any(w in fresh for w in words) else 'plain'), ''


ROUTE = {'plain': '你的词', 'learned': '读到的新词', 'memory': '凭记忆'}


def compare(found, useful=None):
    """Who found what: only the user's words, only memory, or both."""
    side = {'words': [], 'memory': [], 'both': []}
    for k, f in found.items():
        if useful is not None and k not in useful:
            continue
        open_, mind = any(r in ('plain', 'learned') for r in f['routes']), 'memory' in f['routes']
        if open_ or mind:
            side['both' if open_ and mind else 'words' if open_ else 'memory'].append(k)
    return side


def unseen(side):
    """Descriptive only. Correlated searches give no estimate of unseen literature."""
    a, b, both = (len(side[k]) for k in ('words', 'memory', 'both'))
    if not a and not b and not both:
        return '两路都没有可比较的材料，不能判断覆盖'
    if not both and (not a or not b):
        return '只有一路有材料，不能估计漏掉了多少'
    return f'两路共 {a + b + both} 份不同材料，交集 {both} 份；可能共享盲区，不据此判断搜全'


def settled(rounds, need=2):
    """Has the answer stopped moving? A round counts only if it really looked for something new."""
    still = 0
    for r in reversed(rounds):
        if r['moved'] or not r.get('eligible', False):
            if r['moved'] and r.get('by_other'):
                need = 1  # it had already settled once; one more quiet round confirms the correction
            break
        still += 1
    if still >= need:
        return (
            True,
            f'连续{still}轮有效检索未改变判断' if need > 1 else '没参与的 AI 改过以后，再找一轮也没有变',
        )
    if not rounds:
        return False, '还没有记下第一轮的答案'
    last = rounds[-1]
    if last['moved']:
        return False, '这一轮答案还在变'
    if not last.get('eligible', False):
        return False, last.get('why_invalid') or '缺有效的新检索或复查记录，不算稳定轮'
    return False, '答案这一轮没变，再找一轮看看'


# ---- the finished text -------------------------------------------------

LINK = re.compile(r'\[([^\[\]]{1,400})\]\((https?://[^)\s]+)\)')
SENTENCE = re.compile(r'(?<=[。！？!?；;])\s*|(?<=\.)\s+(?=[A-Z\u3400-\u9fff\x00])|\n+')
MEASURE_UNIT = (
    '个百分点|个基点|毫秒|秒钟|分钟|小时|个月|星期|千克|公斤|毫克|千米|公里|'
    '美元|加元|欧元|家|台|件|所|人|名|例|次|份|只|吨|元|克|米|周|天|秒|‰'
)
UNIT = '万亿|万|亿|倍|%|％|' + MEASURE_UNIT
NUMBER = re.compile(
    r'(?<![a-zA-Z0-9_.])(?<![A-Za-z]-)(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![a-zA-Z0-9_])\s*(?:' + UNIT + ')?'
)
PLACE = re.compile(
    r'第\s*[\d、,，–-]+\s*(?:页|章|节|段|条|行|步|轮|卷|版|届|次|位|名|题|问|代)|(?:表|图|公式|附录|脚注|实验|研究)\s*[A-Z]?\d+(?:\.\d+)*|\bpp?\.\s*\d+|\b(?:Table|Figure|Fig\.|Section|Chapter|Appendix)\s*\d+(?:\.\d+)*',
    re.I,
)
CLOCK = re.compile(
    r'(?:公元)?前?\s*\d{3,4}\s*(?:年|(?:到|至|–|—|-|~|～)\s*\d{3,4}\s*年)(?:\s*\d{1,2}\s*月)?(?:\s*\d{1,2}\s*日)?|公元前?\s*\d{1,2}\s*年|\d{1,2}\s*月(?:\s*\d{1,2}\s*日)?|\d{1,2}:\d{2}'
)
COUNTED = r'\s?(?:人|个|篇|名|次|元|美元|欧元|加元|份|家|项|条|例|只|公里|千米|米|吨|克|毫秒|秒|分|小时|天|字|词|页|种|件|台|块|瓦|度|所|座|位|对|组|场|本|代|轮|步)'
EXTREME = re.compile(
    r'最(?:高|低|大|小|早|晚|快|慢|长|短|强|弱)(?!程度|限度|化|近|的?\s*\d|的那)|唯一|首次|第一个(?!实验|研究|例子|问题|原因|理由|版本|部分|阶段|条件|数|办法|步)|\b(?:highest|lowest|largest|smallest|earliest|only|first)\b'
)
NOW = re.compile(r'今天|现在|目前|如今|当前|眼下|最近几年|\btoday\b|\bcurrently\b')
CHART = re.compile(
    r'(?i)/grapher/|/explorers?/|/charts?/|/series/|/dataviz|/indicator/|datawrapper|flourish|public\.tableau|statista\.com|tradingeconomics'
)
RANGE = re.compile(r'(?i)confidence interval|credible interval|\bCI\b|±|\bstandard error\b|置信区间|误差')


def plain_number(text):
    text = text.strip().replace(',', '').replace('％', '%')
    m = re.fullmatch(r'(\d+(?:\.\d+)?)\s*(' + UNIT + ')?', text)
    return (float(m[1]), m[2] or '') if m else None


# The scales in which a source may print the same amount: 3.78 亿 is 378 million or 0.378 billion.
SCALES = {
    '个百分点': (1,),
    '': (1,),
    '倍': (1,),
    '%': (1, 0.01),
    '万': (1, 1e4, 10, 0.01),
    '亿': (1, 1e8, 100, 0.1),
    '万亿': (1, 1e12, 1000),
}
SCALES.update({name: (1,) for name in MEASURE_UNIT.split('|')})


def in_text(value, unit, text):
    """Is the number in the text, at the precision that the answer states it?"""
    if not math.isfinite(value):
        return False
    digits = (
        len(repr(value).split('.')[1].split('e')[0])
        if not float(value).is_integer() and '.' in repr(value)
        else 0
    )
    for scale in SCALES[unit]:
        form = value * scale
        whole = f'{form:,.0f}' if abs(form - round(form)) < 1e-9 else f'{form:.10g}'
        for s in {whole, whole.replace(',', '')}:
            if re.search(r'(?<![\d.])' + re.escape(s) + r'(?:\.0+)?(?!\d|\.\d)', text):
                return True
    if digits or value >= 10:
        printed = {
            m[0] for m in re.finditer(r'(?<![\d.])\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\d.])\d*\.?\d+', text)
        }
        for raw in printed:
            try:
                v = float(raw.replace(',', ''))
            except ValueError:
                continue
            if any(abs(v - value * scale) <= 0.5 * 10**-digits * scale * (1 + 1e-9) for scale in SCALES[unit]):
                return True
    return False


_ONES = {
    w: i
    for i, w in enumerate(
        'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split()
    )
}
_TENS = {w: i * 10 for i, w in enumerate('twenty thirty forty fifty sixty seventy eighty ninety'.split(), 2)}
_SPELLED = re.compile(
    r'\b(?:(?:' + '|'.join([*_TENS, *_ONES]) + r'|hundred|thousand)(?:[\s-]+(?:and\s+)?|\b))+', re.I
)
_CHINESE = re.compile(r'[一二两三四五六七八九十百千]{2,}')


def digits(text):
    """The same text with numbers that it spells out (Sixty, 六十) repeated in figures at the end."""
    out = []
    for m in _SPELLED.finditer(text):
        total = part = 0
        for w in re.findall(r'[a-z]+', m[0].casefold()):
            if w in _ONES:
                part += _ONES[w]
            elif w in _TENS:
                part += _TENS[w]
            elif w == 'hundred':
                part = max(1, part) * 100
            elif w == 'thousand':
                total += max(1, part) * 1000
                part = 0
        if total + part >= 10:
            out.append(str(total + part))
    for m in _CHINESE.finditer(text):
        total = part = 0
        for c in m[0]:
            if c in '十百千':
                total += max(1, part) * {'十': 10, '百': 100, '千': 1000}[c]
                part = 0
            else:
                part = '一二三四五六七八九'.find(c) + 1 if c != '两' else 2
        if any(c in '十百千' for c in m[0]) and total + part >= 10:
            out.append(str(total + part))
    return text + ('\n' + ' ; '.join(dict.fromkeys(out)) if out else '')


def linked_layout(text):
    """A table directly introduced by an attributed caption belongs to that caption."""
    return re.sub(
        r'(?m)^([^\n]*\[[^\]\n]+\]\(https?://[^)\s]+\)[^\n]{0,80}[:：])\s*\n+(?=\s*\|[^\n]*\|\s*\n\s*\|[ :|-]+\|)',
        r'\1\n',
        text,
    )


def claims(text):
    """Sentences with their own links and the links of their paragraph. An address is never split."""
    text = linked_layout(re.sub(r'```.*?```', '\n', text, flags=re.S))
    # Marks of the client, links that are not web pages, and bare numbered headings carry no claim.
    text = re.sub(r'(?m)^:client-.*$|^(?:\s*#+\s*)?\s*\d+(?:\.\d+)*[.)、．]\s+', '', text)
    text = re.sub(r'\[([^\[\]]+)\]\((?!https?://)[^)]+\)', r'\1', text)
    for paragraph in re.split(r'\n\s*\n', text):
        kept = []
        body = LINK.sub(lambda m: kept.append(m[0]) or f'\x00{len(kept) - 1}\x00', paragraph)
        around = [(m[1], m[2]) for m in LINK.finditer(paragraph)]
        for sentence in SENTENCE.split(body):
            if sentence and sentence.strip():
                whole = re.sub('\x00(\\d+)\x00', lambda m: kept[int(m[1])], sentence).strip()
                yield whole, [(m[1], m[2]) for m in LINK.finditer(whole)], around


def numbers(sentence):
    bare = LINK.sub(lambda m: m[1], sentence)
    bare = CLOCK.sub(' ', PLACE.sub(' ', bare))
    for m in NUMBER.finditer(bare):
        got = plain_number(m[0])
        if got and re.fullmatch(r'(?:1[5-9]|20)\d\d', m[0].strip()) and not re.match(COUNTED, bare[m.end() :]):
            continue  # a year
        if got and not (got[0] < 10 and got[0].is_integer() and got[1] == ''):
            yield m[0].strip(), got[0], got[1]


UNITS = {
    '个月': 'month',
    '年': 'year',
    '天': 'day',
    '周': 'week',
    '小时': 'hour',
    '分钟': 'minute',
    '秒': 's',
    '倍': r'(?:-?\s*fold|×|x\b|times)',
}


def measured(sentence):
    """Small whole numbers with a unit of measure, such as '8 个月': too common to search for, but their error range matters."""
    bare = PLACE.sub(' ', LINK.sub(lambda m: m[1], sentence))
    for m in re.finditer(r'(?<![\d.])(\d)\s*(个月|年|天|周|小时|分钟|秒|倍)', bare):
        yield m[0], float(m[1]), UNITS[m[2]]


def missing_range(source, value, sentence, unit='', close=False):
    """The source's own words, when it gives an error range right beside this number and the answer does not."""
    if re.search(
        r'区间|误差|置信|confidence interval|credible interval|\bCI\b|±|\d\s*(?:%|％)?\s*(?:到|至|–|-|~)\s*\d',
        sentence,
    ):
        return ''
    for s in {f'{value:g}', f'{value:,.0f}' if float(value).is_integer() else f'{value:g}'}:
        for m in re.finditer(
            r'(?<![\d.,])' + re.escape(s) + r'(?:\.0+)?(?!\d|[.,]\d)' + (r'[\s-]{0,2}' + unit if unit else ''),
            source,
        ):
            if re.search(r'[\[(][^\])]{0,20}$', source[max(0, m.start() - 22) : m.start()]):
                continue  # one end of somebody else's range
            if re.match(
                r'\s*(?:%|％)?\s*-?\s*(?:confidence|credible|CI\b|置信|可信)',
                source[m.end() : m.end() + 30],
                re.I,
            ):
                continue  # the level of an interval, not a value
            if close and not re.match(
                r'[\s-]*(?:[A-Za-z]{1,8}\s*)?(?:±|[\[(（]\s*(?:9\d\s*%\s*)?(?:CI\b|confidence|credible|[-−]?\d+(?:\.\d+)?\s*(?:,|–|-|to)\s*\d))',
                source[m.end() : m.end() + 40],
                re.I,
            ):
                continue
            before = re.split(
                r'(?<=[.!?。])\s+(?=[A-Z\u3400-\u9fff])|\n\s*\n', source[max(0, m.start() - 110) : m.start()]
            )[-1]
            after = re.split(r'(?<=[.!?。])\s+(?=[A-Z\u3400-\u9fff])|\n\s*\n', source[m.end() : m.end() + 130])[
                0
            ]
            if re.match(
                r'\s*(?:%|％)?\s*[\[(]\s*[-−]?\d+(?:\.\d+)?\s*(?:%|％)?\s*[,，–-]\s*[-−]?\d+(?:\.\d+)?\s*(?:%|％)?\s*[\])]',
                after,
            ) or RANGE.search(before + m[0] + after):
                return ' '.join((before + m[0] + after).split())[:260]
    return ''


def arithmetic(expression):
    """A result the answer worked out itself, e.g. '(73.889-39.914)/73.889*100' or '1.3e9*(5.76e23/8.64e19)^0.73/1e8'."""
    text = formula_text(expression)
    return _arithmetic(text)


def formula_text(expression):
    return re.sub(
        r'(\d+(?:\.\d+)?)\s*%',
        r'(\1/100)',
        str(expression or '')
        .replace(',', '')
        .replace('^', '**')
        .replace('×', '*')
        .replace('÷', '/')
        .replace('−', '-'),
    )


def _arithmetic(text):
    if not 0 < len(text) <= 240:
        return None

    def value(node):
        if isinstance(node, ast.Expression):
            return value(node.body)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return -value(node.operand) if isinstance(node.op, ast.USub) else value(node.operand)
        if isinstance(node, ast.BinOp):
            x, y = value(node.left), value(node.right)
            if isinstance(node.op, ast.Pow) and abs(y) <= 60:
                return float(x**y)
            for kind, result in (
                (ast.Add, lambda: x + y),
                (ast.Sub, lambda: x - y),
                (ast.Mult, lambda: x * y),
                (ast.Div, lambda: x / y),
            ):
                if isinstance(node.op, kind):
                    return result()
        raise ValueError('only numbers and + - * / **')

    try:
        return value(ast.parse(text.strip(), mode='eval'))
    except (SyntaxError, ValueError, TypeError, ArithmeticError, RecursionError):
        return None


def figures(value):
    """How many digits carry the number: 0.1 has one, 13.7 has three."""
    return (
        len(f'{value:.10g}'.replace('.', '').strip('0'))
        if not float(value).is_integer()
        else len(str(int(value)).rstrip('0') or '0')
    )


def passages(sentence):
    """Whole phrases that the answer puts in quotation marks as somebody's own words: not single terms, not titles of a few words."""
    bare = LINK.sub(lambda m: m[1], sentence)
    for m in re.finditer(r'“([^“”]{12,})”|「([^「」]{12,})」|(?<![\w"])"([^"\n]{12,})"(?![\w"])', bare):
        said = next(g for g in m.groups() if g)
        cjk = len(re.findall(f'[{CJK}]', said))
        if cjk >= 12 or not cjk and len(re.findall(r"[A-Za-z][\w'’-]*", said)) >= 5:
            yield said, bool(cjk)


def word_for_word(said, text):
    """Are these the words of the page? Case, spaces, line-break hyphens and punctuation do not count; [added words] and … may stand for a gap."""
    parts = [same.squash(x) for x in re.split(r'\.{3}|…+|\[[^\]]*\]', said)]
    parts = [x for x in parts if len(x) > 3]
    body, at = same.squash(text), 0
    for x in parts:
        at = body.find(x, at)
        if at < 0:
            return False
        at += len(x)
    return bool(parts)


def review(text, pages, question='', worked=None, year=0):
    """Compare the finished text with the pages it links to. pages: url without fragment -> dict(state, text, by_page, title, key, year)."""
    fix, look = [], []
    worked = {plain_number(str(k)): arithmetic(v) for k, v in (worked or {}).items() if plain_number(str(k))}
    pages = {
        u: dict(p, text=digits(p['text'] + '\n' + (p.get('abstract') or ''))) if p.get('text') else p
        for u, p in pages.items()
    }
    page = lambda url: pages.get(url.split('#')[0]) or {}
    short = lambda s: LINK.sub(lambda m: m[1], s)[:90]
    dead, tied, missed, extreme, dated, ranges = set(), {}, {}, [], [], {}
    for sentence, links, around in claims(text):
        for label, url in links:
            if page(url).get('state') == 'dead' and url not in dead:
                dead.add(url)
                fix.append(dict(what='链接打不开', where=label[:60], url=url))
        works = {}
        for label, url in links:
            works.setdefault(page(url).get('key') or url.split('#')[0], []).append((label, url))
        for rows in works.values():
            if len({r[0] for r in rows}) > 1 and len({r[1].split('#')[0] for r in rows}) > 1:
                look.append(
                    dict(
                        what='几条链接其实是同一篇，别写得像几份证据', where='；'.join(r[0][:30] for r in rows)
                    )
                )
        own = [(u, page(u)) for _, u in links if page(u).get('state') == 'read']
        near = [page(u) for _, u in around if page(u).get('state') == 'read']
        closed = any(page(u).get('state') in ('blocked', 'abstract') for _, u in (links or around))
        for said, chinese in passages(sentence):
            asked = [page(u) for _, u in (links or around)]
            shown_in = [
                p
                for p in asked
                if p.get('state') == 'read'
                and chinese == (len(re.findall(f'[{CJK}]', p['text'])) > 0.1 * len(p['text']))
            ]
            if (
                not shown_in
                or len(shown_in) < len(asked)
                or same.squash(said) in same.squash(question)
                or any(word_for_word(said, p['text']) for p in shown_in)
            ):
                continue
            where = next(
                (u for u, p in pages.items() if p.get('state') == 'read' and word_for_word(said, p['text'])), ''
            )
            fix.append(
                dict(
                    what='引号里的原句不在链接的原文里' + ('，在 ' + where if where else '；转述就去掉引号'),
                    where=said[:90],
                )
            )
        loose = []
        for shown, value, unit in numbers(sentence):
            if not links and in_text(value, unit, question):
                continue
            made = worked.get((value, unit))
            if made is not None:
                off = 0.5 * 10 ** -(len(repr(value).split('.')[1]) if not value.is_integer() else 0)
                # The sum may be written in the unit of the text (4850 亿) or in full (4.85e11).
                slack = 0.05 if re.search(r'约|左右|差不多|将近|接近|上下|roughly|about', sentence) else 0.005
                if not any(abs(made - value * s) <= max(slack * abs(value * s), off * s) for s in SCALES[unit]):
                    fix.append(dict(what=f'算式得 {made:g}，文中写 {shown}', where=short(sentence)))
                continue
            for u in {u.split('#')[0] for u, _ in own}:
                tied[u] = tied.get(u, 0) + 1
            home = next(((u, p) for u, p in own if in_text(value, unit, p['text'])), None)
            if not home:
                if not own and any(in_text(value, unit, p['text']) for p in near):
                    continue
                if (
                    own
                    and not closed
                    and not any(CHART.search(u) for _, u in around if u not in {x for x, _ in own})
                ):
                    if CHART.search(own[0][0]) or figures(value) > 1 or unit != '%':
                        missed.setdefault(own[0][0].split('#')[0], []).append((shown, short(sentence)))
                elif figures(value) > 1:
                    loose.append(shown)
                continue
            # Several links of one sentence may point to different pages of the same document: any of them will do.
            here = [
                (re.search(r'#page=(\d+)', u), p.get('by_page') or [])
                for u, p in own
                if in_text(value, unit, p['text'])
            ]
            if all(m and int(m[1]) <= len(b) for m, b in here) and figures(value) >= 2:
                if not any(
                    in_text(value, unit, x) for m, b in here for x in b[max(0, int(m[1]) - 2) : int(m[1]) + 1]
                ):
                    at, by_page = here[0]
                    on = [i + 1 for i, x in enumerate(by_page) if in_text(value, unit, x)][:4]
                    if on:
                        # Two figures may also stand in a picture on the linked page: ask, do not refuse.
                        (fix if figures(value) >= 3 else look).append(
                            dict(
                                what=f'{shown} 不在链接写的第 {at[1]} 页，在第 {"、".join(map(str, on))} 页',
                                where=short(sentence),
                            )
                        )
            if near_range := missing_range(
                home[1]['text'], value, sentence, '', value < 10 and value.is_integer()
            ):
                ranges.setdefault(short(sentence), []).append(
                    (shown, '（本机私有副本，不外传）' if home[1].get('private') else near_range)
                )
        if loose:
            why = (
                '有数字，整段没有链接'
                if not around
                else '这几个数在附近的链接里没找到' + ('（有一条链接没能读到）' if closed else '')
            )
            look.append(dict(what=why + '：' + '、'.join(loose[:4]), where=short(sentence)))
        for shown, value, unit in measured(sentence):
            for _, p in own:
                if near_range := missing_range(p['text'], value, sentence, unit, True):
                    ranges.setdefault(short(sentence), []).append(
                        (shown, '（本机私有副本，不外传）' if p.get('private') else near_range)
                    )
                    break
        if links and EXTREME.search(LINK.sub(lambda m: m[1], sentence)):
            extreme.append(short(sentence)[:44])
        old = [
            int(p['year'])
            for _, p in own
            if year and re.fullmatch(r'\d{4}', str(p.get('year') or '')) and int(p['year']) < year - 3
        ]
        if NOW.search(sentence) and old:
            dated.append(f'{short(sentence)[:40]}（原文 {min(old)} 年）')
    for url, rows in missed.items():
        if CHART.search(url) or (len(rows) >= 3 and len(rows) >= 0.6 * tied[url]):
            # Nearly nothing matches: a chart or a table that is drawn by a script, not a wrong number each time.
            look.append(
                dict(
                    what=f'这一页的文字里，{tied[url]} 个数只对上 {tied[url] - len(rows)} 个，请打开图表或原文核对，不能据此断定数字正确',
                    where='、'.join(r[0] for r in rows[:8]),
                    url=url,
                )
            )
            continue
        for where in dict.fromkeys(r[1] for r in rows):
            fix.append(
                dict(
                    what='、'.join(r[0] for r in rows if r[1] == where)
                    + ' 在链接的原文里没找到；是算出来的就在 worked 里给算式',
                    where=where,
                )
            )
    for where, rows in ranges.items():
        look.append(
            dict(
                what='原文在 ' + '、'.join(dict.fromkeys(r[0] for r in rows)) + ' 旁边给了误差范围，文中没写',
                where=where,
                near=rows[0][1],
            )
        )
    if extreme:
        look.append(
            dict(
                what='说了“最…、唯一、第一”，回头把整列或全文看完，确认没有更极端的',
                where='；'.join(extreme[:4]),
            )
        )
    if dated:
        look.append(dict(what='说的是“现在”，原文是几年前的', where='；'.join(dated[:4])))
    seen = set()
    keep = lambda rows: [r for r in rows if not ((k := (r['what'], r.get('where'))) in seen or seen.add(k))]
    return keep(fix), keep(look)
