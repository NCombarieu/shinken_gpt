"""Someone changes the time of the system: NTP after the start of the machine, an operator.

The durations must not depend on it, or a loop waits for as long as the clock went back.
"""

import queue
import time
import types
from unittest import mock

import pytest

from livestatus_testlib import LiveStatusClientThread, sqlite_store

from livestatus.livestatus_counters import LiveStatusCounters
from shinken import daemon as daemon_module
from shinken.brok import Brok
from shinken.check import Check
from shinken.daemons.arbiterdaemon import Arbiter
from shinken.daemons.pollerdaemon import Poller
from shinken.http_client import HTTPException
from shinken.load import Load
from shinken.log import logger
from shinken.misc.regenerator import Regenerator
from shinken.modulesmanager import ModulesManager
from shinken.scheduler import Scheduler
from shinken.worker import Worker
from shinken_test import time_hacker
from test_broker_loop import make_broker, make_broks

HOUR = 3600

real_time, real_monotonic = time_hacker.original_time_time, time.monotonic


class Clock:
    """The two clocks of the system: only the time of the day can jump."""

    def __init__(self, monkeypatch):
        self.elapsed = self.offset = 0
        monkeypatch.setattr(time, "time", lambda: real_time() + self.elapsed + self.offset)
        monkeypatch.setattr(time, "monotonic", lambda: real_monotonic() + self.elapsed)
        monkeypatch.setattr(time, "sleep", self.wait)

    def jump(self, seconds):
        self.offset += seconds

    def wait(self, seconds):
        self.elapsed += seconds


@pytest.fixture
def clock(monkeypatch):
    # The daemons take the log lines for themselves
    monkeypatch.setattr(logger, "handlers", list(logger.handlers))
    return Clock(monkeypatch)


back_and_forth = pytest.mark.parametrize("jump", [-HOUR, -600, 600, HOUR, 50 * 365 * 24 * HOUR])


@pytest.fixture
def poller():
    poller = Poller(None, False, False, False, None, None)
    poller.cur_conf, poller.graceful_enabled = {}, False
    poller.polling_interval = 1
    return poller


@back_and_forth
def test_wait_of_a_satellite(clock, poller, jump):
    waits = []

    def wait(timeout):
        assert len(waits) < 20, "it does not go back to work"
        waits.append(timeout)
        clock.wait(timeout)
        clock.jump(jump)

    poller.watch_for_new_conf = wait
    poller.timeout = 2.5
    poller.interrupted = False
    # What comes after the wait
    poller.check_and_del_zombie_workers = mock.Mock(side_effect=InterruptedError)
    with pytest.raises(InterruptedError):
        poller.do_loop_turn()
    assert waits[:2] == [1, 1]
    assert 0.4 < sum(waits[2:]) <= 0.5


def test_satellite_stopped_during_its_wait(clock, poller):
    def signal(timeout):
        clock.wait(timeout)
        poller.interrupted = True

    poller.watch_for_new_conf = mock.Mock(side_effect=signal)
    poller.polling_interval = poller.timeout = 60
    poller.get_workers_results = poller.manage_returns = mock.Mock()
    poller.passive = False
    poller.do_loop_turn()
    poller.watch_for_new_conf.assert_called_once_with(1)


@back_and_forth
def test_time_spent_to_wait_for_the_requests(clock, poller, jump):
    def activity(socks, timeout):
        clock.wait(0.5)
        clock.jump(jump)
        return socks

    poller.get_socks_activity = activity
    poller.sleep_time = 1
    elapsed, _, difference = poller.handleRequests(1, [0])
    assert 0.5 <= elapsed < 0.6
    assert 1.5 <= poller.sleep_time < 1.6
    assert difference == (pytest.approx(jump, abs=0.1) if abs(jump) > 900 else 0)


def test_a_long_loading_is_not_a_change_of_the_clock(clock, poller):
    poller.compensate_system_time_change = mock.Mock()
    clock.wait(HOUR)
    assert poller.check_for_system_time_change() == 0
    poller.compensate_system_time_change.assert_not_called()
    clock.wait(HOUR)
    clock.jump(-2 * HOUR)
    assert poller.check_for_system_time_change() == pytest.approx(-2 * HOUR, abs=0.1)
    assert poller.check_for_system_time_change() == 0
    poller.compensate_system_time_change.assert_called_once()


