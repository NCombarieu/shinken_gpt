"""A daemon only obeys the requests that carry the shared secret."""

import http.client
import os

import pytest
from http_test_server import SECRET, http_daemon_serving

from shinken import http_client
from shinken.daemon import Interface
from shinken.daemons.arbiterdaemon import Arbiter
from shinken.daemons.pollerdaemon import Poller
from shinken.http_client import HTTPClient, HTTPException
from shinken.misc import sharedsecret
from shinken.objects.schedulerlink import SchedulerLink


class App:
    new_conf = None
    cur_conf = object()


@pytest.fixture
def app():
    return App()


@pytest.fixture(autouse=True)
def every_message_is_logged(monkeypatch):
    """The limiters live as long as the process: forget the previous tests."""
    monkeypatch.setattr(http_client._refusals, "last_times", {})


def status(port, path, headers=None, body=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request("POST" if body is not None else "GET", path, body, headers or {})
        return connection.getresponse().status
    finally:
        connection.close()


def test_right_secret_is_accepted(app):
    with http_daemon_serving(Interface(app)) as port:
        client = HTTPClient("127.0.0.1", port)
        assert client.get("have_conf") is True
        assert client.post("put_conf", {"conf": {"key": "value"}}) == "null"
    assert app.new_conf == {"key": "value"}


@pytest.mark.parametrize("sent", ["", "wrong", SECRET + "x", SECRET[:-1], SECRET.upper(),
                                  "h\xe9h\xe9"])
def test_other_requests_are_refused(app, caplog, sent):
    headers = {"X-Shinken-Token": sent} if sent else {}
    with http_daemon_serving(Interface(app)) as port:
        for path in ("/have_conf", "/have-conf", "/get_running_id", "/wait_new_conf",
                     "/api_full", "/put_conf"):
            body = b"x" * 300000 if path == "/put_conf" else None
            assert status(port, path, headers, body) == 401, path
        assert status(port, "/ping", headers) == 200
        assert status(port, "/", headers) == 200
    assert app.cur_conf is not None and app.new_conf is None
    messages = [r.getMessage() for r in caplog.records if "refused (401)" in r.getMessage()]
    assert messages == ["HTTP request have_conf from 127.0.0.1 refused (401): %s" % (
        "its shared secret is not ours" if sent else "it has no shared secret")]
    assert SECRET not in caplog.text


def test_arguments_are_not_read_before_the_check(app, monkeypatch):
    def loads(_):
        raise AssertionError("unpickled the argument of a stranger")

    monkeypatch.setattr("shinken.http_daemon.SafeUnpickler.loads", loads)
    with http_daemon_serving(Interface(app)) as port:
        with pytest.raises(HTTPException, match="401"):
            HTTPClient("127.0.0.1", port, shared_secret="wrong").post("put_conf", {"conf": 1})


def test_daemon_without_secret_only_answers_ping(app, caplog):
    with http_daemon_serving(Interface(app), shared_secret="") as port:
        assert HTTPClient("127.0.0.1", port).get("ping") == "pong"
        assert status(port, "/have_conf") == 401
        assert status(port, "/have_conf", {"X-Shinken-Token": ""}) == 401
        with pytest.raises(HTTPException):
            HTTPClient("127.0.0.1", port).get("have_conf")
    assert "this daemon has no shared secret" in caplog.text


@pytest.mark.parametrize("shared_secret", ["", SECRET])
def test_migration_accepts_everybody_with_a_warning(app, caplog, shared_secret):
    with http_daemon_serving(Interface(app), shared_secret=shared_secret,
                             allow_unauthenticated=True) as port:
        for _ in range(3):
            assert status(port, "/have_conf") == 200
        assert HTTPClient("127.0.0.1", port).get("have_conf") is True
    warnings = [m for m in caplog.messages if "http_allow_unauthenticated is set" in m]
    assert len(warnings) == 1


def test_client_explains_a_refusal_once(app, caplog):
    with http_daemon_serving(Interface(app), shared_secret="another") as port:
        link = SchedulerLink({"scheduler_name": "scheduler-1", "address": "127.0.0.1"})
        link.fill_default()
        link.con = None
        link.set_arbiter_satellitemap({"port": port})
        for _ in range(3):
            assert link.put_conf({}) is False
    errors = [m for m in caplog.messages if "refuses our shared secret (error 401)" in m]
    assert len(errors) == 1
    assert "Failed sending configuration for scheduler-1" in caplog.text
    assert SECRET not in caplog.text and "another" not in caplog.text


def test_daemon_that_refuses_us_is_not_alive(app):
    """It answers to /ping, like it does for anybody."""
    link = SchedulerLink({"scheduler_name": "scheduler-1", "address": "127.0.0.1",
                          "check_interval": "0"})
    link.fill_default()
    link.con = None
    with http_daemon_serving(Interface(app), shared_secret="another") as port:
        link.set_arbiter_satellitemap({"port": port})
        for _ in range(3):
            assert link.alive and not link.managed_confs
            link.update_infos()
        assert not link.alive and link.secret_refused_since is not None
    with http_daemon_serving(Interface(app)) as port:
        link.set_arbiter_satellitemap({"port": port})
        link.update_infos()
        assert link.alive and link.secret_refused_since is None


def test_external_host_never_receives_the_secret(app, caplog):
    with http_daemon_serving(Interface(app)) as port:
        client = HTTPClient("127.0.0.1", port, shared_secret="")
        with pytest.raises(HTTPException, match="401"):
            client.get("have_conf")
    assert "it has no shared secret" in caplog.text
    assert "refuses our shared secret" not in caplog.text


# --------------------------------------------------------------- configuration

@pytest.fixture
def poller(tmp_path, monkeypatch):
    """A poller about to open its HTTP server, and its shared secret file."""
    monkeypatch.setattr(sharedsecret, "DEFAULT_FILES", (str(tmp_path / "default"),))
    monkeypatch.delenv(sharedsecret.ENV_VARIABLE)
    old_umask = os.umask(0o022)
    config = tmp_path / "pollerd.ini"
    path = tmp_path / "shared_secret"
    config.write_text("[daemon]\nport=0\nshared_secret_file=%s\n" % path)
    daemon = Poller(str(config), False, False, False, None, None)
    daemon.load_config_file()
    defaults = dict(http_client._client_defaults)
    yield daemon, path
    http_client._client_defaults.update(defaults)
    os.umask(old_umask)


def test_daemon_gives_its_secret_to_the_server_and_to_the_clients(poller):
    daemon, path = poller
    path.write_text("from-the-file\n")
    daemon.setup_pyro_daemon()
    assert daemon.http_daemon.shared_secret == "from-the-file"
    assert daemon.http_daemon.allow_unauthenticated is False
    assert http_client._client_defaults["shared_secret"] == "from-the-file"


def test_daemon_does_not_start_when_its_file_is_missing(poller, tmp_path, caplog):
    daemon, path = poller
    (tmp_path / "default").write_text("must-not-be-used")
    with pytest.raises(SystemExit) as error:
        daemon.setup_pyro_daemon()
    assert error.value.code == 2
    assert "cannot read the shared secret file %s" % path in caplog.text


def test_daemon_without_any_secret_starts_closed_and_says_how_to_fix_it(poller, caplog):
    daemon, _ = poller
    daemon.shared_secret_file = ""
    daemon.setup_pyro_daemon()
    assert daemon.http_daemon.shared_secret == ""
    critical, = [r.getMessage() for r in caplog.records if r.levelname == "CRITICAL"]
    assert "/etc/shinken/shared_secret" in critical
    assert "shinken-secret create" in critical


def test_migration_option_reaches_the_server(poller, caplog):
    daemon, _ = poller
    daemon.shared_secret_file = ""
    daemon.http_allow_unauthenticated = True
    daemon.setup_pyro_daemon()
    assert daemon.http_daemon.allow_unauthenticated is True
    assert "http_allow_unauthenticated is set" in caplog.text


@pytest.mark.parametrize("secret_file, message", [
    (None, "no shared secret found"),
    ("missing", "cannot read the shared secret file"),
    ("present", None),
])
def test_configuration_check_warns_about_the_secret(tmp_path, monkeypatch, caplog, secret_file,
                                                    message):
    monkeypatch.setattr(sharedsecret, "DEFAULT_FILES", ())
    monkeypatch.delenv(sharedsecret.ENV_VARIABLE)
    (tmp_path / "modules").mkdir()
    (tmp_path / "present").write_text("secret")
    lines = ["modules_dir=%s" % (tmp_path / "modules"), "lock_file=%s" % (tmp_path / "pid")]
    if secret_file:
        lines.append("shared_secret_file=%s" % (tmp_path / secret_file))
    (tmp_path / "shinken.cfg").write_text("\n".join(lines) + "\n")
    arbiter = Arbiter([str(tmp_path / "shinken.cfg")], False, False, True, None, None)
    with pytest.raises(SystemExit) as result:
        arbiter.load_config_file()
    assert not result.value.code
    warnings = [r.getMessage() for r in caplog.records
                if r.levelname == "WARNING" and "shared secret" in r.getMessage()]
    assert len(warnings) == (1 if message else 0)
    assert not message or message in warnings[0]
