"""What was found out, and whether the user has been told.

The program counts: which findings the answer points to, which pages were opened and never written down, what the
outside checker brought back. Whether something matters is for the writer to say, in one line of left_out.
"""

import re

from . import evidence as evidence
from . import flow_rules as rules
from . import handoff as handoff
from . import identity as same

# A page that only shows its gate, or an address standing in for a title.
GATE = re.compile(
    r'(?i)checking your browser|just a moment|captcha|attention required|access denied|enable javascript|error 40\d'
)
ADDRESS = re.compile(r'https?://[^\s<>"\'（）()，。；、\]]+(?:\([^\s()]*\)[^\s<>"\'（）()，。；、\]]*)*')
THIN = 90  # about two sentences
TO_WRITE = (
    '若 paged=true，预览不是全部材料。用 research_page(ref=research_receipt.ref, start=0)，沿 next_start 读到 null。'
    '对照原问和 asks，先答用户要的，再把 write_from 里有用的新联系讲清楚：谁对谁做了什么、看到什么、几份发现怎样互相补充或冲突，为什么会改变判断。'
    '比较要对准对象、条件、基数和方向。把有用的计算结果和依据、反例及限制写在它们影响的那一句里。'
    '合并重复发现，不逐份堆砌。确实重复或无关的材料在 finish 的 left_out 说明理由；舍弃说明不算已向用户交付，也不能代替回答。'
)


def width(text):
    """Length in Chinese characters; three letters of another script count as one."""
    text = evidence.prose(text)
    own = len(re.findall('[\u3040-\u9fff\uac00-\ud7af]', text))
    return own + len(re.findall(r'[^\W_]', re.sub('[\u3040-\u9fff\uac00-\ud7af]', '', text))) // 3


def _title(run, k):
    for t in ((run['notes'].get(k) or {}).get('title'), run['found'].get(k, {}).get('title')):
        t = ' '.join(str(t or '').split())
        if len(t) > 7 and not GATE.search(t) and not re.match(r'(?i)(?:https?://|www\.|doi:|untitled$)', t):
            return t
    return ''


def _names(run, k):
    """Every title an entry goes by, also without 'Riem et al. 2025' or 'Levine & Weller (2007).' in front."""
    out = []
    for t in ((run['notes'].get(k) or {}).get('title'), run['found'].get(k, {}).get('title')):
        t = ' '.join(str(t or '').split())
        for x in (
            t,
            re.sub(
                r"^[^:：]{0,90}?(?:\bet al\.?,?\s*(?:\(?\d{4}[a-z]?\)?)?|\(\d{4}[a-z]?\)|等人?[，,]?\s*(?:\d{4})?)[\s.,:：，。;-]*",
                '',
                t,
            ),
        ):
            if len(x) > 7 and not GATE.search(x) and not re.match(r'(?i)(?:https?://|www\.|doi:|untitled$)', x):
                out.append(x)
    return list(dict.fromkeys(out))


def _alike(one, other):
    return any(same.alike(a, b) for a in one for b in other)


def _short(text, n):
    text = ' '.join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + '…'


def used(run):
    """Findings that can go into an answer: not set aside, and their passage was not missing from the page."""
    return [
        k
        for k, n in run['notes'].items()
        if n['effect'] != 'none'
        and n.get('checked') is not False
        and k in run['found']
        and evidence.live_findings(n)
    ]


def pointed_to(run, text, item):
    """Only a direct link or a resolved alias covers a note, not a similar title."""
    urls = [m[2] for m in rules.LINK.finditer(re.sub(r'<!--.*?-->|~~~.*?~~~|```.*?```', '', text, flags=re.S))]
    keys = {item(run, url) for url in urls} - {''}
    places = {same.address(url) for url in urls} - {''}
    return keys | {
        k
        for k, n in run['notes'].items()
        if same.address(n.get('url')) in places or same.address(run['found'].get(k, {}).get('url')) in places
    }


