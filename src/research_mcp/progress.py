"""When to go on looking and when to stop."""

import re

from . import flow_rules as rules
from .evidence import canonical, grounded

# An open question need not require two additional people. Keep the two
# responsibilities independent, without changing the evidence checks.
REVIEW_MODES = ('self', 'outside', 'reader', 'outside_and_reader')


def default_review(host):
    return 'self'


def review_mode(run):
    if run.get('kind') != 'open':
        return 'self'
    if 'review_mode' in run:
        return run['review_mode']
    # Keep requests and receipts already issued by pre-7.3.1 runs.
    if run.get('review_code') or run.get('reader_check'):
        return 'outside_and_reader'
    return default_review(run.get('host'))


def outside(run):
    return review_mode(run) in ('outside', 'outside_and_reader')


def reader(run):
    return review_mode(run) in ('reader', 'outside_and_reader')


def routes(run):
    """Has the open way of searching been walked at all, and the other one?"""
    if run['kind'] != 'open':
        return []
    done = [s for s in run['searches'] if not s.get('failed')]
    out = []
    if not any(s['route'] in ('plain', 'learned') for s in done):
        out.append('还没有只用原问题里的普通词检索过')
    if not any(s['route'] == 'memory' for s in done):
        out.append('还没有凭记忆点名去找过')
    return out


def access(run):
    """Sources in use whose text was not reached, in words for the record."""
    names = {
        'abstract': '只有摘要',
        'blocked': '未取得正文',
        'dead': '链接失效',
        'snapshot': '离线旧快照',
        'retracted': '有撤回或更正标记',
        'private': '只在本机，未能比对',
        'partial': '只有节选',
        'metadata': '只有题录',
    }
    out = []
    for k, n in run['notes'].items():
        if n.get('effect') == 'none' or grounded(n):
            continue
        why = (
            '原文有撤回线索，重读后写 recheck'
            if n.get('withdrawal_alert') and not n.get('recheck')
            else '登记的原句在原文里找不到'
            if n.get('checked') is False
            else names.get(n.get('access'), '没有登记原句')
        )
        out.append(
            dict(
                id=run['ids'].get(k, '?'),
                title=n.get('title') or n.get('url') or '',
                url=n.get('url', ''),
                why=why,
            )
        )
    return out


def gap_update(run, p, item):
    gaps = run.setdefault('gaps', {})
    wrong = []
    for row in p.get('gaps') or []:
        if not isinstance(row, dict) or not str(row.get('question') or '').strip():
            wrong.append('gaps 的每一项写 question、impact（critical/important/minor）和 next')
            continue
        level = row.get('impact') if row.get('impact') in ('critical', 'important', 'minor') else 'important'
        question = str(row['question']).strip()
        k = next((k for k, v in gaps.items() if v['question'] == question), None) or 'G' + str(len(gaps) + 1)
        gaps[k] = dict(
            id=k, question=question, impact=level, next=str(row.get('next') or question), state='open'
        )
    for r in p.get('resolve') or []:
        if not isinstance(r, dict) or r.get('id') not in gaps or not str(r.get('why') or '').strip():
            wrong.append('resolve 写已有的缺口编号 id、by（哪份材料）和 why')
            continue
        k = r['id']
        refs = [item(run, x) for x in r.get('by') or []]
        state = r.get('state', 'resolved')
        if state not in ('resolved', 'blocked', 'out_of_scope'):
            wrong.append(k + '：state 用 resolved、blocked 或 out_of_scope')
            continue
        rows = [run['notes'].get(ref, {}) for ref in refs]
        if state == 'resolved' and not (
            rows
            and all(
                n.get('effect') not in (None, 'none') and n.get('quote') and n.get('checked') is not False
                for n in rows
            )
        ):
            wrong.append(k + ' 还没补上：by 要写登记过原句的材料；确实拿不到就写 state:"blocked"')
            continue
        # A page that the program cannot open may still have been read; that is said once at the end, it does not hold up the work.
        gaps[k].update(
            state=state,
            unchecked=state == 'resolved' and not all(grounded(n) for n in rows),
            why=str(r['why']),
            by=[x for x in refs if x],
        )
    return wrong


def reopen_gaps(run, changed):
    for gap in run.get('gaps', {}).values():
        if gap['state'] == 'resolved' and set(gap['by']) & set(changed):
            gap.update(state='open', why='原依据变化，重新核查')


def pending(run):
    items = [r for r in run.get('gaps', {}).values() if r['state'] in ('open', 'blocked')]
    return sorted(items, key=lambda r: ('critical', 'important', 'minor').index(r['impact']))


def check_frame(question, want):
    """Flag an explicit exclusion mistaken for the task. A lack of word overlap alone proves nothing."""
    if not question or not want:
        return False
    clauses = re.split(r'[。；，！？;,\n!?]+', question)
    skip = re.compile(
        r'^(?:我)?(?:先|暂时|这次|目前)?(?:别|不要|不用|不必|先不|暂不|不是)(?:先|直接)?(?:假定|假设|认定|考虑|讨论|展开|谈|问|研究|管|查|分析)'
    )
    excluded = [skip.sub('', s.strip()) for s in clauses if skip.search(s.strip())]
    if not excluded:
        return False
    focus = set(rules.tokens(want))
    rest = set(rules.tokens(' '.join(s for s in clauses if not skip.search(s.strip()))))
    held = set(rules.tokens(' '.join(excluded))) - rest
    return bool(focus & held and not focus & rest and rest)


