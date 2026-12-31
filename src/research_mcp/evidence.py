"""What was read, kept without loss, and the few steps that carry the conclusion.

The program compares strings, pages and dates. Whether a passage supports a sentence is for a reader to judge.
"""

import json
import re
import unicodedata

from .flow_rules import LINK, claims, tokens
from .numbers import compare
from .receipts import digest


def prose(text):
    return LINK.sub(lambda m: m[1], str(text or '')).strip()


def canonical(text):
    # Preserve case, signs, percent symbols, decimal points, negation and word order.
    return re.sub(r'\s+', ' ', re.sub('\u00ad\\s*', '', unicodedata.normalize('NFKC', str(text or '')))).strip()


_EAST = '\u3001-\u30ff\u3400-\u9fff\uff00-\uffef'
_SIGNS = str.maketrans(
    {
        '‘': "'",
        '’': "'",
        'ʼ': "'",
        '′': "'",
        '“': '"',
        '”': '"',
        '−': '-',
        '–': '-',
        '—': '-',
        '‐': '-',
        '‑': '-',
    }
)


def matching(text):
    """For looking a passage up: a word broken at the end of a line is whole again, quotes and dashes have one form. Nothing else is loosened."""
    text = re.sub(r'(?<=[^\W\d_])-\s*(?=[^\W\d_])', '', canonical(text).translate(_SIGNS))
    return re.sub(f'(?<=[{_EAST}])\\s+(?=[{_EAST}])', '', text)  # Chinese and Japanese lines break inside words


def pieces(q):
    return [canonical(x) for x in re.split(r'\.{3}|…+', str(q)) if canonical(x)]


def quoted(q, body):
    parts = pieces(q)
    if not parts or len(''.join(parts)) < 3:
        return False
    return ordered([matching(x) for x in parts], matching(body))


def ordered(parts, body):
    start = 0
    for piece in parts:
        pos = body.find(piece, start)
        while pos >= 0:
            end = pos + len(piece)
            if not (
                (piece[0].isdigit() and pos and (body[pos - 1].isdigit() or body[pos - 1] in '.-−'))
                or (piece[-1].isdigit() and (body[end : end + 1].isdigit() or re.match(r'\.\d', body[end:])))
            ):
                start = end
                break
            pos = body.find(piece, pos + 1)
        else:
            return False
    return True


def stable_body(text):
    """Ignore only a whole trailing request counter/time; never an article date or correction.
    The quoted words (including counters, should a reader cite one) are still checked literally."""
    text = str(text or '').rstrip()
    text = re.sub(
        r'(?im)(?:\r?\n){2,}[ \t]*(?:本页访问次数[：:][ \t]*[\d,]+|page generated at[ \t]+\d\d?:\d\d:\d\d[ \t]+UTC)[ \t]*\Z',
        '',
        text,
    )
    return canonical(text)


def source_digest(page):
    if not page or not page.get('text'):
        return ''
    key = (page['text'], tuple(page.get('by_page') or ()), page.get('key', ''))
    cached = page.get('_checked_digest')
    if cached and cached[0] == key:
        return cached[1]
    value = digest(
        json.dumps([stable_body(key[0]), [stable_body(p) for p in key[1]], key[2]], ensure_ascii=False)
    )
    if not page.get('private'):
        page['_checked_digest'] = (key, value)
    return value


_PAGE = re.compile(
    r'(?:第\s*(\d+)(?:\s*[-–—~～至到]\s*(?:第\s*)?(\d+))?\s*页'
    r'|(?:^|\b)(?:pp?|pages?)\.?\s*(\d+)(?:\s*[-–—~～]\s*(\d+))?\b'
    r'|#page=(\d+)\b)',
    re.I,
)


def page_spans(where):
    for a, b, c, d, e in _PAGE.findall(where):
        lo = a or c or e
        hi = b or d or lo
        # Never allocate a range based on untrusted input.
        yield (int(lo), int(hi)) if max(len(lo), len(hi)) <= 5 else (0, 0)