def leave_out(run, given, item):
    """{"S3":"why"}, {"S3,S9":"why"} or [{"ids":["S3"],"why":"…"}]. Returns what could not be read."""
    rows = (
        given.items()
        if isinstance(given, dict)
        else [(r.get('ids') or r.get('id'), r.get('why')) for r in given or [] if isinstance(r, dict)]
    )
    kept, wrong = run.setdefault('left_out', {}), []
    codes = {r['id']: 'lead:' + same.address(r['url']) for r in run.get('leads', [])}
    for ids, why in rows:
        why = ' '.join(str(why or '').split())
        for ref in ids if isinstance(ids, list) else re.split(r'[,，、;；\s]+', str(ids or '').strip()):
            k = codes.get(ref) or item(run, ref)
            if k and len(why) >= 4:
                kept[k] = why[:200]
            elif ref:
                wrong.append(ref + ('：写一句理由' if k else '：没有这个编号'))
    return wrong


def unsaid(run, text, item):
    """Findings on record that the answer neither points to nor explains leaving out."""
    told = pointed_to(run, text, item)
    return [k for k in used(run) if k not in told and k not in run.get('left_out', {})]


def unwritten(run):
    """Pages that were opened in this question and never noted: their content is about to be lost."""
    names = [t for k in run['notes'] for t in _names(run, k)]
    out = []
    for k, f in run['found'].items():
        if k in run['notes'] or k in run.get('left_out', {}) or not (f.get('opened') and f.get('readable')):
            continue
        own = _names(run, k)
        if _alike(own, names):
            continue
        names += own
        out.append(k)
    return out


def label(run, k, n=110):
    """The title of a page, or its address when only that is known."""
    title = _title(run, k) or re.sub(r'^https?://(?:www\.)?', '', run['found'].get(k, {}).get('url', ''))
    return title if n is None else _short(title, n)


def keep_leads(run, reply):
    """What the outside checker found, by address, with the words around it. Its last line alone says too little."""
    rows, seen = [], set()
    for para in re.split(r'\n\s*\n|\n(?=\s*(?:[-*•]|\d+[.、）)])\s)', str(reply or '')):
        spots = [m for m in ADDRESS.finditer(para) if same.address(m[0].rstrip('.,;:!?')) not in seen]
        for i, m in enumerate(spots):
            url = m[0].rstrip('.,;:!?')
            place = same.address(url)
            if not place or place in seen or len(rows) >= 12:
                continue
            seen.add(place)
            start = 0 if i == 0 else max(para.rfind('[', 0, m.start()), spots[i - 1].end())
            words = para[
                start : para.rfind('[', m.end(), spots[i + 1].start())
                if i + 1 < len(spots) and para.rfind('[', m.end(), spots[i + 1].start()) > 0
                else len(para)
            ]
            rows.append(
                dict(
                    id='R' + str(len(rows) + 1),
                    url=url,
                    says=_short(re.sub(r'^\W*\d+[.、）)]\s*|\*+', '', evidence.prose(words).strip()), 260),
                )
            )
    if rows:
        run['leads'] = rows


def leads(run, text, item):
    """Those the writer has neither read and noted, nor linked, nor put aside with a reason."""
    linked = {same.address(m[2]) for m in rules.LINK.finditer(text)}
    noted = {same.address(n.get('url')) for n in run['notes'].values()} | {
        same.address(run['found'].get(k, {}).get('url')) for k in run['notes']
    }
    names = [t for k in run['notes'] for t in _names(run, k)]
    authors = {
        (m[1], y)
        for k, n in run['notes'].items()
        if (m := re.match(r"([A-Z][\w’'-]{2,})(?:\s*(?:et al|&|,|and\b|等|\())", n.get('title') or ''))
        for y in [
            *re.findall(r'\b(?:19|20)\d\d\b', (n.get('title') or '')[:120]),
            str(run['found'].get(k, {}).get('year') or ''),
        ]
    }
    out = []
    for r in run.get('leads', []):
        place, k = same.address(r['url']), item(run, r['url'])
        years = set(re.findall(r'\b(?:19|20)\d\d\b', r['says'][:60]))
        known = any(
            re.search(r'\b' + re.escape(who) + r'\b', r['says'][:60]) and (not years or y in years)
            for who, y in authors
        )
        if (
            place in linked | noted
            or k in run['notes']
            or 'lead:' + place in run.get('left_out', {})
            or known
            or k
            and _alike(_names(run, k), names)
        ):
            continue
        out.append(r)
    return out


