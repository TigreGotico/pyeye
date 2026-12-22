"""Command execution, builtin selection and download checks (SECURITY.md)."""

from __future__ import annotations

import http.server
import os
import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from pyeye import BUILTIN_REGISTRY, FetchError, ShellDisabledError, execute
from pyeye import builtins, net
from pyeye.builtins import e_exec, e_shell, log_ask
from pyeye.engine import Engine
from pyeye.term import Literal, NamedNode

LOG = "http://www.w3.org/2000/10/swap/log#"
E = "http://eulersharp.sourceforge.net/2003/03swap/log-rules#"
PREFIXES = f"@prefix : <http://ex.org/> . @prefix log: <{LOG}> . @prefix e: <{E}> .\n"


def _touch_rule(predicate: str, command: str) -> str:
    return f'{PREFIXES}{{ "{command}" {predicate} ?O }} => {{ :r :out ?O }} .'


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("predicate", ["log:shell", "e:exec"])
@pytest.mark.parametrize("mode", [{}, {"proof": True, "pass_mode": True}])
def test_commands_are_off_by_default(predicate, mode, monkeypatch):
    started = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: started.append(a))
    with pytest.raises(ShellDisabledError, match="allow_shell=True"):
        execute(rule_strings=[_touch_rule(predicate, "echo hi")], **mode)
    assert started == []


def test_backward_chaining_raises_when_commands_are_off():
    from pyeye.term import Triple, Variable
    query = Triple(Literal("echo hi"), NamedNode(LOG + "shell"), Variable("O"))
    with pytest.raises(ShellDisabledError):
        execute(query=query, forward=False)


def test_allow_shell_runs_an_allowlisted_command():
    r = execute(rule_strings=[_touch_rule("log:shell", "echo hi")], allow_shell=True)
    assert '"hi' in r.triples


def test_cli_allow_shell(tmp_path):
    rules = tmp_path / "r.n3"
    rules.write_text(_touch_rule("log:shell", "echo hi"))
    cmd = [sys.executable, "-m", "pyeye.cli", "--query", str(rules)]
    off = subprocess.run(cmd, capture_output=True, text=True)
    assert off.returncode == 1
    assert "--allow-shell" in off.stderr
    assert off.stdout == ""
    on = subprocess.run([*cmd, "--allow-shell"], capture_output=True, text=True)
    assert on.returncode == 0
    assert '"hi' in on.stdout


@pytest.mark.parametrize("command", [
    "awk 'BEGIN {{ system(\"touch {0}\") }}'",
    "find /dev/null -exec touch {0} ;",
    "sed -n '1e touch {0}' /etc/passwd",
    "uniq /etc/passwd {0}",
    "sort -o {0} /etc/passwd",
    "touch {0}",
])
def test_allowlist_has_no_way_to_start_a_program_or_write(command, tmp_path):
    marker = tmp_path / "marker"
    engine = Engine(allow_shell=True)
    assert e_exec([Literal(command.format(marker))], engine).value == "-1"
    assert not marker.exists()


@pytest.mark.parametrize("command", ["curl", "wget", "ping", "dig", "nslookup", "date", "hostname"])
def test_allowlist_has_no_network_or_system_program(command):
    assert e_exec([Literal(f"{command} --version")], Engine(allow_shell=True)).value == "-1"


def test_path_does_not_pass_as_an_allowlisted_name(tmp_path):
    fake = tmp_path / "cat"
    fake.write_text(f"#!/bin/sh\necho ran > {tmp_path}/marker\n")
    fake.chmod(0o755)
    engine = Engine(allow_shell=True)
    assert e_shell([Literal(str(fake))], engine).value == ""
    assert e_exec([Literal(os.path.relpath(fake))], engine).value == "-1"
    assert not (tmp_path / "marker").exists()


def test_no_shell_interprets_the_command(tmp_path):
    marker = tmp_path / "marker"
    text = f"a; touch {marker} | $(touch {marker}) > {marker}"
    engine = Engine(allow_shell=True)
    assert e_shell([Literal(f"echo {text}")], engine).value == text + "\n"
    assert not marker.exists()


def test_a_command_has_a_time_limit(monkeypatch):
    assert builtins._COMMAND_SECONDS == 30
    monkeypatch.setattr(builtins, "_COMMAND_SECONDS", 0.5)
    start = time.monotonic()
    assert e_exec([Literal("tail -f /dev/null")], Engine(allow_shell=True)).value == "-1"
    assert time.monotonic() - start < 10


