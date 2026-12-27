"""TLS between daemons, with a private certificate authority."""

import logging
import os
import socket
import ssl
import threading

import bottle
import pytest
from http_test_server import http_daemon_serving

from shinken import http_client
from shinken.daemon import Interface
from shinken.daemons.pollerdaemon import Poller
from shinken.http_client import HTTPClient, HTTPException
from shinken.http_daemon import HTTPDaemon, InvalidWorkDir

trustme = pytest.importorskip("trustme")


class App:
    new_conf = None
    cur_conf = object()


@pytest.fixture(scope="module")
def certificates(tmp_path_factory):
    """Files of two authorities; the first one signed two servers."""
    directory = tmp_path_factory.mktemp("certificates")
    ours, other = trustme.CA(), trustme.CA()
    paths = {name: str(directory / name) for name in ("ours", "other", "good", "wrong_name")}
    ours.cert_pem.write_to_path(paths["ours"])
    other.cert_pem.write_to_path(paths["other"])
    for name, identity in (("good", "127.0.0.1"), ("wrong_name", "scheduler.example.com")):
        certificate = ours.issue_cert(identity)
        certificate.private_key_pem.write_to_path(paths[name] + ".key")
        certificate.cert_chain_pems[0].write_to_path(paths[name])
    return paths


@pytest.fixture(autouse=True)
def warnings_are_logged(monkeypatch):
    """The limiter lives as long as the process: forget the previous tests."""
    monkeypatch.setattr(http_client._unverified, "last_times", {})


def serving(certificates, name="good", ca_cert="ours"):
    return http_daemon_serving(Interface(App()), use_ssl=True, ssl_cert=certificates[name],
                               ssl_key=certificates[name] + ".key",
                               ca_cert=certificates.get(ca_cert, ""))


@pytest.mark.parametrize("strong_ssl", [False, True])
def test_private_authority_is_accepted(certificates, caplog, strong_ssl):
    with serving(certificates) as port:
        # The authority comes from the configuration of the daemon
        client = HTTPClient("127.0.0.1", port, use_ssl=True, strong_ssl=strong_ssl)
        assert client.get("ping") == "pong"
        assert client.post("put_conf", {"conf": {"a": "b"}}) == "null"
    assert "is not verified" not in caplog.text


@pytest.mark.parametrize("strong_ssl", [False, True])
def test_certificate_of_another_authority_is_refused(certificates, strong_ssl):
    with serving(certificates) as port:
        client = HTTPClient("127.0.0.1", port, use_ssl=True, strong_ssl=strong_ssl,
                            ca_cert=certificates["other"])
        for request in (lambda: client.get("ping"), lambda: client.post("put_conf", {"conf": 1})):
            with pytest.raises(HTTPException, match="certificate"):
                request()


def test_name_is_checked_only_on_demand(certificates):
    with serving(certificates, "wrong_name") as port:
        assert HTTPClient("127.0.0.1", port, use_ssl=True).get("ping") == "pong"
        with pytest.raises(HTTPException, match="127.0.0.1"):
            HTTPClient("127.0.0.1", port, use_ssl=True, strong_ssl=True).get("ping")


def test_without_authority_nothing_is_verified_and_it_is_said_once(certificates, caplog):
    with serving(certificates, "wrong_name", ca_cert=None) as port:
        for _ in range(3):
            assert HTTPClient("127.0.0.1", port, use_ssl=True).get("ping") == "pong"
        # The authorities of the system do not know this one
        with pytest.raises(HTTPException, match="certificate"):
            HTTPClient("127.0.0.1", port, use_ssl=True, strong_ssl=True).get("ping")
    assert len([m for m in caplog.messages if "is not verified" in m]) == 1


def old_tls_only(context):
    context.set_ciphers("ALL:@SECLEVEL=0")
    context.minimum_version = ssl.TLSVersion.TLSv1
    context.maximum_version = ssl.TLSVersion.TLSv1_1
    return context


@pytest.mark.filterwarnings("ignore:.*TLSv1.* is deprecated:DeprecationWarning")
def test_server_refuses_tls_1_1(certificates):
    with serving(certificates) as port:
        for old, accepted in ((False, True), (True, False)):
            context = ssl.create_default_context(cafile=certificates["ours"])
            if old:
                old_tls_only(context)
            with socket.create_connection(("127.0.0.1", port), timeout=10) as raw:
                if accepted:
                    with context.wrap_socket(raw, server_hostname="127.0.0.1") as sock:
                        assert sock.version() in ("TLSv1.2", "TLSv1.3")
                else:
                    with pytest.raises((ssl.SSLError, ConnectionError)):
                        context.wrap_socket(raw, server_hostname="127.0.0.1")


