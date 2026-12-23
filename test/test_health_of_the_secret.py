"""Daemons without the same shared secret do nothing together: the health check of the arbiter
says it, and the one of a daemon without any secret, or with an old one."""

import json
import os
import subprocess
import sys
import urllib.request
from types import SimpleNamespace

import pytest
from http_test_server import SECRET, http_daemon_serving

from shinken.daemons.arbiterdaemon import Arbiter
from shinken.daemons.brokerdaemon import Broker
from shinken.daemons.pollerdaemon import Poller
from shinken.daemons.reactionnerdaemon import Reactionner
from shinken.daemons.receiverdaemon import Receiver
from shinken.daemons.schedulerdaemon import Shinken
from shinken.http_client import HTTPClient, HTTPException
from shinken.log import logger
from shinken.misc import sharedsecret
from shinken.objects.pollerlink import PollerLink

HEALTHCHECK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "bin", "shinken-healthcheck")


@pytest.fixture(autouse=True)
def restored_process(monkeypatch):
    """The daemons change the umask, and take the log lines for themselves."""
    old_umask = os.umask(0o022)
    monkeypatch.setattr(logger, "handlers", list(logger.handlers))
    yield
    os.umask(old_umask)


@pytest.fixture
def secret_file(tmp_path, monkeypatch):
    """The file that a daemon reads at its start."""
    path = tmp_path / "shared_secret"
    monkeypatch.setattr(sharedsecret, "DEFAULT_FILES", (str(path),))
    monkeypatch.delenv(sharedsecret.ENV_VARIABLE, raising=False)
    return path


@pytest.fixture
def poller():
    return Poller(None, False, False, False, None, None)


def serving(daemon, **options):
    return http_daemon_serving(daemon.interface, owner=daemon, **options)


def problem_seen_by_a_stranger(port):
    with urllib.request.urlopen("http://127.0.0.1:%d/secret_problem" % port, timeout=10) as answer:
        return json.loads(answer.read())


def call(port, secret, page="have_conf"):
    try:
        return HTTPClient("127.0.0.1", port, shared_secret=secret).get(page)
    except HTTPException:
        return "refused"


def health(port, *options):
    done = subprocess.run([sys.executable, HEALTHCHECK, "--daemon", "poller", "--daemon-host",
                           "127.0.0.1", "--daemon-port", str(port), *options],
                          capture_output=True, text=True, timeout=30)
    return done.returncode, done.stdout


DAEMONS = pytest.mark.parametrize("create", [
    lambda: Arbiter([""], False, False, False, None, None),
    lambda: Broker(None, False, False, False, None, None),
    lambda: Poller(None, False, False, False, None, None),
    lambda: Reactionner(None, False, False, False, None, None),
    lambda: Receiver(None, False, False, False, None),
    lambda: Shinken(None, False, False, False, None, None),
], ids=["arbiter", "broker", "poller", "reactionner", "receiver", "scheduler"])


@DAEMONS
def test_daemon_without_secret(create, secret_file):
    daemon = create()
    with serving(daemon, shared_secret="") as port:
        assert problem_seen_by_a_stranger(port).startswith("it has no shared secret and refuses")
        # The operator creates it, but does not restart the daemon
        secret_file.write_text(SECRET)
        assert problem_seen_by_a_stranger(port).endswith("then restart this daemon")
    with serving(daemon) as port:
        assert problem_seen_by_a_stranger(port) == ""


def test_health_check(poller, secret_file):
    secret_file.write_text(SECRET)
    with serving(poller) as port:
        assert health(port) == (0, "OK - poller answers on port %d\n" % port)
        secret_file.write_text("another")
        for options in ((), ("--max-loop-age", "0")):
            assert health(port, *options) == (
                1, "CRITICAL - poller: the file of its shared secret has changed since it "
                   "started: restart it\n")


def test_health_check_of_an_older_daemon():
    class Older:
        def ping(self):
            return "pong"

        def main_loop_age(self):
            return 0

    with http_daemon_serving(Older()) as port:
        assert health(port)[0] == 0


def test_file_chosen_by_the_option(tmp_path, monkeypatch):
    path = tmp_path / "chosen"
    path.write_text(SECRET)
    config = tmp_path / "pollerd.ini"
    config.write_text("[daemon]\nport=0\nshared_secret_file=%s\n" % path)
    daemon = Poller(str(config), False, False, False, None, None)
    daemon.load_config_file()
    monkeypatch.setattr("shinken.daemon.set_client_defaults", lambda **options: None)
    daemon.setup_pyro_daemon()
    assert daemon.secret_problem() == ""
    path.write_text("another")
    assert "has changed since it started" in daemon.secret_problem()


def test_file_that_this_daemon_can_no_longer_read(poller, secret_file):
    """It works until its next start."""
    with serving(poller) as port:
        assert problem_seen_by_a_stranger(port) == ""
        secret_file.write_text("")
        assert problem_seen_by_a_stranger(port) == ""


def test_migration_is_not_a_problem(poller, secret_file):
    secret_file.write_text("another")
    for secret in ("", SECRET):
        with serving(poller, shared_secret=secret,
                                 allow_unauthenticated=True) as port:
            assert call(port, "a third one") is False
            assert problem_seen_by_a_stranger(port) == ""


@DAEMONS
def test_wrong_secrets_received_change_nothing(create, secret_file):
    """They come from a stranger, or from a machine that was removed and has the old secret.

    Compose and the quadlets wait for healthy daemons to start the arbiter, and nobody calls the
    arbiter with the right secret.
    """
    secret_file.write_text(SECRET)
    with serving(create()) as port:
        for page in ("have_conf", "ping", "secret_problem"):
            assert call(port, "old secret", page) == ("refused" if page == "have_conf" else
                                                      "pong" if page == "ping" else "")
        assert problem_seen_by_a_stranger(port) == ""
        assert health(port)[0] == 0


def test_arbiter_tells_that_a_daemon_has_another_secret(poller, secret_file, monkeypatch):
    """Two machines where each one created its own secret."""
    link = PollerLink({"poller_name": "poller-1", "address": "127.0.0.1", "check_interval": "0"})
    link.fill_default()
    link.con = None
    arbiter = Arbiter([""], False, False, False, None, None)
    arbiter.dispatcher = SimpleNamespace(elements=[link], arbiters=[])
    monkeypatch.setattr(Arbiter, "MAX_TIME_REFUSED", 0)
    with serving(poller, shared_secret="secret of the other machine") as port:
        link.set_arbiter_satellitemap({"port": port})
        link.update_infos()
        assert health(port)[0] == 0
    with serving(arbiter) as port:
        assert health(port) == (
            1, "CRITICAL - poller: 1 daemon(s) refuse its shared secret, its log names them: copy "
               "the same file to every machine, then restart the daemons\n")
        with serving(poller) as poller_port:
            link.set_arbiter_satellitemap({"port": poller_port})
            link.update_infos()
        assert health(port)[0] == 0


def test_client_without_any_secret_changes_nothing(poller, secret_file):
    """A port scanner, or a health check."""
    with serving(poller) as port:
        assert call(port, "") == "refused"
        assert health(port)[0] == 0