def test_command_output_is_capped():
    assert builtins._COMMAND_MAX_BYTES == 1024 * 1024
    engine = Engine(allow_shell=True)
    assert e_shell([Literal("head -c 1048576 /dev/zero")], engine).value == "\0" * 1048576
    for command in ("head -c 1048577 /dev/zero", "cat /dev/zero"):
        assert e_shell([Literal(command)], engine).value == ""
        assert e_exec([Literal(command)], engine).value == "-1"


# --------------------------------------------------------------------------- #
# The builtins argument
# --------------------------------------------------------------------------- #

def test_builtins_dict_replaces_the_default_set(tmp_path):
    secret = tmp_path / "secret"
    secret.write_text("top secret")
    rule = _touch_rule("e:fileString", str(secret))
    assert "top secret" in execute(rule_strings=[rule]).triples
    safe = {k: v for k, v in BUILTIN_REGISTRY.items() if k != E + "fileString"}
    assert "top secret" not in execute(rule_strings=[rule], builtins=safe).triples
    assert "top secret" not in execute(rule_strings=[rule], builtins={}).triples


def test_security_page_example_removes_the_unsafe_builtins():
    page = (Path(__file__).parent.parent / "SECURITY.md").read_text(encoding="utf-8")
    code = page.split("```python\n")[1].split("```")[0]
    scope: dict = {}
    exec(code, scope)
    assert "q" in scope["result"].triples
    assert len(scope["SAFE_BUILTINS"]) == len(BUILTIN_REGISTRY) - 4


def test_is_builtin_reads_the_active_set():
    from pyeye.builtins import log_isBuiltin
    iri = [NamedNode(LOG + "ask")]
    assert log_isBuiltin(iri, Engine()).value == "true"
    assert log_isBuiltin(iri, Engine(builtins={})).value == "false"


def test_closure_engine_keeps_the_restrictions(tmp_path):
    """e:closure runs its own engine on the rules of a named graph."""
    secret = tmp_path / "secret"
    secret.write_text("top secret")
    rule = (f'{PREFIXES}GRAPH :g {{ :a :p :b . {{ "{secret}" e:fileString ?O }}'
            f' => {{ :r :out ?O }} . }}\n'
            '{ :g e:closure :g } => { :done :is true } .')
    assert "top secret" in execute(rule_strings=[rule], pass_mode=True).triples
    safe = {k: v for k, v in BUILTIN_REGISTRY.items() if k != E + "fileString"}
    r = execute(rule_strings=[rule], pass_mode=True, builtins=safe)
    assert '"top secret"' not in r.triples


# --------------------------------------------------------------------------- #
# Downloads
# --------------------------------------------------------------------------- #

TURTLE = b"<http://ex.org/a> <http://ex.org/p> <http://ex.org/b> ."


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.hits.append((self.headers["Host"], self.path))
        if self.path.startswith("/to?"):
            self.send_response(302)
            self.send_header("Location", self.path[4:])
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"#" * 20_000 if self.path == "/big" else TURTLE)

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    srv.hits = []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def fake_dns(server, monkeypatch):
    """Resolve names from a table; send connections for 8.8.8.8 to *server*."""
    table = {"public.test": ["8.8.8.8"], "private.test": ["127.0.0.1"],
             "mixed.test": ["8.8.8.8", "10.0.0.1"]}
    log = {"resolved": [], "connected": []}
    connect = socket.create_connection

    def getaddrinfo(host, port, *args, **kwargs):
        log["resolved"].append(host)
        answer = table[host]
        # A second lookup gets a private address (DNS rebinding).
        table[host] = ["127.0.0.1"]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in answer]

    class FakeSocketModule:
        SOCK_STREAM = socket.SOCK_STREAM
        socket = socket.socket

        @staticmethod
        def getaddrinfo(*args, **kwargs):
            return getaddrinfo(*args, **kwargs)

        @staticmethod
        def create_connection(address, timeout):
            log["connected"].append(address[0])
            assert address[0] == "8.8.8.8"
            return connect(server.server_address, timeout)

    monkeypatch.setattr(net, "socket", FakeSocketModule)
    return log


