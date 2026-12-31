"""When the words asked for are not in a text that is in hand, hand back the closest passages instead of nothing."""

import re

NOTE = '原文里没有这个说法，下面是用词最接近的几段；要看别处就换页码或换词。'


def _words(terms):
    words = set()
    for part in re.findall(r'[^\W\d_]{3,}|\d[\d.,%]*|[\u3400-\u9fff]{2,}', str(terms).casefold()):
        words.update(
            [part[i : i + 2] for i in range(len(part) - 1)] if re.match('[\u3400-\u9fff]', part) else [part]
        )
    return words - {
        'the',
        'and',
        'for',
        'with',
        'that',
        'this',
        'from',
        'are',
        'was',
        'were',
        'not',
        'but',
        'has',
        'have',
    }


def closest(blocks, terms, keep=3):
    """The blocks that share the most, and the rarest, of the words; in their original order."""
    words = _words(terms)
    low = [b.casefold() for b in blocks]
    spread = {w: sum(w in b for b in low) for w in words}
    score = [sum(1 / spread[w] for w in words if spread[w] and w in b) for b in low]
    best = sorted((i for i, s in enumerate(score) if s > 0), key=lambda i: -score[i])[:keep] or list(
        range(min(1, len(blocks)))
    )
    return [blocks[i] for i in sorted(best)]


def nearest(text, terms, limit):
    """Closest passages of a plain or page-marked text, each with the page mark that belongs to it."""
    blocks = []
    page = ''
    for part in re.split(r'\n\s*\n|(?=\[Page \d+\])', text):
        mark = re.match(r'\[Page \d+\]', part.strip())
        if mark:
            page = mark[0]
        body = part.strip().removeprefix(page).strip() if page else part.strip()
        for i in range(0, len(body), 900):
            piece = body[i : i + 900].strip()
            if len(piece) >= 40:
                blocks.append((page + '\n' if page else '') + piece)
    return '\n…\n'.join(closest(blocks, terms))[:limit] if blocks else text[:limit]
