"""The client between daemons talks to the daemon, and only to it."""

import http.server
import threading

import pytest

from shinken import stats
from shinken.http_client import HTTPClient, HTTPException


@pytest.fixture
def web_server():
    """Factory of small HTTP servers that record the requests they get."""
    servers = []

    def start(status=200, headers=()):
        class Handler(http.server.BaseHTTPRequestHandler):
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
    assert daemon.requests == ["/ping?"]
    assert proxy.requests == []


def test_configured_proxy_is_used(web_server):
    daemon, proxy = web_server(), web_server()
    client = HTTPClient(uri=daemon.url, proxy=proxy.url)
    client.get("ping")
    client = HTTPClient(uri=daemon.url)
    client.set_proxy(proxy.url)
    client.get("ping")
    assert [url.rstrip("?") for url in proxy.requests] == [daemon.url + "ping"] * 2
    assert daemon.requests == []


def test_export_to_the_external_host_keeps_the_proxy_of_the_environment(web_server, monkeypatch):
    proxy = web_server()
    monkeypatch.setenv("http_proxy", proxy.url)
    stats.Stats().con.get("/ping")
    assert [url.rstrip("?") for url in proxy.requests] == ["http://kernel.shinken.io/ping"]
