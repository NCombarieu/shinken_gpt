"""A poller stops soon, even if a scheduler does not answer, and gives its last results."""

import queue
import signal
import socket
import threading
import time
from unittest import mock

import pytest

from http_test_server import http_daemon_serving
from shinken import http_client
from shinken.check import Check
from shinken.daemon import Daemon, Interface
from shinken.daemons.brokerdaemon import Broker
from shinken.daemons.pollerdaemon import Poller
from shinken.daemons.reactionnerdaemon import Reactionner
from shinken.daemons.receiverdaemon import Receiver
from shinken.daemons.schedulerdaemon import Shinken
from shinken.http_client import abandon_requests_if
from shinken.satellite import Satellite


class FakeScheduler(Interface):
    """Keep the ids of its results."""

    def __init__(self, frozen=False):
        super().__init__(None)
        self.results = []
        self.asked = 0
        self.batches = 0
        # Set when a frozen one can answer again
        self.answer = threading.Event()
        if not frozen:
            self.answer.set()

    def ping(self):
        return "pong"
    ping.need_lock = False

    def get_running_id(self):
        return 1
    get_running_id.need_lock = False

    def get_checks(self, do_checks=False, do_actions=False, poller_tags=None,
                   reactionner_tags=None, worker_name="", module_types=None, max_actions=None):
        self.asked += 1
        self.answer.wait(30)
        return []
    get_checks.need_lock = False

    def put_results(self, results):
        self.batches += 1
        self.results += [result.id for result in results]
        return True
    put_results.method = "post"
    put_results.need_lock = False


@pytest.fixture
def poller(monkeypatch):
    monkeypatch.setattr("shinken.daemon.REQUEST_GRACE", 0.5)
    poller = Poller(None, False, False, False, None, None)
    poller.cur_conf = {}
    poller.passive = poller.graceful_enabled = False
    poller.min_workers = poller.max_workers = 1
    poller.polling_interval = 1
    poller.poller_tags = poller.reactionner_tags = ["None"]
    poller.max_q_size = poller.q_factor = 0
    poller.timeout = poller.results_batch = 0
    poller.returns_queue = queue.Queue()
    poller.modules_manager = mock.Mock(instances=[], **{
        "get_external_from_queues.return_value": []})
    poller.unlink = mock.Mock()
    previous = signal.signal(signal.SIGALRM,
                             lambda *args: poller.manage_signal(signal.SIGTERM, None))
    abandon_requests_if(poller.must_abandon_requests)
    yield poller
    abandon_requests_if(None)
    signal.setitimer(signal.ITIMER_REAL, 0)
    signal.signal(signal.SIGALRM, previous)


def add_scheduler(poller, port, *ids):
    """A scheduler, and the checks already done for it."""
    results = []
    for id in ids:
        check = Check("done", "x", None, 0)
        check.id = id
        results.append(check)
    sched_id = len(poller.schedulers)
    poller.schedulers[sched_id] = {
        "name": "scheduler-%d" % sched_id, "uri": "http://127.0.0.1:%d/" % port, "active": True,
        "timeout": 1, "data_timeout": 20, "hard_ssl_name_check": False, "running_id": 1,
        "con": None, "actions": {}, "wait_homerun": results}
    poller.pynag_con_init(sched_id)


def stop(poller):
    """Work until a signal which comes soon, and give the duration of the stop."""
    start = time.monotonic()
    signal.setitimer(signal.ITIMER_REAL, 0.3)
    with pytest.raises(SystemExit):
        poller.do_mainloop()
    return time.monotonic() - start


def test_scheduler_that_does_not_give_its_checks(poller):
    frozen, other = FakeScheduler(frozen=True), FakeScheduler()
    with http_daemon_serving(frozen) as frozen_port, http_daemon_serving(other) as other_port:
        add_scheduler(poller, frozen_port, 1, 2)
        add_scheduler(poller, other_port, 3, 4)
        assert stop(poller) < 6
        frozen.answer.set()
    assert frozen.asked == 1
    # Nobody would do its checks
    assert other.asked == 0
    assert (frozen.results, other.results) == ([1, 2], [3, 4])


