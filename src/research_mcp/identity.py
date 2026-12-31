"""Is this the page, or the file, that was asked for?

One place answers it, for pages and for PDFs. An address identifies a page; a DOI,
an arXiv number or a fingerprint identifies a file. A title only helps to choose
between candidates: it is compared leniently, and a difference is written down
next to the copy instead of throwing the copy away.
"""

import html
import re
import unicodedata
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

SEPARATORS = re.compile(r'\s+(?:[|·•\\/»›—–―-]|::)\s+|\s*[|｜]\s*|[―—]{2,}')
SUBTITLE = re.compile(r'\s*[:：]\s+|：|\s+[—–-]\s+|\?\s+|\s*[（(]')
CJK = re.compile('[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]')
PLAIN = {
    'introduction',
    'abstract',
    'home',
    'homepage',
    'references',
    'aboutus',
    'index',
    'contents',
    'trendingnow',
    'news',
    'blog',
    'research',
    'publications',
    'overview',
    'login',
    'search',
    'untitled',
    'document',
    'article',
}
GONE = re.compile(
    r'(?i)\b(?:page|article|file|url|document|resource)[^.\n]{0,24}\b(?:not (?:be )?found|no longer (?:available|exists)|'
    r"doesn.t exist|does not exist|has been removed)\b|^\W*(?:error\W*)?404\b|\bnot found\W*(?:\(?404\)?)?\W*$|"
    r'\brequest rejected\b|\baccess denied\b|\battention required\b|\bjust a moment\b|\berror 40[34]\b|'
    '页面不存在|找不到(?:该|此|您)?.{0,6}页|无法找到|访问被拒绝'
)


def squash(text):
    """Letters and digits only; '&' and 'and' are the same word."""
    text = unicodedata.normalize('NFKC', html.unescape(str(text or ''))).casefold().replace('&', ' and ')
    return re.sub(r'[\W_]+', '', text)


def _long(key, original):
    return len(key) >= (4 if CJK.search(original) else 10) and key not in PLAIN


def site_names(*values):
    """Names a site prints beside its own titles, so that they are never taken for a title."""
    found = set()
    for value in values:
        if not value:
            continue
        host = urlsplit(value).hostname if '://' in str(value) else ''
        if host:
            labels = [
                p
                for p in host.casefold().split('.')
                if p not in ('www', 'com', 'org', 'net', 'edu', 'gov', 'co', 'uk', 'ac', 'ca')
            ]
            found.update(squash(p) for p in labels)
            found.add(squash(host.removeprefix('www.')))
            found.update(squash(' '.join(labels[i:])) for i in range(len(labels)))
        else:
            found.add(squash(value))
    return {k for k in found if len(k) >= 2}


def pieces(title, sites=()):
    """The whole title and the parts that a site name or section name is joined to."""
    title = ' '.join(html.unescape(str(title or '')).split())
    title = re.sub(r'^\s*(?:\d{1,4}\s*[.．、:：]\s*|《(?=[^《》]+》\s*$))', '', title).rstrip('》')
    out = {}
    for part in [title, *SEPARATORS.split(title)]:
        key = squash(part)
        if (
            part
            and _long(key, part)
            and not any(key == s or (len(s) >= 4 and key in (s + 'blog', s + 'news')) for s in sites)
        ):
            out[key] = part
    return out


def without_site(title, sites):
    """'Piloting a speed limit \\ Anthropic' -> 'Piloting a speed limit'."""
    title = ' '.join(str(title or '').split())
    for _ in range(3):
        for m in reversed(list(SEPARATORS.finditer(title))):
            head, tail = title[: m.start()].strip(), title[m.end() :].strip()
            if head and squash(tail) in sites:
                title = head
                break
            if tail and squash(head) in sites:
                title = tail
                break
        else:
            break
    return title