def row(run, k, n=300):
    """Short labels for reminders; n=None passes the writer every live finding and its limits."""
    note = run['notes'].get(k) or {}
    findings = ''.join(evidence.live_findings(note))
    out = dict(
        id=run['ids'].get(k, ''),
        title=label(run, k, None if n is None else 80),
        found=findings if n is None else _short(findings, n),
    )
    if note.get('limits'):
        out['limits'] = note['limits']
    return out


def carry(prior, item):
    """For a question that goes on from an earlier one: what was read there and never reached the user."""
    delivered = prior.get('delivery', {}).get('state') == 'matched'
    text = (
        prior.get('draft', '')
        if prior.get('completion') in ('ready', 'partial')
        and (prior.get('delivery', {}).get('state') == 'awaiting_final' or delivered)
        else ''
    )
    # A title match or a decision to omit a source in the previous answer is not a direct citation.
    urls = [m[2] for m in rules.LINK.finditer(text)]
    linked = {same.address(url) for url in urls} - {''}
    cited = {item(prior, url) for url in urls} - {''}
    rows = []
    for k in used(prior):
        url = prior['found'][k]['url']
        if k in cited or same.address(url) in linked or same.address(prior['notes'][k].get('url')) in linked:
            continue
        entry = row(prior, k, None)
        entry.pop('id')  # S numbers belong to the old question.
        rows.append(dict(entry, url=url))
    rows += [dict(title=r['says'][:80], url=r['url'], found=r['says']) for r in leads(prior, text, item)]
    rows += [r for r in prior.get('earlier', []) if same.address(r['url']) not in linked]
    rows += [dict(title=label(prior, k, None), url=prior['found'][k]['url']) for k in unwritten(prior)]
    out, seen = [], set()
    for r in rows:
        if (place := same.address(r['url'])) and place not in seen:
            seen.add(place)
            out.append(r)
    return out


def earlier(run):
    noted = {same.address(n.get('url')) for n in run['notes'].values()}
    return [r for r in run.get('earlier', []) if same.address(r['url']) not in noted]


def to_write_from(run, item):
    """Hand off recorded findings, not tool output. Transport pages the full result and previews next."""
    rows = [row(run, k, None) for k in used(run)]
    out = dict(next='', write_from=rows)
    counts = [f'有笔记的材料 {len(rows)} 份']
    out.update(handoff.details(run))
    checks = out.get('check_ids', [])
    for prefix, title in (('Q', '点名要答的'), ('C', '计算'), ('K', '关键发现'), ('R', '复核意见')):
        count = sum(key.startswith(prefix) for key in checks)
        if count:
            counts.append(f'{title} {count} 项')
    if run.get('prior_to_recheck'):
        out['prior_to_recheck'] = run['prior_to_recheck']
        counts.append('前题材料待重新核实，不是本题结论')
    if left := unwritten(run):
        out['opened_not_noted'] = [run['ids'][k] + ' ' + label(run, k, None) for k in left]
        counts.append(f'打开未记 {len(left)} 份')
    if new := leads(run, '', item):
        out['outside_found'] = new
        counts.append(f'反查线索 {len(new)} 条')
    if old := earlier(run):
        out['earlier_not_told'] = old
        counts.append(f'前题未讲 {len(old)} 份')
    out['next'] = '写稿前核对：' + '，'.join(counts) + '。' + TO_WRITE
    if left or any(not r.get('found') for r in old):
        out['next'] += (
            '打开未记的材料只有题名或网址，不是研究结果。可能影响回答的先回原文核实，'
            '再用 note 补记可分享的发现和限制；不能从标题推断结果。'
        )
    return out


def thin(run, keys):
    """Said once for each source: what is not in the note will not be in the answer either."""
    told = run.setdefault('thin_told', [])
    out = [
        k
        for k in keys
        if k not in told
        and run['notes'][k]['effect'] != 'none'
        and width(''.join(evidence.live_findings(run['notes'][k]))) < THIN
    ]
    told += out
    return [run['ids'][k] for k in out]