@pytest.mark.filterwarnings("ignore:.*TLSv1.* is deprecated:DeprecationWarning")
def test_client_refuses_tls_1_1(certificates):
    context = old_tls_only(ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER))
    context.load_cert_chain(certificates["good"], certificates["good"] + ".key")
    errors = []

    def serve(listener):
        raw, _ = listener.accept()
        with raw:
            try:
                context.wrap_socket(raw, server_side=True).close()
            except OSError as exp:
                errors.append(str(exp))

    with socket.create_server(("127.0.0.1", 0)) as listener:
        server = threading.Thread(target=serve, args=(listener,), daemon=True)
        server.start()
        client = HTTPClient("127.0.0.1", listener.getsockname()[1], use_ssl=True,
                            ca_cert=certificates["ours"])
        with pytest.raises(HTTPException):
            client.get("ping")
        server.join(10)
    assert "UNSUPPORTED_PROTOCOL" in errors[0] or "VERSION" in errors[0]


# --------------------------------------------------------------- configuration

@pytest.fixture
def poller(tmp_path, certificates):
    """Return a function that prepares the HTTP server of a poller."""
    old_umask = os.umask(0o022)
    defaults = dict(http_client._client_defaults)

    def setup(use_ssl, ca_cert, others="", port=0):
        config = tmp_path / "pollerd.ini"
        config.write_text("[daemon]\nport=%d\nuse_ssl=%d\nca_cert=%s\nserver_cert=%s\n"
                          "server_key=%s.key\n%s" % (port, use_ssl, ca_cert, certificates["good"],
                                                     certificates["good"], others))
        daemon = Poller(str(config), False, False, False, None, None)
        daemon.load_config_file()
        daemon.setup_pyro_daemon()

    yield setup
    http_client._client_defaults.update(defaults)
    os.umask(old_umask)


@pytest.mark.parametrize("use_ssl", [True, False])
def test_authority_of_the_configuration_reaches_the_clients(poller, certificates, use_ssl):
    poller(use_ssl, certificates["ours"])
    assert http_client._client_defaults["ca_cert"] == certificates["ours"]


def test_authority_is_optional(poller):
    poller(True, "")
    assert http_client._client_defaults["ca_cert"] == ""


def test_check_of_the_names_is_not_announced(poller, certificates, caplog):
    """This option of the .ini file has no effect, and another line of the log says it."""
    caplog.set_level("INFO", "Shinken")
    poller(True, certificates["ours"], "hard_ssl_name_check=1\n")
    assert "Using ssl server cert" in caplog.text
    assert "name verification" not in caplog.text


def test_missing_authority_stops_the_daemon_that_uses_ssl(poller, tmp_path, caplog):
    missing = str(tmp_path / "missing.pem")
    poller(False, missing)
    assert http_client._client_defaults["ca_cert"] == ""
    with pytest.raises(SystemExit) as error:
        poller(True, missing)
    assert error.value.code == 2
    assert missing in caplog.text and "(ca_cert)" in caplog.text


def test_invalid_certificate_is_not_reported_as_a_busy_port(certificates, tmp_path):
    invalid = tmp_path / "invalid.pem"
    invalid.write_text("not a certificate")
    with pytest.raises(InvalidWorkDir, match="ca_cert %s" % invalid) as error:
        HTTPDaemon("127.0.0.1", 1, "auto", True, str(invalid), certificates["good"] + ".key",
                   certificates["good"], False, 2)
    assert "not free" not in str(error.value)


def test_unusable_certificate_is_explained_in_one_line(poller, tmp_path, caplog):
    # Not by the message of a defect of the program and its three tracebacks
    invalid = tmp_path / "invalid.pem"
    invalid.write_text("not a certificate")
    bottle.app.push()  # as in http_test_server.py
    try:
        with pytest.raises(SystemExit) as error:
            poller(True, str(invalid), port=1)
    finally:
        bottle.app.pop()
    assert error.value.code == 2
    record, = [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert "cannot use server_cert" in record.getMessage()
    assert "ca_cert %s: " % invalid in record.getMessage()
    assert "\n" not in record.getMessage()