def sentences(text):
    return [
        s.strip() for s in re.split(r'(?<=[。；;！？!?])|(?<=\.)\s+(?=[A-Z])|\n+', str(text or '')) if s.strip()
    ]


def add_findings(note, old, says, rnd):
    """Noting a source again adds to it. Nothing that was noted before is lost because a later summary is shorter."""
    kept = [dict(f) for f in (old or {}).get('findings', [])]
    if old and old.get('says') and not kept:
        kept = [dict(text=s, round=old.get('round', 1)) for s in sentences(old['says'])]
    # Similar wording can reverse the comparison or introduce a single
    # exclusion. Only collapse exact normalized repeats. Do not silently
    # drop the tail of a long finding or everything after finding 40.
    seen = {canonical(f['text']) for f in kept}
    for s in sentences(says):
        token = canonical(s)
        if token and token not in seen:
            kept.append(dict(text=s, round=rnd))
            seen.add(token)
    note['findings'] = kept


def drop_findings(note, which, why):
    """Taking a finding out needs a reason, and the reason stays."""
    rows = note.get('findings', [])
    for ref in which:
        ref = int(ref) if isinstance(ref, str) and ref.strip().isdigit() else ref
        if isinstance(ref, int) and 0 < ref <= len(rows) and rows[ref - 1].get('dropped'):
            continue
        hit = [
            f
            for i, f in enumerate(note.get('findings', []), 1)
            if not f.get('dropped')
            and (ref == i or isinstance(ref, str) and ref.strip() and ref.strip() in f['text'])
        ]
        if len(hit) != 1:
            raise ValueError(
                'drop 写这份材料里那条发现的序号，或只有它才有的一段原文；用 show step=read 看序号'
            )
        hit[0]['dropped'] = why[:300]


def live_findings(note):
    if note.get('findings'):
        return [f['text'] for f in note['findings'] if not f.get('dropped')]
    return [note['says']] if note.get('says') else []


def check_note(note, page, fresh=()):
    """Look every quoted passage up in the page. Passages found earlier stay found when the page cannot be fetched this time."""
    state = page.get('state', 'unobserved')
    parts = pieces(note.get('quote', ''))
    if state not in ('read', 'abstract', 'partial') or not page.get('text'):
        if note.get('checked') and state not in ('dead', 'retracted'):
            note['unreached'] = page.get('why') or state
            return list(fresh)
        note.update(access=state, checked=None, locator='unverified', source='')
        return []
    body = matching(page['text'])
    whole = body + ' \n ' + matching(page.get('abstract', ''))  # the abstract belongs to the same paper
    found = [(whole.find(matching(p)), p) for p in dict.fromkeys(parts) if ordered([matching(p)], whole)]
    lost = [p for p in dict.fromkeys(parts) if p not in {q for _, q in found}]
    note.pop('unreached', None)
    note.pop('pages', None)
    note.pop('page_note', None)
    note.update(
        access=state,
        private=bool(page.get('private')),
        source=source_digest(page),
        quote=' … '.join(p for _, p in sorted(found)) or note.get('quote', ''),
        checked=bool(found) if parts else None,
        locator='passage' if found else 'unverified',
    )
    if not note['private']:
        note['body_id'] = digest(stable_body(re.sub(r'(?im)^\s*\[page\s+\d+\]\s*$', '', page['text'])))
    if found and page.get('by_page'):
        pp = [matching(x) for x in page['by_page']]
        hits = sorted({i + 1 for _, p in found for i, x in enumerate(pp) if x and ordered([matching(p)], x)})
        if hits:
            note.update(pages=hits, locator='page')
            said = [(a, b) for a, b in page_spans(note.get('place', '')) if a]
            if said and not any(a <= n <= b for a, b in said for n in hits):
                note['page_note'] = '原句在第 ' + '、'.join(map(str, hits[:5])) + ' 页'
    return lost


