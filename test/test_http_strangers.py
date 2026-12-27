"""What a client without the shared secret can do to a daemon: neither fill its memory, nor
keep its threads busy."""

import contextlib
import functools
import http.client
import logging
import os
import re
import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import trustme
from cheroot.errors import FatalSSLAlert
from http_test_server import SECRET, http_daemon_serving

from shinken import http_server
from shinken.http_client import HTTPClient, HTTPException
from shinken.misc.common import RateLimiter

HEAD = b" HTTP/1.1\r\nHost: daemon\r\n"
TRUSTED = b"X-Shinken-Token: " + SECRET.encode() + b"\r\n"


class API:
    """Seen by the clients of a daemon. The server of the tests has two threads."""

    def __init__(self):
        self.received = []
        self.nb_calls = 0

    def ping(self):
        return "pong"
    ping.need_lock = False

    def get_running_id(self):
        self.nb_calls += 1
        return "42"
    get_running_id.need_lock = False

    def get_broks(self, seconds=0):
        time.sleep(float(seconds))
        return "x" * 3000000
    get_broks.need_lock = False

    def put_conf(self, conf):
        self.received.append(conf)
    put_conf.method = "post"


@pytest.fixture(scope="module")
def certificates(tmp_path_factory):
    directory = tmp_path_factory.mktemp("certificates")
    authority = trustme.CA()
    certificate = authority.issue_cert("127.0.0.1")
    paths = {"ca_cert": str(directory / "ca"), "ssl_key": str(directory / "key"),
             "ssl_cert": str(directory / "cert")}
    authority.cert_pem.write_to_path(paths["ca_cert"])
    certificate.private_key_pem.write_to_path(paths["ssl_key"])
    certificate.cert_chain_pems[0].write_to_path(paths["ssl_cert"])
    return paths


@pytest.fixture
def api():
    return API()


@pytest.fixture
def port(api):
    with http_daemon_serving(api) as port:
        yield port


@pytest.fixture
def tls_port(api, certificates):
    with http_daemon_serving(api, use_ssl=True, **certificates) as port:
        yield port


@contextlib.contextmanager
def connected(port, *data, tls=None):
    """A connection that has sent some data; ``tls`` is the file of the authority."""
    with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
        if tls:
            context = ssl.create_default_context(cafile=tls)
            sock = context.wrap_socket(sock, server_hostname="127.0.0.1")
        with sock:
            for part in data:
                sock.sendall(part)
            yield sock


def read_all(sock):
    """What the server sends until it closes the connection."""
    data = b""
    with contextlib.suppress(ConnectionResetError):
        while chunk := sock.recv(65536):
            data += chunk
    return data


def assert_answers(port, seconds=2.0, **options):
    """A client of ours is served at once."""
    start = time.monotonic()
    client = HTTPClient("127.0.0.1", port, timeout=5, shared_secret=SECRET, **options)
    for _ in range(3):
        assert client.get("ping") == "pong"
        assert client.get("get_running_id") == "42"
    assert time.monotonic() - start < seconds


# ----------------------------------------------------------------------- memory

SERVER = """
import sys
from http_test_server import http_daemon_serving
from test_http_strangers import API
with http_daemon_serving(API()) as port:
    print(port, flush=True)
    sys.stdin.read()
"""


def peak_memory(pid):
    status = Path("/proc/%d/status" % pid).read_text()
    return int(re.search(r"VmHWM:\s*(\d+) kB", status).group(1)) // 1024


@pytest.fixture
def server_process():
    """The port and the process id of a daemon, alone in its process."""
    directory = os.path.dirname(os.path.abspath(__file__))
    path = os.pathsep.join([directory, os.path.dirname(directory), *sys.path])
    process = subprocess.Popen([sys.executable, "-c", SERVER], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, text=True,
                               env={**os.environ, "PYTHONPATH": path})
    try:
        yield int(process.stdout.readline()), process.pid
    finally:
        process.communicate()


SIZE = 100 * 1024 * 1024