@pytest.mark.parametrize("scheme", ["http", "HTTP"])
@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "127.1"])
def test_loopback_names_are_refused(server, scheme, host):
    url = f"{scheme}://{host}:{server.server_port}/"
    for argument in ("data_paths", "rule_paths", "query_paths"):
        with pytest.raises(FetchError, match="Blocked URL"):
            execute(**{argument: [url]})
    assert log_ask([Literal(url)], None) is None
    assert server.hits == []


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://ftp.example.org/x"])
def test_other_schemes_are_refused(url):
    assert log_ask([Literal(url)], None) is None
    with pytest.raises(FetchError, match="only http and https"):
        net.fetch(url)
    # As a data path, the text is a local file name and is never downloaded.
    with pytest.raises(FileNotFoundError):
        execute(data_paths=[url])


@pytest.mark.parametrize("address", [
    "127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254",
    "100.64.0.1", "0.0.0.0", "224.0.0.1", "::1", "fe80::1%eth0", "fc00::1",
    "::ffff:127.0.0.1", "2002:7f00:1::", "64:ff9b::7f00:1",
    "::127.0.0.1", "::8.8.8.8", "fec0::1", "64:ff9b:1::1", "2001:db8::1", "ff02::1",
])
def test_non_public_addresses(address):
    assert not net._is_public(address)


@pytest.mark.parametrize("address", ["8.8.8.8", "2606:4700:4700::1111", "::ffff:8.8.8.8"])
def test_public_addresses(address):
    assert net._is_public(address)


def test_connects_to_the_checked_address_without_a_second_lookup(server, fake_dns):
    r = execute(data_paths=["http://public.test/data"], pass_mode=True)
    assert "http://ex.org/p" in r.triples or ":p" in r.triples
    assert fake_dns == {"resolved": ["public.test"], "connected": ["8.8.8.8"]}
    assert server.hits == [("public.test", "/data")]


def test_proxy_variables_are_ignored(server, fake_dns, monkeypatch):
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    assert net.fetch("http://public.test/data") == TURTLE
    assert fake_dns["connected"] == ["8.8.8.8"]


def test_one_private_address_refuses_the_host(server, fake_dns):
    with pytest.raises(FetchError, match="10.0.0.1 is not public"):
        net.fetch("http://mixed.test/")
    assert fake_dns["connected"] == []


@pytest.mark.parametrize("target", ["http://private.test/x", "file:///etc/passwd"])
def test_redirect_targets_are_checked(server, fake_dns, target):
    with pytest.raises(FetchError, match="Blocked URL"):
        net.fetch("http://public.test/to?" + target)
    assert len(server.hits) == 1


def test_redirect_loop_stops(server, fake_dns, monkeypatch):
    monkeypatch.setattr(net, "_checked_addresses", lambda *a: ["8.8.8.8"])
    with pytest.raises(FetchError, match="redirects"):
        net.fetch("http://public.test/to?/to?/to?/to?/to?/to?/to?/to?/")
    assert len(server.hits) == net.MAX_REDIRECTS + 1


def test_document_download_is_capped(server, fake_dns, monkeypatch, tmp_path):
    monkeypatch.setattr(net.fetch, "__kwdefaults__",
                        {**net.fetch.__kwdefaults__, "max_bytes": 10_000})
    with pytest.raises(FetchError, match="larger than 10000 bytes"):
        execute(data_paths=["http://public.test/big"], cache_dir=str(tmp_path))
    assert list(tmp_path.iterdir()) == []


def test_download_defaults():
    assert net.fetch.__kwdefaults__["timeout"] == 30
    assert net.fetch.__kwdefaults__["max_bytes"] == 10 * 1024 * 1024


def test_log_ask_body_is_cut(server, fake_dns):
    assert log_ask([Literal("http://public.test/big")], None).value == "#" * 10_000


# --------------------------------------------------------------------------- #
# Incomplete, slow and encrypted responses
# --------------------------------------------------------------------------- #

@pytest.fixture
def raw_server(monkeypatch):
    """Return a function that serves a list of byte strings on public.test."""
    listeners = []
    monkeypatch.setattr(net, "_checked_addresses", lambda *a: ["8.8.8.8"])

    def serve(parts, *, delay=0.0, context=None):
        listener = socket.create_server(("127.0.0.1", 0))
        listeners.append(listener)

        def run():
            try:
                conn, _ = listener.accept()
                with conn if context is None else context.wrap_socket(
                        conn, server_side=True) as conn:
                    conn.recv(65536)
                    for part in parts:
                        conn.sendall(part)
                        time.sleep(delay)
            except OSError:
                pass   # the client closed the connection first

        threading.Thread(target=run, daemon=True).start()
        connect = socket.socket.connect

        def create_connection(address, timeout):
            sock = socket.socket()
            sock.settimeout(timeout)
            connect(sock, listener.getsockname())
            return sock

        monkeypatch.setattr(net.socket, "create_connection", create_connection)

    yield serve
    for listener in listeners:
        listener.close()