def alike(a, b, sites=()):
    """The same work under two spellings of its title. Dates, volumes and part numbers must agree."""
    left, right = pieces(a, sites), pieces(b, sites)
    if not left or not right:
        return False
    if left.keys() & right.keys():
        return not _differs(a, b)
    # A subtitle, or its absence, does not make another work.
    main = lambda parts: {
        k for p in parts.values() if (k := squash(SUBTITLE.split(p, maxsplit=1)[0])) and _long(k, p)
    }
    shorter, longer = main(left), main(right)
    joined = (shorter & right.keys()) | (longer & left.keys()) | (shorter & longer)
    if any(len(k) >= (5 if CJK.search(k) else 12) for k in joined):
        return not _differs(a, b)
    # A title that was cut off by whoever passed it on.
    for x in left:
        for y in right:
            short, full = sorted((x, y), key=len)
            if len(short) >= (10 if CJK.search(short) else 40) and full.startswith(short):
                return not _differs(a, b)
    return False


def _differs(a, b):
    marks = lambda t: set(
        re.findall(
            r'\b(?:v\d+(?:\.\d+)*|(?:part|vol(?:ume)?|chapter|no)\.?\s*(?:\d+|[ivx]+)|\d+(?:st|nd|rd|th) edition)\b|第[一二三四五六七八九十\d]+[章卷部编]',
            str(t or ''),
            re.I,
        )
    )
    left, right = ({re.sub(r'[\s.]+', '', m.casefold()) for m in marks(t)} for t in (a, b))
    section = [re.match(r'\s*(\d+(?:\.\d+)+)\b', str(t or '')) for t in (a, b)]
    return bool(left and right and left != right) or bool(all(section) and section[0][1] != section[1][1])


def address(url):
    """The part of an address that names the page: no scheme, 'www.', tracking fields, fragment or closing slash."""
    try:
        p = urlsplit(str(url or '').strip())
    except ValueError:
        return ''
    host = (p.hostname or '').casefold().removeprefix('www.')
    if not host:
        return ''
    path = re.sub(r'/(?:index|default)\.(?:html?|php|aspx?)$', '/', unquote(p.path), flags=re.I).rstrip('/')
    keep = [
        (k, v)
        for k, v in parse_qsl(p.query)
        if not re.match(r'(?i)(?:utm_|gclid|fbclid|mc_|ref$|source$|share|lang$|hl$|amp$)', k)
    ]
    return host + path + ('?' + urlencode(sorted(keep)) if keep else '')


def same_address(asked, landed, canonical=''):
    """Did the request end on the page it named? A redirect to a front page or a sign-in page did not."""
    want, got = address(asked), address(landed)
    if not want or not got:
        return False
    if want == got or (canonical and address(canonical) == want):
        return True
    a, b = urlsplit('//' + want), urlsplit('//' + got)
    # A generic last component (v1.pdf, index, download) is not an identity.
    # Allow the actual redirect /news/x -> /en/news/x, not two different works.
    if a.netloc != b.netloc or a.query != b.query:
        return False

    def localized(original, target):
        m = re.fullmatch(r'/[a-z]{2}(?:-[a-zA-Z]{2})?(/.+)', target)
        return bool(m and original == m[1])

    return localized(a.path, b.path) or localized(b.path, a.path)


def gone(title, heading='', text=''):
    """An error page that was sent with a normal status."""
    return any(GONE.search(' '.join(str(t).split())[:160]) for t in (title, heading) if t) and len(text) < 4000


def on_first_pages(title, pages):
    """Is the title printed on one of the first pages of a file? Its main part alone counts only at the top of a page,
    where titles stand: the same words in a sentence belong to another work. A short main part ("Obstructive sleep apnea: ...")
    stands above many articles on one subject, so the rest of the title has to be there as well."""
    pages = [squash(p[:9000]) for p in ([pages] if isinstance(pages, str) else list(pages)[:3])]
    whole = squash(title)
    if len(whole) >= 14 and any(whole[:125] in p for p in pages):
        return True
    text = ' '.join(str(title or '').split())
    main = squash(re.split(r'\s*[:：]\s+|：|\s+[—–-]\s+', text, maxsplit=1)[0])
    if len(main) < (6 if CJK.search(main) else 18):
        return False
    rest = {
        w
        for w in (
            squash(x)
            for x in re.findall(
                r'\w+', text[len(re.split(r'\s*[:：]\s+|：|\s+[—–-]\s+', text, maxsplit=1)[0]) :]
            )
        )
        if len(w) > 3
    }
    for p in pages:
        if main in p[:700]:
            if (
                not rest
                or len(main) >= (12 if CJK.search(main) else 40)
                or sum(w in p[:1500] for w in rest) >= 0.6 * len(rest)
            ):
                return True
    return False