def screened(run):
    """Everything noted, set aside, or known to be out of reach."""
    from .identity import address

    addresses = {address(m.get('url')) for m in run.get('missing', []) if m.get('url')} - {''}
    return set(run['notes']) | {
        k for k, f in run['found'].items() if addresses and address(f.get('url')) in addresses
    }


def open_gaps(run):
    return [g for g in pending(run) if g['impact'] != 'minor' and g['state'] == 'open']


def next_actions(run):
    todo = routes(run)
    if run.get('frame_alert'):
        todo.append(
            '工作问题似乎只取了原话里明确搁置的部分：读偏了用 redo 从问题重来，是同一件事就在 note 里写 frame_why'
        )
    todo += [g['id'] + '：' + g['next'] for g in open_gaps(run)]
    if run.get('unresolved_jobs'):
        todo.append('还有没返回的检索，用原 job_id 接着取')
    if todo:
        return todo
    if not run['rounds']:
        return ['写下当前答案，和什么会改变它']
    if not run.get('settled'):
        return ['带着新学到的词再放开搜一轮，看答案变不变']
    if outside(run) and run.get('review_state') not in ('observed', 'unavailable'):
        return ['取回反查结果，写稿，用 finish 核对']
    return [] if run.get('ready') else ['写稿，用 finish 核对']


def decide(run, p, item):
    """Stop when the answer has stopped moving. An open gap that matters goes first."""
    if not run['rounds']:
        return False, '还没有写下答案'
    if run['kind'] != 'open':
        return True, '这类问题不用回路'
    if gaps := open_gaps(run):
        return False, '关键缺口还没补：' + gaps[0]['question']
    if not any(grounded(n) for n in run['notes'].values()):
        return False, '还没有核过一份正文'
    if (
        run.get('redone') in ('答案', '读过的材料')
        and run.get('inherited_coverage')
        and not run.get('dropped_challenge')
    ):
        return True, '重推沿用原来找到的材料'
    early = p.get('stop_early')
    if early is not None:
        if not isinstance(early, str) or len(early.strip()) < 6:
            raise ValueError('stop_early 写一句：为什么再找也不会改变答案')
        run['stopped_early'] = early.strip()[:400]
    done, why = rules.settled(run['rounds'])
    if done:
        run.pop('stopped_early', None)
        return True, why
    if run.get('stopped_early') and not run['rounds'][-1].get('by_other'):
        return True, '提前停：' + run['stopped_early']
    return False, why


def record_round(run, p, item, other, reply):
    """One round: a new open search, what it brought, and whether the answer moved."""
    rounds = run['rounds']
    previous = rounds[-1]['answer'] if rounds else ''
    if 'moved' in p and not isinstance(p['moved'], bool):
        raise ValueError('moved 用 true 或 false')
    answer = ' '.join(str(p.get('answer') or '').split())
    if 'moved' in p and not p['moved'] and not answer:
        answer = previous
    if p.get('moved') and not answer:
        raise ValueError('答案变了，写出新的 answer')
    if not answer:
        return None
    if len(answer) > 3000:
        raise ValueError('answer 只写当前答案，完整的稿子交给 finish')
    seen = set(run.get('seen_queries', []))
    known = set(run.get('seen_hits', []))
    fresh = [s for s in run['searches'] if s['uid'] not in seen]
    run['seen_queries'] = sorted(seen | {s['uid'] for s in fresh})
    run['seen_hits'] = sorted(known | {k for s in fresh for k in s['keys']})
    looked = [s for s in fresh if s['route'] in ('plain', 'learned') and not s.get('failed')]
    new = {k for s in looked for k in s.get('keys', [])} - known
    changed = canonical(previous) != canonical(answer)
    if (
        rounds
        and not looked
        and not p.get('moved')
        and not (p.get('other') or {}).get('changed')
        and (not changed or p.get('moved') is False)
    ):
        rounds[-1]['answer'] = (
            answer  # the same judgement in better words, or sources added afterwards: not a round of its own
        )
        return None
    moved = (
        bool(p.get('moved'))
        or changed
        and p.get('moved') is not False
        or bool((p.get('other') or {}).get('changed'))
    )
    reason = (
        '这一轮没有放开搜过新的说法'
        if not looked
        else '新的说法什么都没搜到，不等于答案稳定'
        if not any(s.get('keys') for s in looked)
        else '搜到的都是见过的'
        if not new
        else '没写 moved，不当成没变'
        if 'moved' not in p
        else ''
    )
    r = dict(
        n=len(rounds) + 1,
        answer=answer,
        moved=moved,
        looked=bool(looked),
        eligible=not reason,
        why_invalid=reason,
        searches=len(fresh),
        new=len(new),
        because=[k for x in p.get('because') or [] if (k := item(run, x))],
        by_other=bool(moved and rounds and (p.get('other') or {}).get('changed')),
    )
    if moved:
        run.pop('stopped_early', None)
    rounds.append(r)
    if reason:
        reply['round_info'] = reason
    return r