@pytest.mark.parametrize("head, status", [
    (b"POST /put_conf" + HEAD + b"Content-Length: %d\r\n\r\n" % SIZE, b"401"),
    (b"POST /unknown" + HEAD + b"Content-Length: %d\r\n\r\n" % SIZE, b"404"),
    (b"POST /ping" + HEAD + b"Content-Length: %d\r\n\r\n" % SIZE, b"405"),
    (b"GET /ping" + HEAD + b"Content-Length: %d\r\n\r\n" % SIZE, b"200"),
    (b"GET /" + HEAD + b"Content-Length: %d\r\n\r\n" % SIZE, b"200"),
    (b"POST /put_conf" + HEAD + b"Transfer-Encoding: chunked\r\n\r\n%x\r\n" % SIZE, b"411"),
    (b"GET /ping" + HEAD + b"Transfer-Encoding: chunked\r\n\r\n%x\r\n" % SIZE, b"411"),
    (b"POST /put_conf" + HEAD + b"Content-Length: -1\r\n\r\n", b"400"),
    (b"POST /put_conf" + HEAD + b"Content-Length: %d\r\n\r\n" % 1024 ** 4, b"413"),
    (b"GET /ping" + HEAD + b"X-Endless: ", b"413"),
    (b"GET /", b"414"),
], ids=["refused", "unknown page", "wrong method", "public page", "root", "chunked",
        "chunked public page", "negative length", "too large", "endless header", "endless line"])
def test_memory(server_process, head, status):
    port, pid = server_process
    before = peak_memory(pid)
    block = b"A" * 1024 * 1024
    with connected(port, head) as sock:
        with contextlib.suppress(OSError):  # The server is free to close
            for _ in range(SIZE // len(block)):
                sock.sendall(block)
        assert sock.recv(4096).startswith(b"HTTP/1.1 " + status)
    assert peak_memory(pid) - before < 20
    assert_answers(port)


# ---------------------------------------------------------------------- threads

@pytest.mark.parametrize("data", [
    b"",
    b"GET /ping HT",
    b"GET /ping" + HEAD + b"X-Header: ",
    b"POST /put_conf" + HEAD + b"Content-Length: 90000\r\n\r\nA",
    b"POST /put_conf" + HEAD + b"Content-Length: 1000000\r\n\r\nA",
    b"POST /unknown" + HEAD + b"Content-Length: 1000000\r\n\r\nA",
    b"POST /put_conf" + HEAD + b"Transfer-Encoding: chunked\r\n\r\nA",
], ids=["silent", "first line", "headers", "body", "large body", "unknown page", "chunked"])
def test_client_that_stops_in_the_middle(port, data):
    with contextlib.ExitStack() as clients:
        for _ in range(8):
            clients.enter_context(connected(port, data))
        time.sleep(0.2)
        assert_answers(port)


def test_silent_client_of_a_tls_port(tls_port, certificates):
    for tls, data in ((None, b""), (None, b"\x16\x03\x01\x02"), (certificates["ca_cert"], b""),
                      (certificates["ca_cert"], b"GET /ping HT")):
        with contextlib.ExitStack() as clients:
            for _ in range(8):
                clients.enter_context(connected(tls_port, data, tls=tls))
            time.sleep(0.2)
            assert_answers(tls_port, use_ssl=True)


def test_answers_to_strangers_are_short(port):
    """The address was repeated in the page, with each quote as six characters."""
    quotes = b"'" * 60000
    for data, status in ((b"GET /" + quotes, b"404"), (b"GET /get_running_id?" + quotes, b"401"),
                         (b"POST /ping?" + quotes, b"405")):
        with connected(port, data + HEAD + b"\r\n") as sock:
            answer = read_all(sock)
        assert answer.startswith(b"HTTP/1.1 " + status)
        assert len(answer) < 1000


def test_client_that_does_not_read_the_answers(port):
    """Thousands of requests on a connection: the answers fill the buffers of the network."""
    request = b"GET /ping" + HEAD + b"\r\n"
    with contextlib.ExitStack() as clients:
        for _ in range(4):
            sock = clients.enter_context(connected(port))
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 2048)
            sock.settimeout(1)
            with contextlib.suppress(OSError):
                sock.sendall(request * 100000)
        assert_answers(port)


TWO_REQUESTS = (b"GET /ping" + HEAD + b"\r\n") * 2


@pytest.mark.parametrize("data", [
    TWO_REQUESTS,
    b"POST /put_conf" + HEAD + b"Content-Length: 90000\r\n\r\n\r\n\r\n",
    b"GET /ping" + HEAD + b"X-Header: " + b"A" * 200000,
    b"GET /ping" + HEAD + TRUSTED + b"Connection: close\r\n\r\n" + TWO_REQUESTS,
], ids=["two requests", "empty line in a refused body", "too large", "after ours"])
def test_input_that_nobody_reads(port, tls_port, certificates, monkeypatch, data):
    """The connection was given to a thread again and again, for ten seconds."""
    calls = []
    communicate = http_server.Connection.communicate

    def counted(connection):
        calls.append(connection)
        return communicate(connection)

    monkeypatch.setattr(http_server.Connection, "communicate", counted)
    for number, tls in ((port, None), (tls_port, certificates["ca_cert"])):
        del calls[:]
        with connected(number, data, tls=tls) as sock:
            time.sleep(0.5)
            assert len(calls) < 50
            assert sock.recv(4096).startswith(b"HTTP/1.1 ")
        assert_answers(number, use_ssl=bool(tls))