@back_and_forth
def test_worker_with_a_running_check(clock, monkeypatch, jump):
    monkeypatch.setattr(time, "sleep", time_hacker.original_time_sleep)
    worker = Worker(1, None, queue.Queue(), 10, loaded_into="poller")
    check = Check("queue", "sleep 0.1; echo done", None, 0)
    worker.checks = [check]
    worker.launch_new_checks()
    clock.jump(jump)
    end = real_monotonic() + 10
    while worker.checks:
        assert real_monotonic() < end
        worker.manage_finished_checks()
    assert (check.exit_status, check.output) == (0, "done")
    assert check.execution_time < 5


@back_and_forth
def test_load(clock, jump):
    load = Load(initial_value=1)
    load.update_load(1)
    clock.jump(jump)
    for _ in range(5):
        clock.wait(60)
        before = load.get_load()
        load.update_load(3)
        assert before + 0.01 < load.get_load() < 3


def test_load_after_a_long_time(clock):
    """The exponential does not overflow, today nor for the next values"""
    load = Load(initial_value=1)
    load.update_load(1)
    clock.wait(1000 * HOUR)
    load.update_load(3)
    assert load.get_load() == 3


@back_and_forth
def test_restart_of_a_module(clock, jump):
    manager = ModulesManager("poller", "/nonexistent", [])
    module = mock.Mock(is_external=False, init_try=0)
    module.init.side_effect = OSError("not ready")
    assert not manager.try_instance_init(module)
    clock.jump(jump)
    # Not too often
    assert not manager.try_instance_init(module)
    assert module.init.call_count == 1
    clock.wait(6)
    module.init.side_effect = None
    assert manager.try_instance_init(module)


@back_and_forth
@pytest.mark.parametrize("daemon", ["broker", "scheduler"])
def test_connection_tried_again(clock, monkeypatch, daemon, jump):
    link = {"uri": "http://192.0.2.1:7771/", "hard_ssl_name_check": False, "name": "poller-1",
            "last_connection": 0, "running_id": 0, "passive": True, "con": None}
    client = mock.Mock(side_effect=HTTPException("no route"))
    if daemon == "broker":
        owner = make_broker()
        monkeypatch.setattr("shinken.daemons.brokerdaemon.HTTPClient", client)
    else:
        owner = Scheduler.__new__(Scheduler)
        monkeypatch.setattr("shinken.scheduler.HTTPClient", client)
    owner.pollers, owner.reactionners = {1: link}, {}
    owner.pynag_con_init(1, type="poller")
    assert client.call_count == 1
    clock.jump(jump)
    owner.pynag_con_init(1, type="poller")
    assert client.call_count == 1
    clock.wait(6)
    owner.pynag_con_init(1, type="poller")
    assert client.call_count == 2


def test_turn_of_a_broker_with_slow_modules(clock):
    broker = make_broker()

    def manage_brok(brok):
        clock.wait(0.4)
        clock.jump(-HOUR)

    broker.modules_manager.get_internal_instances.return_value = [
        types.SimpleNamespace(manage_brok=manage_brok)]
    broker.add_broks_to_queue(make_broks(0, 10))
    broker.do_loop_turn()
    # One second, then the other daemons
    assert len(broker.broks) == 7


@back_and_forth
def test_external_command_received_by_the_arbiter(clock, jump):
    """In the main loop: what comes next is done one second later, not one hour later."""
    arbiter = Arbiter([""], False, False, False, False, None)
    arbiter.conf = mock.Mock(arbiters=[], human_timestamp_log=False)
    arbiter.me, arbiter.must_run = mock.Mock(), True
    arbiter.get_initial_broks_from_satellitelinks = lambda: None
    timeouts = []

    def get_commands():
        clock.jump(jump)
        return ["command"]

    def handle_requests(timeout, socks):
        timeouts.append(timeout)
        clock.wait(min(timeout, 0.4))
        return min(timeout, 0.4), [0], 0

    arbiter.handleRequests = handle_requests
    # The periodic work
    arbiter.check_and_del_zombie_modules = mock.Mock(side_effect=InterruptedError)
    with mock.patch("shinken.daemons.arbiterdaemon.Dispatcher"), \
            mock.patch("shinken.daemons.arbiterdaemon.ExternalCommandManager") as manager:
        manager.return_value.get = get_commands
        with pytest.raises(InterruptedError):
            arbiter.run()
    assert len(timeouts) == 3
    assert max(timeouts) == 1


