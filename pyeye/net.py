"""HTTP download with server-side request forgery (SSRF) protection.

Every hop of a request, the first URL and each redirect target, goes through
the same steps: check the scheme, resolve the host, refuse the hop when any
resolved address is not public, then connect to one of the checked addresses.
The host is never resolved a second time. One deadline covers all hops.
"""

from __future__ import annotations

import http.client
import io
import ipaddress
import socket
import ssl
import time
import urllib.parse

MAX_REDIRECTS = 5
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_GLOBAL_UNICAST = ipaddress.ip_network("2000::/3")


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
        elif ip not in _GLOBAL_UNICAST:
            return False
    return ip.is_global and not ip.is_multicast


def _remaining(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError("the time limit is over")
    return left


class _DeadlineSocket(io.RawIOBase):
    """The read side of a socket, with one deadline for all reads.

    A socket timeout alone limits each read, so a server that sends one byte
    at a time could hold the connection open without end.
    """

    def __init__(self, sock: socket.socket, deadline: float) -> None:
        self._sock = sock
        self._deadline = deadline
        self.ended = False

    def makefile(self, mode: str) -> io.BufferedReader:
        """The one socket method that ``HTTPResponse`` calls."""
        return io.BufferedReader(self)

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        self._sock.settimeout(_remaining(self._deadline))
        count = self._sock.recv_into(buffer)
        self.ended = count == 0
        return count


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


def _connect(addresses: list[str], port: int, deadline: float) -> socket.socket:
    error: OSError | None = None
    for address in addresses:
        try:
            return socket.create_connection((address, port), _remaining(deadline))
        except OSError as exc:
            error = exc
    raise FetchError(f"Cannot connect to {addresses}: {error}")


def _open(url: str, deadline: float) -> socket.socket:
    """Connect to a checked address of *url* and send a GET request."""
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as exc:
        raise FetchError(f"Invalid URL {url}: {exc}") from exc
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FetchError(f"Blocked URL (only http and https are allowed): {url}")

    host = parts.hostname
    sock = _connect(_checked_addresses(url, host, port), port, deadline)
    try:
        if parts.scheme == "https":
            sock.settimeout(_remaining(deadline))
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
            conn = http.client.HTTPSConnection(host, port)
        else:
            conn = http.client.HTTPConnection(host, port)
        # With a socket already set, http.client does not resolve or connect.
        conn.sock = sock
        sock.settimeout(_remaining(deadline))
        target = urllib.parse.quote(parts.path or "/", safe="/%:@!$&'()*+,;=~-._")
        if parts.query:
            target += "?" + urllib.parse.quote(parts.query, safe="/?%:@!$&'()*+,;=~-._")
        conn.request("GET", target, headers={
            "Accept": "text/n3, text/turtle, */*;q=0.1",
            "User-Agent": "pyeye",
            "Connection": "close",
        })
    except BaseException:
        sock.close()
        raise
    return sock


def fetch(url: str, *, max_bytes: int = MAX_DOCUMENT_BYTES,
          truncate: bool = False, timeout: float = 30.0) -> bytes:
    """Return the body of *url*, at most *max_bytes* long.

    A longer body raises ``FetchError``, or is cut when *truncate* is true.
    *timeout* limits the whole download, redirects included; only the name
    lookup has the time limit of the system resolver instead.
    Proxy environment variables are ignored: a proxy would resolve the host
    itself, after the address check.
    """
    deadline = time.monotonic() + timeout
    for _ in range(MAX_REDIRECTS + 1):
        try:
            with _open(url, deadline) as sock:
                reader = _DeadlineSocket(sock, deadline)
                response = http.client.HTTPResponse(reader, method="GET")
                response.begin()
                if reader.ended:
                    raise FetchError(f"Incomplete headers: {url}")
                location = response.getheader("Location")
                if response.status in _REDIRECT_STATUSES and location:
                    url = urllib.parse.urljoin(url, location)
                    continue
                if response.status != 200:
                    raise FetchError(f"HTTP status {response.status} for {url}")
                return _read_body(response, url, max_bytes, truncate)
        except (OSError, http.client.HTTPException) as exc:
            raise FetchError(f"Cannot download {url}: {exc}") from exc
    raise FetchError(f"More than {MAX_REDIRECTS} redirects for {url}")


def _read_body(response: http.client.HTTPResponse, url: str, max_bytes: int,
               truncate: bool) -> bytes:
    declared = response.length   # None for a chunked body or without a length
    if (declared is None and not response.chunked
            and response.getheader("Content-Length") is not None):
        raise FetchError(f"Invalid Content-Length: {url}")
    body = bytearray()
    # An unfinished chunked body raises IncompleteRead here.
    while chunk := response.read1(65536):
        body += chunk
        if len(body) > max_bytes:
            if truncate:
                return bytes(body[:max_bytes])
            raise FetchError(f"Response is larger than {max_bytes} bytes: {url}")
    if declared is not None and len(body) < declared:
        raise FetchError(
            f"Incomplete body, {len(body)} of {declared} bytes: {url}")
    return bytes(body)
