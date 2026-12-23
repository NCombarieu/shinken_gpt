"""The lock that the main loop of a daemon and its HTTP requests share."""

import os
import threading
import time

import pytest
from http_test_server import http_daemon_serving

from shinken.daemon import Interface
from shinken.daemons.brokerdaemon import Broker
from shinken.http_client import HTTPClient
from shinken.http_daemon import HTTPDaemon
from shinken.log import logger
from shinken_test import time_hacker


@pytest.fixture
def broker(monkeypatch):
    # The daemons change the umask, and take the log lines for themselves
    old_umask = os.umask(0o022)
    monkeypatch.setattr(logger, "handlers", list(logger.handlers))
    time_hacker.set_real_time()
    yield Broker(None, False, False, False, None, None)
    time_hacker.set_my_time()
    os.umask(old_umask)


def test_request_during_a_turn(broker, monkeypatch):
    """A broker looks for requests between two turns, without waiting. The arbiter gave it a
    configuration in ten turns, silent for the spare arbiter in the meantime."""
    turn = 0
    arrivals, waits = [], []

    class Api(Interface):
        def needs_the_lock(self):
            waits.append(turn - arrivals[-1])

    authenticate = HTTPDaemon.authenticate

    def arrive(self, endpoint):
        authenticate(self, endpoint)
        arrivals.append(turn)

    def ask():
        client = HTTPClient("127.0.0.1", port, data_timeout=60)
        while len(waits) < 20:
            client.get("needs_the_lock", wait="long")

    monkeypatch.setattr(HTTPDaemon, "authenticate", arrive)
    with http_daemon_serving(Api(broker), owner=broker) as port:
        broker.http_daemon.lock.acquire()
        thread = threading.Thread(target=ask)
        thread.start()
        while thread.is_alive():
            turn += 1
            time.sleep(0.1)
            broker.watch_for_new_conf(0.0)
        broker.http_daemon.lock.release()
        thread.join()
    # The turn of the arrival ends. Some more if the thread of the request was slow
    assert max(waits) <= 3, waits
