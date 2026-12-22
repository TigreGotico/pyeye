"""HTTP download with server-side request forgery (SSRF) protection.

Every hop of a request, the first URL and each redirect target, goes through
the same steps: check the scheme, resolve the host, refuse the hop when any
resolved address is not public, then connect to one of the checked addresses.
The host is never resolved a second time.
"""

from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import time
import urllib.parse

MAX_REDIRECTS = 5
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


class FetchError(ValueError):
    """A download was refused or failed."""


def is_http_url(text: str) -> bool:
    return text.lower().startswith(("http://", "https://"))


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.partition("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        # These forms carry an IPv4 address, which is the real destination.
        embedded = ip.ipv4_mapped or ip.sixtofour
        if embedded is None and ip in _NAT64:
            embedded = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if embedded is not None:
            ip = embedded
    return ip.is_global and not ip.is_multicast


def _checked_addresses(url: str, host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise FetchError(f"Cannot resolve {host}: {exc}") from exc
    addresses = list(dict.fromkeys(info[4][0] for info in infos))
    for address in addresses:
        if not _is_public(address):
            raise FetchError(
                f"Blocked URL (address {address} is not public): {url}")
    return addresses


def _connect(addresses: list[str], port: int, timeout: float) -> socket.socket:
    error: OSError | None = None
    for address in addresses:
        try:
            return socket.create_connection((address, port), timeout)
        except OSError as exc:
            error = exc
    raise FetchError(f"Cannot connect to {addresses}: {error}")


def _open(url: str, timeout: float) -> http.client.HTTPConnection:
    """Send a GET request for *url* to a checked address."""
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as exc:
        raise FetchError(f"Invalid URL {url}: {exc}") from exc
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FetchError(f"Blocked URL (only http and https are allowed): {url}")

    host = parts.hostname
    sock = _connect(_checked_addresses(url, host, port), port, timeout)
    if parts.scheme == "https":
        sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        conn = http.client.HTTPSConnection(host, port, timeout=timeout)
    else:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
    # With a socket already set, http.client does not resolve or connect.
    conn.sock = sock
    target = urllib.parse.quote(parts.path or "/", safe="/%:@!$&'()*+,;=~-._")
    if parts.query:
        target += "?" + urllib.parse.quote(parts.query, safe="/?%:@!$&'()*+,;=~-._")
    conn.request("GET", target, headers={
        "Accept": "text/n3, text/turtle, */*;q=0.1",
        "User-Agent": "pyeye",
        "Connection": "close",
    })
    return conn


def fetch(url: str, *, max_bytes: int = MAX_DOCUMENT_BYTES,
          truncate: bool = False, timeout: float = 30.0) -> bytes:
    """Return the body of *url*, at most *max_bytes* long.

    A longer body raises ``FetchError``, or is cut when *truncate* is true.
    *timeout* limits each socket operation and the download of the body.
    Proxy environment variables are ignored: a proxy would resolve the host
    itself, after the address check.
    """
    for _ in range(MAX_REDIRECTS + 1):
        try:
            conn = _open(url, timeout)
            try:
                response = conn.getresponse()
                location = response.getheader("Location")
                if response.status in _REDIRECT_STATUSES and location:
                    url = urllib.parse.urljoin(url, location)
                    continue
                if response.status != 200:
                    raise FetchError(f"HTTP status {response.status} for {url}")
                return _read_body(response, url, max_bytes, truncate,
                                  time.monotonic() + timeout)
            finally:
                conn.close()
        except (OSError, http.client.HTTPException) as exc:
            raise FetchError(f"Cannot download {url}: {exc}") from exc
    raise FetchError(f"More than {MAX_REDIRECTS} redirects for {url}")


def _read_body(response: http.client.HTTPResponse, url: str, max_bytes: int,
               truncate: bool, deadline: float) -> bytes:
    body = bytearray()
    while chunk := response.read1(65536):
        body += chunk
        if len(body) > max_bytes:
            if truncate:
                return bytes(body[:max_bytes])
            raise FetchError(f"Response is larger than {max_bytes} bytes: {url}")
        if time.monotonic() > deadline:
            raise FetchError(f"Download took too long: {url}")
    return bytes(body)
