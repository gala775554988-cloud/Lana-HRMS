"""Outbound destination guard (RC58): SSRF/DNS-rebinding defence.

Every server-side HTTPS request to a configured destination (integration
webhooks, OIDC discovery/token/JWKS) must pass through here. The hostname
is resolved once, every resolved address must be globally routable, and
the TLS connection is pinned to a validated address while SNI and
certificate verification still use the original hostname, which removes
the DNS TOCTOU window between validation and connect.

Private destinations are denied by default. An internal provider can be
allowed only by listing its exact hostname in
MADAR_EGRESS_ALLOW_PRIVATE_HOSTS (comma separated, empty by default);
production_guard refuses that setting in production unless the owner
also sets MADAR_EGRESS_PRIVATE_OWNER_APPROVED=1.
"""
import http.client, ipaddress, os, socket, ssl, urllib.parse, urllib.request

METADATA = {ipaddress.ip_address('169.254.169.254'), ipaddress.ip_address('fd00:ec2::254')}

class EgressError(OSError, ValueError):  # OSError keeps outbox error taxonomy stable
    pass

def _allow_private_hosts():
    return {h.strip().lower().rstrip('.') for h in os.environ.get('MADAR_EGRESS_ALLOW_PRIVATE_HOSTS', '').split(',') if h.strip()}

def _is_public(ip):
    return ip not in METADATA and ip.is_global and not (
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
        or ip.is_multicast or ip.is_unspecified)

def resolve_public(hostname, port=443, *, resolver=None):
    """Return validated IP strings for hostname, or raise EgressError.

    Fails closed: DNS errors, empty answers, and any single non-public
    address in a mixed answer reject the whole destination.
    """
    host = (hostname or '').lower().rstrip('.')
    if not host:
        raise EgressError('missing destination host')
    allow_private = host in _allow_private_hosts()
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        addresses = [literal]
    else:
        resolve = resolver or socket.getaddrinfo
        try:
            infos = resolve(host, port, proto=socket.IPPROTO_TCP)
        except (OSError, UnicodeError):
            raise EgressError('destination DNS resolution failed')
        addresses = []
        for info in infos:
            try:
                ip = ipaddress.ip_address(info[4][0])
            except (ValueError, IndexError, TypeError):
                raise EgressError('destination DNS answer invalid')
            if ip not in addresses:
                addresses.append(ip)
    if not addresses:
        raise EgressError('destination DNS answer empty')
    if not allow_private and not all(_is_public(ip) for ip in addresses):
        raise EgressError('destination resolves to a non-public address')
    return [str(ip) for ip in addresses]

class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, pinned_ip, **kwargs):
        super().__init__(host, **kwargs)
        self._pinned_ip = pinned_ip
    def connect(self):
        self.sock = socket.create_connection((self._pinned_ip, self.port), self.timeout, self.source_address)
        if self._tunnel_host:
            self._tunnel()
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self.host)

class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, pinned_ip, context=None):
        super().__init__(context=context)
        self._pinned_ip = pinned_ip
    def https_open(self, req):
        return self.do_open(lambda host, **kw: _PinnedHTTPSConnection(host, self._pinned_ip, **kw), req, context=self._context)

def open_https(request, *, timeout=5, redirect_handler=None, resolver=None):
    """Validate request's destination and open it pinned to a public IP.

    Only https URLs without credentials are accepted. Redirect handling is
    the caller's handler (the codebase forbids redirects); no proxy
    handler is installed, so environment proxies cannot reroute traffic.
    """
    url = request.full_url if hasattr(request, 'full_url') else str(request)
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
        raise EgressError('invalid outbound destination')
    port = parsed.port or 443
    addresses = resolve_public(parsed.hostname, port, resolver=resolver)
    handlers = [_PinnedHTTPSHandler(addresses[0], context=ssl.create_default_context())]
    if redirect_handler is not None:
        handlers.append(redirect_handler)
    opener = urllib.request.build_opener(*handlers)
    return opener.open(request, timeout=timeout)

# --- Item 10: bounded retry for transient failures only -------------------
# open_https itself stays single-attempt: SSO/OIDC callers must not silently
# replay a token request.  Callers whose payload is idempotent (integration
# outbox: stable Idempotency-Key + identical body/signature per event) opt
# in via retry().  Permanent failures -- DNS/SSRF guard rejections, TLS
# certificate errors, 4xx other than 408/425/429, malformed destinations --
# are never retried, so a retry can never duplicate a financial effect or
# hammer a misconfigured destination.
import random as _random
import time as _time
import urllib.error as _urlerror

TRANSIENT_STATUS = frozenset({408, 425, 429})


def is_transient_status(status):
    return status in TRANSIENT_STATUS or 500 <= int(status) <= 599


def is_transient_error(exc):
    if isinstance(exc, EgressError):
        return False  # guard/DNS/private-address: configuration, not transient
    if isinstance(exc, _urlerror.HTTPError):
        return is_transient_status(exc.code)
    if isinstance(exc, _urlerror.URLError):
        return is_transient_error(exc.reason) if isinstance(
            exc.reason, BaseException) else False
    if isinstance(exc, ssl.SSLError):
        return False  # certificate/protocol failures do not heal by retrying
    return isinstance(exc, (TimeoutError, ConnectionError))


def _retry_after(exc, cap):
    headers = getattr(exc, 'headers', None) or getattr(exc, 'hdrs', None)
    value = headers.get('Retry-After') if headers else None
    try:
        return max(0.0, min(float(value), cap))
    except (TypeError, ValueError):
        return None


def retry(call, *, attempts=3, base_delay=0.5, max_delay=4.0,
          sleep=_time.sleep, rand=_random.uniform):
    """Run ``call`` retrying only transient errors, exponential backoff.

    At most ``attempts`` total tries (clamped 1..4); delay before retry n is
    min(max_delay, base_delay * 2**n) plus up to 25% jitter, honouring a
    capped Retry-After on 429/503.  The last error is re-raised unchanged.
    """
    attempts = max(1, min(int(attempts), 4))
    for attempt in range(attempts):
        try:
            return call()
        except Exception as exc:
            if attempt == attempts - 1 or not is_transient_error(exc):
                raise
            delay = min(max_delay, base_delay * 2 ** attempt)
            delay = _retry_after(exc, max_delay) or delay
            sleep(delay + rand(0, delay * 0.25))