def grounded(n):
    return (
        not (n.get('withdrawal_alert') and not n.get('recheck'))
        and n.get('effect') not in (None, 'none')
        and n.get('access') == 'read'
        and n.get('checked') is True
    )


def stamp(n):
    return digest(
        json.dumps(
            [
                n.get(k)
                for k in (
                    'effect',
                    'source',
                    'quote',
                    'url',
                    'access',
                    'checked',
                    'withdrawal_alert',
                    'recheck',
                )
            ],
            ensure_ascii=False,
        )
    )


def invalidate(run, keys, why):
    dirty = set(keys)
    affected = []
    for row in run.get('load', []):
        if set(row['rests_on']) & dirty or set(row.get('needs', [])) & set(affected):
            affected.append(row['id'])
    if affected:
        run.setdefault('stale', {}).update({i: why for i in affected})
    return affected


def retire_delivery(run):
    run.pop('local_gate', None)
    ticket = run.pop('delivery', None)
    if ticket:
        run.setdefault('delivery_history', []).append(
            {k: v for k, v in ticket.items() if k in ('created', 'state', 'hash', 'observed_hash', 'edition')}
        )


def reopen(run):
    retire_delivery(run)
    for k in ('left', 'told', 'ready', 'completion', 'final_missing', 'checked', 'last_record', 'remaining'):
        run.pop(k, None)


def in_answer(claim, text):
    """The sentence of the answer that a step stands for: word for word, or the one that is clearly meant."""
    body = prose(text)
    if claim and claim in body:
        return claim
    want = set(tokens(claim))
    best, score = '', 0
    for s, _, _ in claims(text):
        s = prose(s).strip()
        have = set(tokens(s))
        share = len(want & have) / max(1, len(want))
        if share > score:
            best, score = s, share
    return best if score >= 0.6 else ''


def parse_load(run, p, text, item):
    """The steps that decide the conclusion: what each one rests on, and why the next one follows from it."""
    rows = []
    bad = []
    known = {}
    raw = p.get('load') if p.get('load') is not None else run.get('load') or []

    def fail(i, msg):
        bad.append(dict(what=i + '：' + msg, hard=True))

    for ix, r in enumerate(raw, 1):
        if not isinstance(r, dict):
            fail('load', '每一步是一个对象')
            continue
        i = str(r.get('id') or f'F{ix}')
        if i in known:
            fail(i, '编号重复')
            continue
        claim = prose(r.get('claim'))
        shown = in_answer(claim, text)
        if not shown:
            fail(i, '答案里没有这一步：' + claim[:60])
            continue
        need = [x for x in r.get('needs') or [] if isinstance(x, str)]
        why = ' '.join(str(r.get('why') or '').split())
        unknown = [
            x
            for x in need
            if x not in {str(q.get('id') or f'F{n}') for n, q in enumerate(raw, 1) if isinstance(q, dict)}
        ]
        if unknown:
            fail(i, 'needs 指向没有的步骤 ' + '、'.join(unknown))
        if need and not why:
            fail(i, '写出 why：为什么从前面几步推得出这一步')
        on = []
        for ref in r.get('rests_on') or []:
            k = ref if ref in run['found'] else item(run, ref)
            if not k or k not in run['found']:
                fail(i, '来源不在这次研究里：' + str(ref)[:60])
                continue
            if (run['notes'].get(k) or {}).get('effect') in (None, 'none'):
                fail(i, run['ids'][k] + ' 还没有用 note 记下读到了什么')
                continue
            if k not in on:
                on.append(k)
        if not on and not need:
            fail(i, '这一步没有依据：写 rests_on（哪份材料）或 needs（前面哪一步）')
        known[i] = row = dict(
            id=i, claim=shown, rests_on=on, needs=need, why=why[:500], without=str(r.get('without') or '')[:500]
        )
        rows.append(row)
    for row in rows:
        reach, todo = [], [row['id']]
        seen = set()
        while todo:
            x = todo.pop()
            if x in seen or x not in known:
                continue
            seen.add(x)
            reach += known[x]['rests_on']
            todo += known[x]['needs']
        row['all_sources'] = list(dict.fromkeys(reach))
    if not rows and not bad:
        fail('load', '写出决定结论的几步（三到五步）：每步凭哪份材料，为什么推得出下一步')
    return rows, bad