FACTS = b"<urn:a> <urn:p> <urn:b> .\n<urn:c> <urn:p> <urn:d> .\n"
OK = b"HTTP/1.1 200 OK\r\n"
CHUNKED = OK + b"Transfer-Encoding: chunked\r\n\r\n"


@pytest.mark.parametrize("response", [
    OK + b"Content-Length: 52\r\n\r\n" + FACTS[:26],
    OK + b"Content-Length: 52\r\n\r\n",
    OK + b"Content-Length: x\r\n\r\n" + FACTS[:26],
    CHUNKED + b"1a\r\n" + FACTS[:26] + b"\r\n",
    CHUNKED + b"34\r\n" + FACTS[:26],
    CHUNKED,
    OK + b"Content-Len",
    OK,
], ids=["body", "no-body", "bad-length", "between-chunks", "in-chunk",
        "no-chunk", "in-header", "after-status"])
def test_an_incomplete_response_is_an_error_and_is_not_cached(
        raw_server, tmp_path, response):
    raw_server([response])
    with pytest.raises(FetchError):
        execute(data_paths=["http://public.test/"], cache_dir=str(tmp_path))
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("response", [
    OK + b"Content-Length: 52\r\n\r\n" + FACTS,
    CHUNKED + b"1a\r\n" + FACTS[:26] + b"\r\n1a\r\n" + FACTS[26:] + b"\r\n0\r\n\r\n",
    OK + b"\r\n" + FACTS,
], ids=["length", "chunked", "until-close"])
def test_a_complete_response_is_read_in_full(raw_server, response):
    assert len(FACTS) == 52
    raw_server([response])
    assert net.fetch("http://public.test/") == FACTS


@pytest.mark.parametrize("parts", [
    # Each response is complete after about 6 seconds.
    [bytes([b]) for b in OK + b"X-Slow: " + b"x" * 11 + b"\r\n\r\n"],
    [b"HTTP/1.1 100 Continue\r\n\r\n"] * 40 + [OK + b"\r\n"],
    [OK + b"Content-Length: 40\r\n\r\n"] + [b"#"] * 40,
], ids=["header", "continue", "body"])
def test_one_deadline_covers_headers_and_body(raw_server, parts):
    raw_server(parts, delay=0.15)
    start = time.monotonic()
    with pytest.raises(FetchError, match="time limit|timed out"):
        net.fetch("http://public.test/", timeout=1)
    assert time.monotonic() - start < 4


def test_the_deadline_covers_redirects(raw_server, monkeypatch):
    deadlines = []

    def refuse(addresses, port, deadline):
        deadlines.append(deadline)
        if len(deadlines) == 2:
            raise FetchError("stop")
        return connect(addresses, port, deadline)

    raw_server([OK.replace(b"200 OK", b"302 Found") + b"Location: /next\r\n\r\n"])
    connect = net._connect
    monkeypatch.setattr(net, "_connect", refuse)
    with pytest.raises(FetchError, match="stop"):
        net.fetch("http://public.test/")
    assert deadlines[0] == deadlines[1]


TLS = Path(__file__).parent / "tls"


@pytest.fixture
def tls_context():
    """A server context with a self-signed certificate for public.test."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(TLS / "cert.pem", TLS / "key.pem")
    return context


def test_https_accepts_a_trusted_certificate(raw_server, tls_context, monkeypatch):
    monkeypatch.setenv("SSL_CERT_FILE", str(TLS / "cert.pem"))
    raw_server([OK + b"Content-Length: 52\r\n\r\n" + FACTS], context=tls_context)
    assert net.fetch("https://public.test/") == FACTS


def test_https_refuses_an_untrusted_certificate(raw_server, tls_context):
    raw_server([OK + b"Content-Length: 52\r\n\r\n" + FACTS], context=tls_context)
    with pytest.raises(FetchError, match="CERTIFICATE_VERIFY_FAILED"):
        net.fetch("https://public.test/")


def test_https_refuses_a_certificate_for_another_host(
        raw_server, tls_context, monkeypatch):
    monkeypatch.setenv("SSL_CERT_FILE", str(TLS / "cert.pem"))
    raw_server([OK + b"Content-Length: 52\r\n\r\n" + FACTS], context=tls_context)
    with pytest.raises(FetchError, match="Hostname mismatch"):
        net.fetch("https://other.test/")