@pytest.fixture
def one_second(monkeypatch):
    """A server that gives one second to its clients, instead of ten."""
    monkeypatch.setattr(http_server.Server, "__init__",
                        functools.partialmethod(http_server.Server.__init__, timeout=1))


def test_client_that_sends_slowly_is_not_kept_for_ever(one_second, port):
    for data in (b"GET /ping" + HEAD + b"X-Header: ",
                 b"POST /put_conf" + HEAD + b"Content-Length: 1000000\r\n\r\n"):
        with connected(port, data) as sock, pytest.raises(OSError):
            for _ in range(40):
                sock.sendall(b"A")
                time.sleep(0.1)


def test_burst_of_connections(port):
    """The kernel drops those that find no room in the queue: they wait a second, or more."""
    with contextlib.ExitStack() as clients:
        start = time.monotonic()
        for _ in range(60):
            clients.enter_context(connected(port))
        assert time.monotonic() - start < 0.9


def test_many_silent_clients(port, monkeypatch):
    """Each one takes a file descriptor: the oldest ones leave their place."""
    monkeypatch.setattr(http_server, "MAX_WAITING_CONNECTIONS", 20)
    with contextlib.ExitStack() as clients:
        silent = [clients.enter_context(connected(port)) for _ in range(50)]
        assert_answers(port)
        for sock in silent[:25]:
            assert sock.recv(1) == b""
        silent[-1].sendall(b"GET /ping" + HEAD + b"\r\n")
        assert b'"pong"' in read_all(silent[-1])


# ------------------------------------------------- what our clients can still do

def test_only_our_clients_keep_their_connection(port):
    request = b"GET /ping" + HEAD
    with connected(port) as sock:
        for _ in range(3):
            sock.sendall(request + TRUSTED + b"\r\n")
            answer = b""
            while not answer.endswith(b'"pong"'):
                answer += sock.recv(65536)
            assert b"connection: close" not in answer.lower()
    with connected(port, request + b"\r\n") as sock:
        answer = read_all(sock)
        assert b'"pong"' in answer and b"connection: close" in answer.lower()


@pytest.mark.parametrize("silent_clients", [0, 30])
def test_connections_of_the_daemons_are_kept(port, silent_clients, monkeypatch):
    monkeypatch.setattr(http_server, "MAX_WAITING_CONNECTIONS", 20)
    client = HTTPClient("127.0.0.1", port)
    with contextlib.ExitStack() as clients:
        for _ in range(silent_clients):
            clients.enter_context(connected(port))
        ports = set()
        for _ in range(5):
            assert client.get("ping") == "pong"
            assert client.get("get_running_id") == "42"
            ports.add(client.get_con.getinfo(client.get_con.LOCAL_PORT))
    assert len(ports) == 1


def test_many_connections_of_the_daemons(port, monkeypatch):
    """More than the strangers can have. Each one is the oldest in its turn."""
    monkeypatch.setattr(http_server, "MAX_WAITING_CONNECTIONS", 5)
    clients = [HTTPClient("127.0.0.1", port) for _ in range(20)]
    ports = [set() for _ in clients]
    for _ in range(3):
        for client, seen in zip(clients, ports):
            assert client.get("ping") == "pong"
            seen.add(client.get_con.getinfo(client.get_con.LOCAL_PORT))
    assert [len(seen) for seen in ports] == [1] * len(clients)


def test_request_that_comes_when_its_connection_is_closed(port, api, monkeypatch):
    """The answer would be lost, and most of them are given only once."""
    monkeypatch.setattr(http_server, "MAX_WAITING_CONNECTIONS", 1)
    make_room = http_server.Server.make_room
    with connected(port) as ours:
        def make_room_too_late(server):
            ours.sendall(b"GET /get_running_id" + HEAD + TRUSTED + b"\r\n")
            time.sleep(0.1)
            make_room(server)

        time.sleep(0.1)
        monkeypatch.setattr(http_server.Server, "make_room", make_room_too_late)
        with connected(port):
            assert read_all(ours) == b""
            time.sleep(0.1)
            assert api.nb_calls == 0


def test_head_in_several_parts(port, tls_port, certificates):
    for number, tls in ((port, None), (tls_port, certificates["ca_cert"])):
        with connected(number, tls=tls) as sock:
            for part in (b"GET /pi", b"ng HTTP/1.1\r", b"\nHost: x\r\nConnection: close\r\n",
                         b"\r", b"\n"):
                sock.sendall(part)
                time.sleep(0.2)
            assert b'"pong"' in read_all(sock)