def test_scheduler_that_does_not_answer_at_all(poller, caplog):
    other = FakeScheduler()
    with socket.create_server(("127.0.0.1", 0)) as frozen, http_daemon_serving(other) as port:
        add_scheduler(poller, port, 1, 2)
        add_scheduler(poller, frozen.getsockname()[1], 3, 4, 5)
        assert stop(poller) < 10
    assert other.results == [1, 2]
    assert "3 results are lost" in caplog.text


@pytest.mark.parametrize("others", [0, 1])
def test_last_results_of_a_scheduler_that_was_removed(poller, others):
    removed, other = FakeScheduler(), FakeScheduler()
    with http_daemon_serving(removed) as port, http_daemon_serving(other) as other_port:
        add_scheduler(poller, port, 1, 2)
        if others:
            add_scheduler(poller, other_port)
        poller.interface.remove_from_conf("0")
        poller.interrupted = True
        with pytest.raises(SystemExit):
            poller.request_stop()
    assert removed.results == [1, 2]


def test_last_results_are_bounded_whatever_the_number_of_schedulers(poller, monkeypatch):
    monkeypatch.setattr("shinken.satellite.LAST_RESULTS_TIME", 2)
    with socket.create_server(("127.0.0.1", 0)) as frozen:
        for id in range(8):
            add_scheduler(poller, 1, id)
            poller.schedulers[id]["uri"] = "http://127.0.0.1:%d/" % frozen.getsockname()[1]
        assert stop(poller) < 7


def test_all_the_batches_are_sent(poller):
    scheduler = FakeScheduler()
    poller.results_batch = 2
    with http_daemon_serving(scheduler) as port:
        add_scheduler(poller, port, *range(7))
        poller.interrupted = True
        with pytest.raises(SystemExit):
            poller.do_mainloop()
    assert scheduler.results == list(range(7))
    assert scheduler.batches == 4


def test_results_that_come_back_at_the_end(poller):
    scheduler = FakeScheduler()
    with http_daemon_serving(scheduler) as port:
        add_scheduler(poller, port)
        result = Check("done", "x", None, 0)
        result.id, result.sched_id, result.queued_at = 12, 0, 0
        poller.schedulers[0]["actions"][12] = result
        poller.returns_queue.put(result)
        poller.interrupted = True
        with pytest.raises(SystemExit):
            poller.do_mainloop()
    assert scheduler.results == [12]


def test_receiver_has_no_results():
    receiver = Receiver(None, False, False, False, None, None)
    receiver.schedulers[0] = {"active": True, "wait_homerun": {}, "con": None}
    receiver.unlink = mock.Mock()
    with pytest.raises(SystemExit):
        receiver.request_stop()


def test_time_left_to_a_request_in_progress():
    daemon = mock.Mock(spec=Daemon, interrupted=False, end_of_requests=0)
    assert not Daemon.must_abandon_requests(daemon)
    Daemon.manage_signal(daemon, signal.SIGTERM, None)
    assert daemon.interrupted and not Daemon.must_abandon_requests(daemon)
    now = time.monotonic()
    with mock.patch("time.monotonic", return_value=now + 5.1):
        # A second signal does not give more time
        Daemon.manage_signal(daemon, signal.SIGTERM, None)
        assert Daemon.must_abandon_requests(daemon)


@pytest.mark.parametrize("daemon_class", [Broker, Poller, Reactionner, Receiver, Shinken])
def test_daemons_that_stop_during_a_request(daemon_class):
    daemon = daemon_class(None, False, False, False, None, None)
    steps = dict.fromkeys(("load_config_file", "init_log_level", "look_for_early_exit",
                           "load_parent_config", "do_daemon_init_and_start",
                           "do_post_daemon_init"), mock.DEFAULT)
    if not issubclass(daemon_class, Satellite):
        del steps["do_post_daemon_init"]
    daemon.workdir, daemon.log_level = "", "WARNING"
    try:
        with mock.patch.multiple(daemon_class, **steps), \
                mock.patch.object(daemon_class, "load_modules_manager", side_effect=SystemExit), \
                pytest.raises(SystemExit):
            daemon.main()
        assert http_client._is_stopping == daemon.must_abandon_requests
    finally:
        abandon_requests_if(None)
