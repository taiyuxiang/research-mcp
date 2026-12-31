"""Reject authentication material before a request is sent or saved."""

import ipaddress
import re
from urllib.parse import unquote, urlsplit, urlunsplit

_KEYS = r'(?:access[_-]?token|refresh[_-]?token|id[_-]?token|token|signature|sig|api[_-]?key|access[_-]?key|key|code|client[_-]?secret|client[_-]?id|secret|password|passwd|auth\w*|ticket|jwt|credential\w*|session\w*|csrf|x-amz-[\w-]+|x-goog-[\w-]+)'


def sensitive(value):
    """A parameter, a user name or a long secret in an address. An ordinary word in a title or a path is none of these."""
    decoded = str(value)
    for _ in range(4):
        previous = decoded
        decoded = unquote(decoded)
        if decoded == previous:
            break
    if re.search(r'%[0-9a-f]{2}', decoded, re.I) and '://' in decoded and re.search(r'[?#]', decoded):
        return True
    if re.search(r'(?i)https?://[^/\s]*@|\bbearer\s+[a-z0-9._~-]{8,}', decoded):
        return True
    if re.search(r'(?i)(?:^|[?&#;/\s])' + _KEYS + r'\s*=\s*[^\s&]', decoded):
        return True
    return bool(
        '://' in decoded and re.search(r'(?i)/(?:' + _KEYS + r')[/:](?=[\w.~-]*\d)[\w.~-]{12,}', decoded)
    )


def public(url):
    try:
        if not isinstance(url, str) or len(url) > 1700 or re.search(r'[\x00-\x20<>\\"]', url):
            return ''
        u = urlsplit(url)
        host = (u.hostname or '').lower().strip('.')
        if (
            u.scheme != 'https'
            or u.port not in (443, None)
            or '.' not in host
            or u.username is not None
            or u.password is not None
        ):
            return ''
        try:
            if not ipaddress.ip_address(host).is_global:
                return ''
        except ValueError:
            if host.endswith(
                ('.local', '.internal', '.localdomain', '.localhost', '.lan', '.home', '.onion', '.arpa')
            ) or re.fullmatch(r'[.0-9]+', host):
                return ''
        if re.match(
            r'^(?:accounts|login|sso|myaccount|mail|inbox|outlook|auth|drive|docs|canvas|portal|secure|localhost)\.',
            host,
        ):
            return ''
        if sensitive(url) or re.search(
            r'(?i)/(?:login|signin|oauth|saml|session|account|redirector)(?:/|[?#]|$)', url
        ):
            return ''
        if not re.fullmatch(r'[a-z0-9.-]+', host) or '..' in host or '%' in u.netloc:
            return ''
        if not host[-1:].isalpha():
            return ''
        return urlunsplit(('https', host, u.path or '/', u.query, u.fragment))
    except (ValueError, AttributeError):
        return ''
