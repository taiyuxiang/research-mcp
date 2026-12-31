"""A final reply is verified against explicit public inputs, never host messages."""

import re
import secrets

from . import evidence as evidence
from . import handoff as handoff
from . import progress as progress
from . import receipts as receipts

MODE = 'complete_reply_v1'
SLOT = re.compile(r'\{\{LOCAL:([a-z][a-z0-9_]{0,31})\}\}')


def enabled(run):
    return run.get("host") == "public"


def configure(run, options, guard, *, initial=False):
    if not enabled(run):
        return
    run['direct_contract'] = MODE
    if initial:
        fmt = options.get('reply_format', 'plain')
        if fmt not in ('plain', 'requested'):
            raise ValueError('reply_format: 省略，或填用户指定格式 requested')
        run['reply_format'] = fmt
        if fmt == 'requested':
            reason = handoff.field(options.get('format_reason'), 'format_reason', 300)
            guard([reason])
            run['format_reason'] = reason

    if options.get("local_parts"):
        raise ValueError("Public mode accepts no private slots; omit local_parts.")


def current_user(run):
    return run.get("input_revision", 0)


def watch(run, refresh):
    if not enabled(run):
        return
    refresh(run)
    if run.get('frozen'):
        return
    latest = current_user(run)
    if (
        'user_cursor' in run
        and latest != run['user_cursor']
        and run.get('input_change') == run.get('input_resolved')
    ):
        run['input_change'] = secrets.token_hex(16)
    run['user_cursor'] = latest
    if run.get('input_change') != run.get('input_resolved'):
        if run.get('_input_seen') != run['input_change'] or latest != run.get('_token_cursor'):
            run['_input_seen'] = run['input_change']
            run['_token_cursor'] = latest
            run['pending_input'] = secrets.token_hex(8)
            run['asks_before_input'] = len(run.get('asks', []))
        if run.get('delivery', {}).get('state') == 'awaiting_final' or run.get('local_gate'):
            evidence.reopen(run)


def pending(run):
    return run.get('pending_input') if enabled(run) else None


def review_input(run, p):
    if not enabled(run) or 'input_review' not in p:
        return
    v = p['input_review']
    if (
        not pending(run)
        or not isinstance(v, dict)
        or not isinstance(v.get('version'), str)
        or v['version'] != pending(run)
    ):
        raise ValueError('补充的版本已变化。用 show(step="write_from") 取当前 pending_input，再对照新增内容。')
    kind = v.get('action')
    if kind not in ('progress', 'covered', 'revised', 'added'):
        raise ValueError('input_review.action 用 progress、covered、revised 或 added')
    targets = v.get('targets', [])
    if not isinstance(targets, list) or any(
        not isinstance(k, str) or k not in {'M', *handoff.tasks(run)} for k in targets
    ):
        raise ValueError('targets 写本题 M（主问）或当前 check_ids')
    if kind != 'progress' and not targets:
        raise ValueError('实质补充要标明回应位置：M 或当前 check_ids；新增问题先 note(asks=...)')
    if kind == 'added' and not any(
        x.startswith('Q') and int(x[1:]) > run.get('asks_before_input', 0) for x in targets
    ):
        raise ValueError('新增问题不能复用旧 Q 编号，先按最新补充追加 asks，或按实际情况选择更正已有项。')
    if kind in ('added', 'revised'):
        for key in targets:
            run.get('coverage', {}).pop(key, None)
        run.pop('main_answer', None)
    run['input_resolved'] = run['input_change']
    run['last_input_review'] = {'action': kind, 'targets': targets, 'version': run.pop('pending_input')}


def outstanding(prior):
    if not enabled(prior):
        return []
    done = prior.get('completion') in ('ready', 'partial') and bool(prior.get('delivery'))
    todo = (
        []
        if done
        else [prior.get('want', '')] + [v for k, v in handoff.tasks(prior).items() if k.startswith('Q')]
    )
    todo += [x['question'] for x in progress.pending(prior) if x['impact'] != 'minor']
    return list(dict.fromkeys(q for q in todo if q))


def carry(child, prior, guard):
    if not enabled(child):
        return
    prior_q = outstanding(prior)
    more = [q for q in prior_q if q != child.get('want') and q not in child.get('asks', ())]
    if more:
        handoff.append(child, {'asks': more}, guard)
        child['continuing'] = ['Q' + str(child['asks'].index(q) + 1) for q in more]


