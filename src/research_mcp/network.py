"""Anonymous HTTPS transport. Trust decisions are made by the operator, not tool arguments."""

import http.client
import ipaddress
import json
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urljoin, urlsplit

from .safety import public

METADATA = frozenset(
    {
        "clinicaltrials.gov",
        "api.fda.gov",
        "api.crossref.org",
        "api.openalex.org",
        "www.ebi.ac.uk",
        "eutils.ncbi.nlm.nih.gov",
        "export.arxiv.org",
    }
)
ARTICLES = frozenset(
    {
        "arxiv.org",
        "www.arxiv.org",
        "pmc.ncbi.nlm.nih.gov",
        "pubmed.ncbi.nlm.nih.gov",
        "europepmc.org",
        "www.ebi.ac.uk",
        "doi.org",
        "www.ncbi.nlm.nih.gov",
    }
)
MAX_BYTES = 24 * 1024 * 1024


class Refused(ValueError):
    pass


@dataclass(frozen=True)
class Response:
    status_code: int
    content: bytes
    mime: str
    url: str

    @property
    def text(self):
        return self.content.decode('utf-8-sig', errors='replace')

    def json(self):
        return json.loads(self.content)


def safe_addresses(host):
    answers = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not answers:
        raise Refused('unresolved_host')
    checked = []
    for af, kind, proto, _, addr in answers:
        ip = ipaddress.ip_address(addr[0])
        if (
            not ip.is_global
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_unspecified
            or getattr(ip, 'ipv4_mapped', None)
            or getattr(ip, 'sixtofour', None)
            or getattr(ip, 'teredo', None)
        ):
            raise Refused('non_public_destination')
        checked.append((af, kind, proto, addr))
    return checked


class PinnedHTTPS(http.client.HTTPSConnection):
    def connect(self):
        # Resolve once; connect the socket to that address and verify the original DNS name.
        end = time.monotonic() + self.timeout
        for af, kind, proto, addr in safe_addresses(self.host):
            if time.monotonic() >= end:
                break
            raw = socket.socket(af, kind, proto)
            try:
                raw.settimeout(max(0.2, end - time.monotonic()))
                raw.connect(addr)
                self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
                return
            except ssl.SSLError:
                raw.close()
                raise
            except OSError:
                raw.close()
        raise Refused("connection_failed")


class Network:
    def __init__(self, online=False, hosts=()):
        self.online = online
        self.hosts = frozenset(hosts)
        self.lock = threading.Lock()
        self.next_request = {}
        self.counts = {}

    def _allow(self, url, provider=False):
        if not self.online:
            raise Refused("network_disabled")
        clean = public(url)
        if not clean:
            raise Refused('unsafe_url')
        parts = urlsplit(clean)
        allowed = METADATA if provider else ARTICLES | self.hosts
        if parts.hostname not in allowed:
            raise Refused('host_not_enabled')
        if parts.hostname in METADATA and not provider and parts.hostname != 'www.ebi.ac.uk':
            raise Refused('use_academic_search')
        return parts

    def get(self, url, *, provider=False):
        until = time.monotonic() + 32
        for _ in range(5):
            parts = self._allow(url, provider)
            host = parts.hostname
            with self.lock:
                pause = self.next_request.get(host, 0) - time.monotonic()
                if pause > 4 or time.monotonic() + max(0, pause) > until:
                    raise Refused('rate_limited')
                if pause > 0:
                    time.sleep(pause)
                self.next_request[host] = time.monotonic() + (3.2 if host == 'export.arxiv.org' else 0.5)
                self.counts[host] = self.counts.get(host, 0) + 1
            path = quote(parts.path or '/', safe="/-_.~!$&'()*+,;=:@%")
            if parts.query:
                path += '?' + quote(parts.query, safe="/?-_.~!$&'()*+,;=:@%")
            # No proxy settings, .netrc, cookies, credentials, referer or client-specific headers.
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            tls.load_default_certs()
            conn = PinnedHTTPS(host, timeout=max(0.2, min(13, until - time.monotonic())), context=tls)
            try:
                conn.request(
                    'GET',
                    path,
                    headers={
                        'User-Agent': 'Research-MCP-Public/7.9.1',
                        'Accept-Encoding': 'identity',
                        'Connection': 'close',
                    },
                )
                res = conn.getresponse()
                if res.status in (301, 302, 303, 307, 308):
                    target = res.getheader('Location')
                    if not target:
                        raise Refused('invalid_redirect')
                    url = urljoin(parts.geturl(), target)
                    continue
                if res.status in (429, 503):
                    retry = res.getheader('Retry-After', '')
                    try:
                        seconds = (
                            int(retry)
                            if retry.isdigit()
                            else parsedate_to_datetime(retry).timestamp() - time.time()
                        )
                    except (ValueError, TypeError, OverflowError):
                        seconds = 60
                    with self.lock:
                        self.next_request[host] = time.monotonic() + max(1, seconds)
                if res.status != 200:
                    return Response(res.status, b'', '', parts.geturl())
                if res.getheader('Content-Encoding', 'identity').lower() != 'identity':
                    raise Refused('unsupported_encoding')
                if res.length is not None and res.length > MAX_BYTES:
                    raise Refused('body_limit')
                mime = res.getheader('Content-Type', '').split(';')[0].lower()
                buf = bytearray()
                while True:
                    if time.monotonic() > until:
                        raise Refused('timeout')
                    chunk = res.read1(65536)
                    if not chunk:
                        break
                    buf.extend(chunk)
                    if len(buf) > MAX_BYTES:
                        raise Refused('body_limit')
                if res.length:
                    raise Refused('incomplete_response')
                return Response(200, bytes(buf), mime, parts.geturl())
            finally:
                conn.close()
        raise Refused("redirect_limit")