def test_two_requests_at_once(port):
    request = b"GET /ping" + HEAD + TRUSTED
    with connected(port, request + b"\r\n" + request + b"Connection: close\r\n\r\n") as sock:
        assert read_all(sock).count(b'"pong"') == 2


def test_slow_answers_and_slow_reader(one_second, port):
    """The time given to the strangers does not count for our exchanges."""
    client = HTTPClient("127.0.0.1", port)
    assert len(client.get("get_broks", {"seconds": 2.5}, wait="long")) == 3000000
    request = b"GET /get_broks" + HEAD + TRUSTED + b"Connection: close\r\n\r\n"
    with connected(port, request) as sock:
        size = 0
        while chunk := sock.recv(300000):
            size += len(chunk)
            time.sleep(0.2)
    assert size > 3000000


def test_answer_to_a_large_refused_request(port, tls_port, certificates):
    """The client gets the answer, not a network error."""
    body = os.urandom(20 * 1024 * 1024)
    for number, options in ((port, {}), (tls_port, {"use_ssl": True})):
        with pytest.raises(HTTPException, match="401"):
            HTTPClient("127.0.0.1", number, shared_secret="wrong",
                       **options).post("put_conf", {"conf": body})
    # This one sends everything before it reads
    context = ssl.create_default_context(cafile=certificates["ca_cert"])
    for connection in (http.client.HTTPConnection("127.0.0.1", port, timeout=10),
                       http.client.HTTPSConnection("127.0.0.1", tls_port, timeout=10,
                                                   context=context)):
        with contextlib.closing(connection):
            connection.request("POST", "/put_conf", body)
            assert connection.getresponse().status == 401


def test_malformed_requests_get_an_answer_at_once(port):
    start = time.monotonic()
    for data in (b"GET /ping HTTP/1.1\nHost: x\n\n", b"GET /ping HTTP/1.1\nHost: x\r\n\r\n",
                 b"\r\n\r\n", b"\n\r\n", b"nonsense\r\n\r\n",
                 b"GET /ping" + HEAD + b"Content-Length: ten\r\n\r\n"):
        with connected(port, data) as sock:
            assert read_all(sock).startswith(b"HTTP/1.1 400"), data
    assert time.monotonic() - start < 5


# -------------------------------------------------------------------------- TLS

def test_lost_connection_does_not_break_the_others(tls_port, certificates):
    """OpenSSL keeps an error in the thread, which the next connection took for its own."""
    tls = certificates["ca_cert"]
    for data in (b"", b"GET /pi"):
        for _ in range(10):
            with connected(tls_port, data, tls=tls) as sock:
                time.sleep(0.02)
                for _ in range(4):
                    with connected(tls_port, b"GET /ping" + HEAD + TRUSTED + b"\r\n", tls=tls):
                        pass  # Leaves without reading the answer
                    time.sleep(0.01)
                for part in (b"GET /pi"[len(data):], b"ng", HEAD, b"\r\n"):
                    sock.sendall(part)
                    time.sleep(0.01)
                assert b'"pong"' in read_all(sock)


def client_hello():
    """The first message of a TLS client."""
    message = ssl.MemoryBIO()
    client = ssl.create_default_context().wrap_bio(ssl.MemoryBIO(), message,
                                                   server_hostname="daemon")
    with contextlib.suppress(ssl.SSLWantReadError):
        client.do_handshake()
    return message.read()


def test_refused_tls_connection_is_logged_once(tls_port, caplog):
    for _ in range(5):
        with connected(tls_port, b"GET /ping" + HEAD + b"\r\n") as sock:
            read_all(sock)
    # A TCP probe says nothing: this is not an error
    with connected(tls_port):
        pass
    # Nor is a client that leaves in the middle of the handshake, even if it says goodbye
    with connected(tls_port, client_hello()) as sock:
        assert sock.recv(65536)
        sock.sendall(b"\x15\x03\x03\x00\x02\x01\x00")
        read_all(sock)
    time.sleep(0.2)
    assert [m for m in caplog.messages if "TLS" in m] == [
        "TLS connection from 127.0.0.1 refused: HTTP_REQUEST"]