@back_and_forth
def test_wait_for_the_end_of_the_parent(clock, poller, jump, monkeypatch):
    """After a graceful reload."""
    tries = []

    class Socket:
        def __init__(self, *args):
            tries.append(self)

        def connect_ex(self, address):
            clock.jump(jump)
            return 0

        settimeout = close = lambda self, *args: None

    monkeypatch.setattr(daemon_module.socket, "socket", Socket)
    poller.host, poller.port, poller.graceful_timeout = "127.0.0.1", 7771, 3
    poller.wait_parent_exit()
    assert 6 <= len(tries) <= 8


@back_and_forth
def test_log_history_of_livestatus(clock, tmp_path, jump):
    store = sqlite_store(str(tmp_path))
    store.open()
    try:
        store.commit_and_rotate_log_db()
        with mock.patch.object(store, "commit") as commit, \
                mock.patch.object(store, "log_db_do_archive") as archive:
            store.commit_and_rotate_log_db()
            commit.assert_not_called()
            clock.jump(jump)
            clock.wait(1.5)
            store.commit_and_rotate_log_db()
            commit.assert_called_once()
            # The next day at 00:05: just after it, a clock that went back adds its hour
            clock.wait(25.1 * HOUR)
            store.commit_and_rotate_log_db()
            archive.assert_called()
    finally:
        store.close()


def test_archives_when_the_clock_was_in_the_future(clock, tmp_path):
    clock.jump(1000 * HOUR)
    store = sqlite_store(str(tmp_path))
    store.open()
    try:
        store.commit_and_rotate_log_db()
        clock.jump(-1000 * HOUR)
        with mock.patch.object(store, "log_db_do_archive") as archive:
            store.commit_and_rotate_log_db()
            store.commit_and_rotate_log_db()
            archive.assert_called_once()
            clock.wait(24.1 * HOUR)
            store.commit_and_rotate_log_db()
            assert archive.call_count == 2
    finally:
        store.close()


@back_and_forth
def test_rates_of_livestatus(clock, jump):
    counters = LiveStatusCounters()
    counters.calc_rate()
    for turn in range(5):
        counters.increment("connections")
        clock.jump(jump)
        clock.wait(11)
        counters.calc_rate()
        assert counters.last_counters["connections"] == turn + 1
    assert 0 < counters.rate["connections"] <= 0.1


@back_and_forth
def test_wait_of_a_livestatus_client(clock, jump):
    waits = []

    def fulfilled():
        waits.append(1)
        assert len(waits) < 10, "the client waits for ever"
        clock.jump(jump)
        return False

    thread = mock.Mock(stop_requested=False, max_wait_time=60)
    thread._has_client_left.return_value = False
    query = mock.Mock()
    query.process_query.return_value = "answer", False
    wait = mock.Mock(wait_start=time.monotonic(), wait_timeout=5, condition_fulfilled=fulfilled)
    assert LiveStatusClientThread.handle_wait_query(thread, wait, query) == "answer"
    assert len(waits) == 6


@back_and_forth
def test_data_asked_again_by_a_module_of_the_broker(clock, jump):
    regenerator = Regenerator()
    regenerator.from_q = queue.Queue()
    brok = Brok("update_program_status", {"instance_id": 1})
    brok.prepare()
    regenerator.manage_brok(brok)
    for asked in (1, 2):
        clock.jump(jump)
        regenerator.manage_brok(brok)
        assert regenerator.from_q.qsize() == asked
        clock.wait(61)
        regenerator.manage_brok(brok)
        assert regenerator.from_q.qsize() == asked + 1
