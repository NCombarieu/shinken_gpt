"""A daemon whose main loop is stuck still answers to /ping: what the health check sees."""

import os
import subprocess
import sys
import threading

import pytest
from http_test_server import http_daemon_serving

from shinken import daemon as daemon_module
from shinken.daemon import Interface
from shinken.daemons.arbiterdaemon import Arbiter
from shinken.daemons.brokerdaemon import Broker
from shinken.daemons.pollerdaemon import Poller
from shinken.daemons.reactionnerdaemon import Reactionner
from shinken.daemons.receiverdaemon import Receiver
from shinken.daemons.schedulerdaemon import Shinken
from shinken.http_client import HTTPClient
from shinken.log import logger
from shinken_test import time_hacker

HEALTHCHECK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "bin", "shinken-healthcheck")


@pytest.fixture(autouse=True)
def restored_process(monkeypatch):
    """The daemons change the umask, and take the log lines for themselves."""
    old_umask = os.umask(0o022)
    monkeypatch.setattr(logger, "handlers", list(logger.handlers))
    time_hacker.set_real_time()
    yield
    time_hacker.set_my_time()
    os.umask(old_umask)


@pytest.fixture
def poller():
    """A poller in its main loop."""
    poller = Poller(None, False, False, False, None, None)
    poller.handleRequests(0)
    return poller


def check(port, *options, **environment):
    process = subprocess.run(
        [sys.executable, HEALTHCHECK, "--daemon", "poller", "--daemon-host", "127.0.0.1",
         "--daemon-port", str(port), *options],
        capture_output=True, text=True, timeout=30, env={**os.environ, **environment})
    return process.returncode, process.stdout


@pytest.mark.parametrize("create", [
    lambda: Arbiter([""], False, False, False, None, None),
    lambda: Broker(None, False, False, False, None, None),
    lambda: Poller(None, False, False, False, None, None),
    lambda: Reactionner(None, False, False, False, None, None),
    lambda: Receiver(None, False, False, False, None),
    lambda: Shinken(None, False, False, False, None, None),
], ids=["arbiter", "broker", "poller", "reactionner", "receiver", "scheduler"])
def test_each_daemon_gives_the_age_without_secret(create):
    daemon = create()
    daemon.handleRequests(0)
    daemon.last_turn -= 42
    with http_daemon_serving(daemon.interface) as port:
        client = HTTPClient("127.0.0.1", port, shared_secret="")
        assert client.get("main_loop_age") in (42, 43)


def test_health_check(poller):
    with http_daemon_serving(poller.interface) as port:
        assert check(port) == (0, "OK - poller answers on port %d\n" % port)
        poller.last_turn -= 200
        code, output = check(port)
        assert code == 1
        assert output.startswith("CRITICAL - poller: main loop stuck for 20")
        assert check(port, "--max-loop-age", "300")[0] == 0
        assert check(port, "--max-loop-age", "0")[0] == 0
        assert check(port, SHINKEN_MAX_LOOP_AGE="300")[0] == 0
        assert check(port, SHINKEN_MAX_LOOP_AGE="soon")[0] == 2
        # Back to life
        poller.handleRequests(0)
        assert check(port)[0] == 0


def test_answer_while_the_lock_of_the_main_loop_is_taken(poller):
    """What happens when it is stuck in the middle of a turn."""
    taken, end = threading.Event(), threading.Event()

    class Api(Interface):
        def keep_the_lock(self):
            taken.set()
            return end.wait(20)

    with http_daemon_serving(Api(poller)) as port:
        thread = threading.Thread(
            target=lambda: HTTPClient("127.0.0.1", port).get("keep_the_lock"))
        thread.start()
        try:
            assert taken.wait(10)
            assert HTTPClient("127.0.0.1", port).get("main_loop_age") in (0, 1)
            assert not end.is_set()
        finally:
            end.set()
            thread.join(10)


def test_loading_of_a_configuration(poller, monkeypatch):
    """It can take minutes, the daemon must not be restarted in the meantime."""
    # The start, before the first turn
    starting = Poller(None, False, False, False, None, None)
    starting.last_turn -= 600
    assert starting.main_loop_age() == 0

    poller.last_turn -= 600
    assert poller.main_loop_age() >= 600

    # The arbiter gives a configuration while we are waiting
    monkeypatch.setattr(poller, "get_socks_activity",
                        lambda socks, timeout: setattr(poller, "new_conf", {"global": {}}) or [])
    poller.handleRequests(0)
    poller.last_turn -= 600
    assert poller.main_loop_age() == 0
    # Not for ever
    poller.last_turn -= daemon_module.LOADING_TIME
    assert poller.main_loop_age() >= 600

    # Loaded
    monkeypatch.undo()
    poller.new_conf = None
    poller.handleRequests(0)
    assert poller.main_loop_age() == 0
    poller.last_turn -= 600
    assert poller.main_loop_age() >= 600