def validate(run, p, text, pages, item):
    """Errors that a program can be sure of go to bad; everything that takes reading goes to ask."""
    seen = {}

    def holds(u, q):
        """The same paper often has two addresses: the linked page then holds the passage that was registered from the other one."""
        u = u.split('#')[0]
        if u not in seen:
            seen[u] = matching((pages.get(u) or {}).get('text', ''))
        return any(ordered([matching(x)], seen[u]) for x in pieces(q))

    rows, bad = parse_load(run, p, text, item)
    ask = []
    good = set()
    ids, notes = run['ids'], run['notes']
    linked = {item(run, m[2]) for m in LINK.finditer(text)}
    for row in rows:
        i, claim = (
            row['id'],
            row['claim'],
        )  # only the links inside the sentence itself: a neighbour's link says nothing about it
        urls = [
            u
            for s, links, _ in claims(text)
            if links and (claim in prose(s) or prose(s).strip() in claim)
            for _, u in links
        ]
        keys = {item(run, u) for u in urls} - {''}
        if (
            row['rests_on']
            and keys
            and not keys & set(row['rests_on'])
            and not any(holds(u, notes[k].get('quote', '')) for u in urls for k in row['rests_on'])
        ):
            shut = [
                u for u in urls if (pages.get(u.split('#')[0]) or {}).get('state') != 'read'
            ]  # not opened: nothing certain can be said
            if shut:
                ask.append(
                    dict(
                        what='这句旁边的链接程序没能打开，登记的依据是 '
                        + '、'.join(ids[k] for k in row['rests_on'])
                        + '：确认是同一篇',
                        where=claim[:104],
                    )
                )
            else:
                bad.append(
                    dict(
                        what=i
                        + '：链接挂错来源，这句旁边链的是 '
                        + '、'.join(sorted(ids[k] for k in keys if k in ids))
                        + '，登记的依据是 '
                        + '、'.join(ids[k] for k in row['rests_on']),
                        where=claim[:104],
                        hard=True,
                    )
                )
        elif row['rests_on'] and not set(row['rests_on']) & linked:
            ask.append(dict(what='这一步的依据在答案里没有链接', where=claim[:104]))
        quotes = []
        for k in row['rests_on']:
            n = notes[k]
            if n.get('checked') is False:
                bad.append(
                    dict(
                        what=i + '：' + ids[k] + ' 登记的原句在原文里找不到',
                        where=n.get('quote', '')[:104],
                        hard=True,
                    )
                )
                continue
            if not n.get('quote'):
                ask.append(dict(what=ids[k] + ' 没有登记原句，请自己再对一次', where=claim[:104]))
                continue
            if n.get('access') != 'read':
                ask.append(
                    dict(
                        what=ids[k]
                        + {'abstract': ' 程序只看到摘要', 'partial': ' 程序只看到节选'}.get(
                            n.get('access'), ' 程序没能打开正文'
                        )
                        + '，这一步请自己再对一次原文',
                        where=claim[:104],
                    )
                )
            else:
                good.add(k)
            if n.get('unreached'):
                ask.append(dict(what=ids[k] + ' 这次没能重新打开，沿用先前核过的原句', where=claim[:104]))
            quotes.append(n['quote'])
        if quotes:
            wrong, _ = compare(claim, quotes)
            bad.extend(dict(what=i + '：' + w, where=claim[:104], hard=True) for w in wrong)
    if rows and not bad:
        run['load'] = rows
        if p.get('load') is not None:
            run.pop('stale', None)
    return rows, bad, ask, good