def summary(run):
    if not enabled(run):
        return {}
    info = {
        'reply_contract': MODE,
        'main_question': run['want'],
        'reply_format': 'requested' if run.get('reply_format') == 'requested' else 'plain',
    }
    if run.get('local_parts'):
        info['local_parts'] = run['local_parts']
    if run.get('continuing'):
        info['continued_ids'] = [k for k in run['continuing'] if k in handoff.tasks(run)]
    if pending(run):
        info.update(
            pending_input=pending(run),
            input_required='读完新增消息，补上未决主线或追问；note/finish 带 input_review:{version:当前 pending_input, action:added/revised/covered/progress, targets:["M" 或 "Q1"]}。仅进度可省 targets。',
        )
    return info


def visible(text):
    text = re.sub(r'(?ms)^[ \t]*(\x60{3,}|~{3,})[^\n]*\n.*?^\s*\1\s*$', '', text)
    text = re.sub(r'(?m)^ {0,3}>.*$', '', text)
    text = re.sub(r'(?s)<!--.*?-->|(?i:<(?:script|style|template)\b.*?</(?:script|style|template)>)', '', text)
    text = re.sub(r'(?m)^\s*\[[^\]]+\]:[^\n]+', '', text)
    return handoff.visible_text(text)


def fits(chunk, body):
    return isinstance(chunk, str) and bool(visible(chunk)) and visible(chunk) in visible(body)


def slot_errors(run, text):
    names = run.get('local_parts', [])
    if sorted(SLOT.findall(text)) != sorted(names) or '{{LOCAL:' in SLOT.sub('', text):
        return ['本机片段需要逐一声明并各使用一次，缺失、重复或多余的代号不能交付。']
    for name in names:
        key = '{{LOCAL:' + name + '}}'
        if not re.search(r'(?m)^' + re.escape(key) + r'\r?$', text) or not fits(key, text):
            return ['每个本机片段均应独占一行，不藏进引文、注释或代码。']
    return []


def check(run, p, text):
    if not enabled(run):
        return text, []
    body, errors = text, slot_errors(run, text)
    main = p.get('main_answer', run.get('main_answer', ''))
    if run.get('reply_format') != 'requested' or main:
        if (
            not fits(main, body)
            or visible(main).rstrip().endswith(('？', '?'))
            or visible(main) == visible(run['want'])
        ):
            errors.append('main_answer 填正文中直接回答主问题或具体说明未决原因的原句，不能只复述提问。')
        else:
            run['main_answer'] = main
    blocks = {
        g['id']: g['question']
        for g in progress.pending(run)
        if g['state'] == 'blocked' and g['impact'] != 'minor'
    }
    if blocks:
        gaps = p.get('gap_coverage', run.get('gap_coverage', {}))
        if not isinstance(gaps, dict):
            raise ValueError('gap_coverage 用 G 编号到正文缺口句的对象')
        run['gap_coverage'] = {i: gaps[i] for i in blocks if fits(gaps.get(i), body)}
        for k in blocks.keys() - run['gap_coverage'].keys():
            errors.append(k + ' 重要缺口需要在正文中说明，gap_coverage 填对应原句。')
    if pending(run):
        errors.append('新增内容还没有核对，单纯看到提醒不算已处理。')
    return body, errors


def active(run):
    from .session import current

    snapshots = (run.get('delivery') or {}).get('snapshots', {})
    if any((current().find(url) or {}).get('doc') != ident for url, ident in snapshots.items()):
        return False
    return not (run.get('frozen') or run.get('stale') or pending(run))


def issue(run, text, record):
    if not active(run):
        raise ValueError('任务已变化，需要重新核对。')
    return receipts.seal(run, text, record)


def get_public(run):
    ticket = run.get('delivery') or {}
    text = run.get('draft', '')
    if (
        not active(run)
        or run.get('local_parts')
        or ticket.get('contract') != MODE
        or ticket.get('state') != 'awaiting_final'
        or run.get('completion') not in ('ready', 'partial')
        or ticket.get('edition') != run['completion']
        or receipts.digest(text) != ticket.get('hash')
    ):
        raise ValueError('没有当前可直出的完整稿；检查补充、缺口或本机片段。')
    return text


def unchanged(run, text):
    ticket = run.get('delivery', {})
    if ticket.get('contract') != MODE:
        return False
    return (
        active(run)
        and ticket.get('state') == 'awaiting_final'
        and run.get('completion') in ('ready', 'partial')
        and ticket.get('edition') == run['completion']
        and isinstance(text, str)
        and receipts.digest(text) == ticket.get('hash')
    )