@pytest.mark.parametrize("level, lines", [("INFO", 0), ("DEBUG", 3)])
def test_client_that_left_before_the_handshake(tls_port, monkeypatch, capfd, caplog, level, lines):
    """Cheroot writes it on stderr: not in JSON, and one line for each TCP probe."""
    def wrap(adapter, sock):
        sock.close()
        raise FatalSSLAlert(104, "Connection reset by peer")

    caplog.set_level(level, "Shinken")
    with monkeypatch.context() as patch:
        patch.setattr(http_server.LazySSLAdapter, "wrap", wrap)
        for _ in range(3):
            with connected(tls_port) as sock:
                read_all(sock)
        time.sleep(0.2)
    assert capfd.readouterr().err == ""
    assert len([m for m in caplog.messages if "Connection reset by peer" in m]) == lines
    assert_answers(tls_port, use_ssl=True)


# -------------------------------------------------------------------------- log

def test_errors_of_cheroot_are_in_the_log(caplog, capfd):
    server = http_server.Server(("127.0.0.1", 0), None)
    for _ in range(3):
        try:
            raise OSError("Too many open files")
        except OSError:
            server.error_log("Error in HTTPServer.serve", level=logging.ERROR, traceback=True)
    record, = caplog.records
    assert record.levelname == "ERROR"
    assert record.getMessage().startswith("HTTP server: Error in HTTPServer.serve\nTraceback")
    assert "Too many open files" in record.getMessage()
    server.error_log("SystemExit raised: shutting down")
    assert len(caplog.records) == 1
    assert capfd.readouterr().err == ""


def test_address_of_a_too_large_request_cannot_forge_a_line(port, caplog):
    for address in (b"/x%0A[1700000000]%20SERVICE%20ALERT:%20srv1%1B[2J", b"/x" * 10000):
        for _ in range(3):
            with connected(port, b"POST " + address + HEAD
                           + b"Content-Length: %d\r\n\r\n" % 1024 ** 4) as sock:
                assert read_all(sock).startswith(b"HTTP/1.1 413")
    message, = [m for m in caplog.messages if "refused" in m]
    assert message.startswith("HTTP request /x\\n[1700000000] SERVICE ALERT: srv1\\x1b[2J from "
                              "127.0.0.1 refused: its body has 1099511627776 bytes")


def test_length_of_the_logged_address(port, caplog):
    with connected(port, b"POST " + b"/x" * 10000 + HEAD
                   + b"Content-Length: %d\r\n\r\n" % 1024 ** 4) as sock:
        read_all(sock)
    message, = [m for m in caplog.messages if "refused" in m]
    assert len(message) < 400


def test_malformed_address_does_not_write_a_traceback(port, capfd):
    with connected(port, b"GET http://[::1/ping" + HEAD + b"\r\n") as sock:
        assert read_all(sock).startswith(b"HTTP/1.1 400")
    assert "Traceback" not in capfd.readouterr().err


class HashedSubject(str):
    """Calls something each time a table looks for it, or stores it"""

    on_hash = staticmethod(lambda: None)

    def __hash__(self):
        self.on_hash()
        return super().__hash__()


def test_rate_limiter_with_several_threads(monkeypatch):
    """The threads of the server share it: one can add a subject at any time."""
    limiter = RateLimiter()
    others = iter(range(10 ** 6))
    monkeypatch.setattr(HashedSubject, "on_hash", staticmethod(
        lambda: limiter.last_times.update({next(others): time.monotonic()})))
    subjects = [HashedSubject(number) for number in range(1000)]
    assert all([limiter.allows(subject) for subject in subjects])
    assert not any([limiter.allows(subject) for subject in subjects])


def test_rate_limiter_with_many_subjects(monkeypatch):
    """A new subject has the same cost whatever the number of the others is."""
    hashes = []
    monkeypatch.setattr(HashedSubject, "on_hash", staticmethod(lambda: hashes.append(1)))
    limiter = RateLimiter()
    assert all([limiter.allows(HashedSubject(number)) for number in range(5000)])
    assert len(hashes) < 10 * 5000


def test_rate_limiter_forgets_the_old_subjects(monkeypatch):
    limiter = RateLimiter(period=60)
    now = [1000]
    monkeypatch.setattr("shinken.misc.common.time.monotonic", lambda: now[0])
    for _ in range(50):
        now[0] += 60
        assert all([limiter.allows((now[0], number)) for number in range(1000)])
        assert not limiter.allows((now[0], 0))
        assert len(limiter.last_times) <= 3000
        assert len(limiter.refusals) <= 3


def test_shutdown_does_not_wait_for_silent_clients(api):
    with contextlib.ExitStack() as clients:
        with http_daemon_serving(api) as port:
            for _ in range(8):
                clients.enter_context(connected(port, b"GET"))
            assert_answers(port)
            start = time.monotonic()
        assert time.monotonic() - start < 3
    assert not [t for t in threading.enumerate() if t.name.startswith("CP Server")]
