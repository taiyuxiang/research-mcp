"""Evidence receipts concern tool activity and draft text, never a client's private history."""

import hashlib
import json
import re
import time


def digest(text):
    return hashlib.sha256(text.encode('utf8')).hexdigest()


def normalized(text):
    return text.replace('\r\n', '\n').strip('\n')


def challenge(run):
    """Tie a reply to the question and the specific provisional answer; a new answer needs a new review."""
    return run.get('review_code', '')


def issue(run, claim):
    import secrets

    run['review_code'] = 'FLOW-' + secrets.token_hex(10)
    run['reviews'] = run.get('reviews', 0) + 1
    run['review_claim'] = claim
    run['review_target'] = digest(
        json.dumps([run['want'], run.get('review_focus', ''), claim], ensure_ascii=False)
    )
    run['review_at'] = time.time()
    run['review_cursor'] = run.get('since', 0)
    run.pop('verdict_after_review', None)
    run.pop('review_change_pending', None)
    run.pop('review_witness', None)
    run.pop('other', None)


def declined(found):
    # An empty *finding* is not a missing *search*. Only diagnose an explicit absence of work.
    return bool(
        re.search(
            r'(?:没有|未|无法|未能|不能|没)(?:实际|独立|进行|完成|做过|做)?'
            r'(?:检索|搜索|核查|审查|查找|复核|复查)(?!\s*(?:到|出|发现|得到|找到|显示|表明|见到))'
            r'|(?:did not|didn.t|could not|couldn.t|unable to)\s+(?:check|review|search|verify)\b',
            found,
            re.I,
        )
    )


def review(run, other):
    if isinstance(other, dict) and other:
        found = str(other.get('found') or '').strip()
        if found and not isinstance(other.get('changed', False), bool):
            raise ValueError('other.changed 用布尔值')
        if found:
            changed = bool(
                other.get('changed')
                or run.get('review_change_pending')
                or (run.get('other') or {}).get('changed')
            )
            if changed and 'verdict_after_review' not in run:
                run['review_change_pending'] = True
            run['other'] = dict(
                found=found[:900],
                changed=changed,
                words=[s[:80] for s in other.get('words', []) if isinstance(s, str)][:16]
                if isinstance(other.get('words'), list)
                else [],
            )
    reported = run.get('other') or {}
    if reported.get('found') in ('没请到', '未完成', '无法复查'):
        return 'unavailable'
    if not reported or not reported.get('found'):
        return 'pending' if challenge(run) else 'not_requested'
    if declined(reported['found']):
        return 'unavailable'

    # A public stdio server cannot authenticate another agent's host session.
    return 'unconfirmed'


def compose(run, text, record):
    """The audit log has its own channel. Don't trim code blocks supplied in the answer."""
    return normalized(text)


def seal(run, reply, record=None):
    """Fingerprint and host high-water mark, never claim delivery at finish."""
    ticket = {
        'edition': run.get('completion'),
        'hash': digest(reply),
        'state': 'awaiting_final',
        'created': time.time(),
    }

    from .session import current

    snapshots = {}
    for note in run.get('notes', {}).values():
        url = note.get('url')
        row = current().find(url) if url else None
        if row and note.get('checked'):
            snapshots[url] = row['doc']
    ticket.update(contract=run['direct_contract'], user_cursor=run['user_cursor'], snapshots=snapshots)
    if record is not None:
        run['last_record'] = record
        ticket['record_hash'] = digest(record)
    run['delivery'] = ticket
    return dict(
        exact_reply=reply,
        exact_reply_sha256=ticket['hash'],
        reply_mode='body_only',
        record_sha256=ticket.get('record_hash'),
        delivery_state=ticket['state'],
        chat_verified=False,
    )


def delivery(run):
    return dict(
        ok=bool(run.get("delivery")),
        delivery_state="unobservable",
        chat_verified=False,
        sealed=bool(run.get("delivery")),
        exact_reply_sha256=(run.get("delivery") or {}).get("hash"),
    )
