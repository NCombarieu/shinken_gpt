"""Errors of the HTTP server of the daemons: right status, logged, no leak."""

import base64
import os
import pickle
import urllib.error
import urllib.parse
import urllib.request
import zlib

import bottle
import pytest
from http_test_server import SECRET, http_daemon_serving

from shinken import http_daemon


class API:
    def __init__(self):
        self.received = []

    def ping(self):
        return "pong"

    def receive(self, value, other=None):
        self.received.append(value)
        return True

    receive.method = "post"

    def lookup(self, name):
        return name

    def fail(self):
        raise RuntimeError("secret detail in /path/to/file")

    def unserialisable(self):
        return object()

    def forbidden(self):
        raise bottle.HTTPError(403, "not this one")


@pytest.fixture
def api():
    return API()


@pytest.fixture
def request_status(api):
    with http_daemon_serving(api) as port:
        def request(path, fields=None):
            data = None if fields is None else urllib.parse.urlencode(fields).encode()
            request = urllib.request.Request("http://127.0.0.1:%d/%s" % (port, path), data,
                                             {"X-Shinken-Token": SECRET})
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                with opener.open(request, timeout=10) as answer:
                    return answer.status, answer.read().decode()
            except urllib.error.HTTPError as exp:
                return exp.code, exp.read().decode()
        yield request


def encode(value):
    return base64.b64encode(zlib.compress(pickle.dumps(value)))


def test_exception_of_an_endpoint_is_logged_but_not_sent(request_status, caplog):
    status, body = request_status("fail")
    assert status == 500
    assert "secret detail" not in body and "/path/to/file" not in body
    errors = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
    assert len(errors) == 1
    assert "HTTP request fail from 127.0.0.1 failed" in errors[0]
    assert "RuntimeError: secret detail in /path/to/file" in errors[0]


def test_unserialisable_result_is_logged(request_status, caplog):
    assert request_status("unserialisable")[0] == 500
    assert "HTTP request unserialisable from 127.0.0.1 failed" in caplog.text


def test_status_chosen_by_an_endpoint_is_kept(request_status, caplog):
    status, body = request_status("forbidden")
    assert (status, "not this one" in body) == (403, True)
    assert "failed" not in caplog.text


@pytest.mark.parametrize("path, fields", [("lookup", None), ("receive", {"other": encode(1)})])
def test_missing_argument_is_a_bad_request(request_status, caplog, path, fields):
    status, body = request_status(path, fields)
    assert status == 400
    assert "Missing argument" in body
    assert "HTTP request %s from 127.0.0.1 refused: Missing argument" % path in caplog.text


@pytest.mark.parametrize("value, reason", [
    (b"@@@", "ValueError"),
    (base64.b64encode(b"not zlib"), "ValueError"),
    (base64.b64encode(zlib.compress(os.urandom(100))[:-20]), "truncated zlib data"),
    (base64.b64encode(zlib.compress(b"not a pickle")), "refused"),
    (encode(os.system), "Attempting to unpickle unsafe module posix"),
])
def test_undecodable_argument_is_a_bad_request(api, request_status, caplog, value, reason):
    status, body = request_status("receive", {"value": value})
    assert status == 400
    assert "Invalid argument value" in body
    assert reason in caplog.text
    assert "posix" not in body
    assert api.received == []


def test_decompression_is_bounded(api, request_status, caplog, monkeypatch):
    monkeypatch.setattr(http_daemon, "MAX_ARGUMENT_SIZE", 1000000)
    assert request_status("receive", {"value": encode(b"x" * 999000)})[0] == 200
    assert request_status("receive", {"value": encode(b"x" * 100000000)})[0] == 400
    assert len(api.received) == 1
    assert "more than 1000000 bytes once decompressed" in caplog.text
