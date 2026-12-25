"""The client between daemons talks to the daemon, and only to it."""

import http.server
import resource
import socket
import threading

import pycurl
import pytest

from shinken.http_client import HTTPClient, HTTPException, _share_local_port


@pytest.fixture
def web_server():
    """Factory of small HTTP servers that record the requests they get."""
    servers = []

    def start(status=200, headers=()):
        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def answer(self):
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                self.server.requests.append(self.path)
                self.send_response(status)
                for name, value in headers:
                    self.send_header(name, value)
                self.send_header("Content-Length", "6")
                self.end_headers()
                self.wfile.write(b'"pong"')

            do_GET = do_POST = do_PUT = answer

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.requests = []
        server.url = "http://127.0.0.1:%d/" % server.server_port
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture(autouse=True)
def no_proxy_exception(monkeypatch):
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("call", [
    lambda client: client.get("ping"),
    lambda client: client.post("push", {"value": 1}),
    lambda client: client.put("push", b"value"),
])
def test_redirect_is_an_error_and_is_not_followed(web_server, call):
    target = web_server()
    daemon = web_server(302, [("Location", target.url + "ping")])
    with pytest.raises(HTTPException, match="302"):
        call(HTTPClient(uri=daemon.url))
    assert len(daemon.requests) == 1
    assert target.requests == []


@pytest.mark.parametrize("variable", ["http_proxy", "all_proxy", "ALL_PROXY"])
def test_proxy_of_the_environment_is_ignored(web_server, monkeypatch, variable):
    daemon, proxy = web_server(), web_server()
    monkeypatch.setenv(variable, proxy.url)
    assert HTTPClient(uri=daemon.url).get("ping") == "pong"
    assert daemon.requests == ["/ping"]
    assert proxy.requests == []


def test_configured_proxy_is_used(web_server):
    daemon, proxy = web_server(), web_server()
    client = HTTPClient(uri=daemon.url, proxy=proxy.url)
    client.get("ping")
    assert proxy.requests == [daemon.url + "ping"]
    assert daemon.requests == []


def test_arguments_of_a_get(web_server):
    daemon = web_server()
    client = HTTPClient(uri=daemon.url)
    client.get("get_checks", {"do_checks": True, "poller_tags": ["None", "dmz"]})
    client.get("get_checks", {})
    assert daemon.requests == [
        "/get_checks?do_checks=True&poller_tags=%5B%27None%27%2C+%27dmz%27%5D", "/get_checks"]


def test_a_listener_can_have_the_port_of_a_connection(web_server):
    """Linux gave the port 50000 to a connection between two daemons: Livestatus was refused as
    long as this connection was there, so for days."""
    client = HTTPClient(uri=web_server().url)
    assert client.get("ping") == "pong"
    port = client.get_con.getinfo(pycurl.LOCAL_PORT)
    with socket.create_server(("127.0.0.1", port)) as listener:
        with socket.create_connection(listener.getsockname()), listener.accept()[0]:
            assert client.get("ping") == "pong"
    assert client.get_con.getinfo(pycurl.LOCAL_PORT) == port


def test_connection_without_a_descriptor_left():
    """It asked for one more: the daemon stopped, instead of trying again later."""
    limits = resource.getrlimit(resource.RLIMIT_NOFILE)
    with socket.socket() as sock:
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (3, limits[1]))
            assert _share_local_port(sock.fileno(), 0) == pycurl.SOCKOPT_OK
        finally:
            resource.setrlimit(resource.RLIMIT_NOFILE, limits)
        assert sock.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR)
