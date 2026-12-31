"""Handoff of public question facets, derived comparisons and material review issues.

Preserve the individual findings, not a list of URLs. Exact draft anchors are
a check on coverage, not an automated decision about what the evidence means.
"""

import re

from . import evidence as evidence


def field(value, name, limit=1500):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f'{name} 需要 1 至 {limit} 个字符的非空文本')
    return ' '.join(value.split())


def strings(values, label):
    if not isinstance(values, list):
        raise ValueError(label + ' 需要字符串列表')
    return list(dict.fromkeys(field(x, label, 600) for x in values))


def append(run, options, guard):
    if 'asks' in options:
        asks = strings(options['asks'], 'asks')
        guard(asks)
        run['asks'] = list(dict.fromkeys(run.get('asks', []) + asks))
    for name, prefix in (('calculations', 'C'), ('highlights', 'K')):
        if name not in options:
            continue
        values = options[name]
        if not isinstance(values, list):
            raise ValueError(name + ' 需要对象列表')
        store = run.setdefault(name, {})
        for v in values:
            if not isinstance(v, dict):
                raise ValueError(name + ' 每项要写 result、basis、impact')
            row = {k: field(v.get(k), name + '.' + k) for k in ('result', 'basis', 'impact')}
            guard(list(row.values()))
            key = v.get('id')
            if key is not None:
                if not isinstance(key, str) or key not in store:
                    raise ValueError(name + ' 更正时才带已有 id')
                if row != store[key]:
                    run.get('coverage', {}).pop(key, None)
            elif row in store.values():
                continue
            else:
                key = prefix + str(len(store) + 1)
            store[key] = row
    if 'withdraw' in options:
        removed = options['withdraw']
        if not isinstance(removed, dict):
            raise ValueError('withdraw 用已有编号和明确的更正原因')
        keys = set(tasks(run))
        for k, why in removed.items():
            if k not in keys and k not in run.get('withdrawn', {}):
                raise ValueError('没有该待答项：' + k)
            if k[:1] not in ('Q', 'C', 'K'):
                raise ValueError('审稿意见用 coverage 回应')
            if why is None:
                run.get('withdrawn', {}).pop(k, None)
            else:
                why = field(why, 'withdraw', 500)
                guard([why])
                run.setdefault('withdrawn', {})[k] = why
            run.get('coverage', {}).pop(k, None)


def tasks(run):
    items = {f'Q{i}': q for i, q in enumerate(run.get('asks', []), 1)}
    for name in ('calculations', 'highlights'):
        items.update({k: v['result'] for k, v in run.get(name, {}).items()})
    items.update({f'R{i}': v for i, v in enumerate(run.get('review_issues', []), 1)})
    return {k: v for k, v in items.items() if k not in run.get('withdrawn', {})}


def details(run):
    out = {}
    for key in ('asks', 'calculations', 'highlights', 'withdrawn', 'review_issues'):
        if run.get(key):
            out[key] = (
                {k: {f: v[f] for f in ('result', 'basis', 'impact') if f in v} for k, v in run[key].items()}
                if key in ('calculations', 'highlights')
                else run[key]
            )
    if out:
        out['check_ids'] = list(tasks(run))
        if run.get('withdrawn'):
            out['scope_note'] = 'withdrawn 中的是已撤回项，不作为当前依据；只核 check_ids。'
    return out


def feedback(run, reader, guard):
    if reader is None or 'issues' not in reader:
        return
    if not isinstance(reader.get('found'), str) or reader['found'].strip() in (
        '',
        '没请到',
        '未完成',
        '无法复查',
    ):
        raise ValueError('reader.issues 必须附本次真实复核的 found')
    notes = strings(reader['issues'], 'reader.issues')
    guard(notes)
    run['review_issues'] = list(dict.fromkeys(run.get('review_issues', []) + notes))


def visible_text(text):
    # Link destinations, comments and formatting are not claims.
    return ' '.join(evidence.prose(re.sub(r'<!--.*?-->', '', text, flags=re.S)).split())


def verify(run, p, text, guard):
    entries = tasks(run)
    given = p.get('coverage', {})
    if not isinstance(given, dict):
        raise ValueError('coverage 是待答项编号到正文原句的对象')
    unknown = given.keys() - entries.keys()
    if unknown:
        raise ValueError('无此待答项：' + '、'.join(sorted(unknown)[:8]))
    body = visible_text(text)
    accepted = {}
    previous = run.get('coverage', {})
    rejected = []
    for key, point in entries.items():
        x = given.get(key)
        if x is None and key not in given:
            x = previous.get(key)
        if isinstance(x, dict) and key.startswith('R') and isinstance(x.get('disagree'), str):
            why = field(x['disagree'], 'disagree', 500)
            basis = field(x.get('basis'), 'basis', 500)
            guard([why, basis])
            accepted[key] = dict(disagree=why, basis=basis)
            continue
        if isinstance(x, str) and x.strip():
            anchor = visible_text(x)
            if len(anchor) >= 2 and anchor in body:
                accepted[key] = anchor
                continue
        rejected.append(key + ' ' + point[:74])
    run['coverage'] = accepted
    pending = []
    if rejected:
        pending.append(
            '请答清或说明缺口，coverage 填当前稿里的对应原句（含未能确认的说明）：'
            + '；'.join(rejected[:10])
            + ('，其余见 check_ids' if len(rejected) > 10 else '')
        )
    return pending


def carryover(child, prior, keys='QCK'):
    # One prior run, not a new permanent store. Do not import stale checks.
    selected = details(prior)
    rows = {}
    for key in selected.get('check_ids', []):
        if key[0] not in keys:
            continue
        if key[0] == 'Q':
            rows[key] = selected['asks'][int(key[1:]) - 1]
        else:
            rows[key] = selected['calculations' if key[0] == 'C' else 'highlights'][key]
    if rows:
        child['prior_to_recheck'] = dict(previous=prior['id'], items=rows)
    else:
        child.pop('prior_to_recheck', None)


def restart(child, change, step, guard):
    # Never carry draft pointers across changes of premises.
    for key in ('coverage', 'review_issues'):
        child.pop(key, None)
    if step == 'question':
        child.pop('withdrawn', None)
        for k in ('calculations', 'highlights', 'asks'):
            child.pop(k, None)
    elif step in ('words', 'memory', 'read') or change.get('drop'):
        carryover(child, dict(child, id=child['parent']), 'CK')
        for k in ('calculations', 'highlights'):
            child.pop(k, None)
        child['withdrawn'] = {k: v for k, v in child.get('withdrawn', {}).items() if k.startswith('Q')}
    append(child, change, guard)
