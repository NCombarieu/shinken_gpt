"""A poller stops soon, even if a scheduler does not answer, and gives its last results."""

import contextlib
import multiprocessing
import queue
import signal
import socket
import sys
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
from shinken.external_command import ExternalCommand
from shinken.http_client import HTTPException, HTTPNobodyThere, abandon_requests_if
from shinken.notification import Notification
from shinken.safepickle import SafeUnpickler
from shinken.satellite import Satellite
from shinken.worker import Worker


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


class LastMails:
    """A reactionner that sends one mail at a time, with a real worker."""

    def __init__(self, tmp_path, monkeypatch):
        monkeypatch.setattr("shinken.satellite.LAST_ACTIONS_TIME", 3)
        self.sent = tmp_path / "sent"
        self.scheduler = FakeScheduler()
        self.daemon = daemon = Reactionner(None, False, False, False, None, None)
        daemon.unlink = mock.Mock()
        daemon.passive = False
        daemon.results_batch = 0
        daemon.returns_queue = multiprocessing.Queue()
        daemon.modules_manager = mock.Mock(instances=[])
        self.worker = Worker(1, multiprocessing.Queue(), daemon.returns_queue, 1)
        self.worker.module_name = "fork"
        daemon.workers[self.worker.id] = self.worker
        self.queue = self.worker._process._args[1]
        daemon.q_by_mod["fork"] = {self.worker.id: self.queue}

    @contextlib.contextmanager
    def sending(self, commands):
        """The first mail is being sent."""
        self.worker.start()
        with http_daemon_serving(self.scheduler) as port:
            add_scheduler(self.daemon, port)
            mails = []
            for id, command in enumerate(commands, 1):
                command = "echo %d >> %s; %s" % (id, self.sent, command)
                mail = Notification("PROBLEM", "scheduled", command, None, None, None, 0)
                mail.id, mail.timeout = id, 30
                mails.append(mail)
            self.daemon.add_actions(mails, 0)
            while not self.sent.exists():
                time.sleep(0.05)
            yield

    def stop_while_it_sends(self, commands):
        """Stop it during the first mail, and give the duration of the stop."""
        with self.sending(commands):
            start = time.monotonic()
            with pytest.raises(SystemExit):
                self.daemon.request_stop()
            return time.monotonic() - start


def test_reactionner_finishes_its_mails(tmp_path, monkeypatch, caplog):
    """The scheduler sent them again 5 minutes later: twice, or late"""
    stopped = LastMails(tmp_path, monkeypatch)
    assert stopped.stop_while_it_sends(["sleep 0.5", "true"]) < 4
    assert stopped.sent.read_text() == "1\n2\n"
    assert stopped.scheduler.results == [1, 2]
    assert "without waiting" not in caplog.text


@pytest.mark.parametrize("is_scheduler_dead", [False, True])
def test_passive_reactionner_finishes_its_mails(tmp_path, monkeypatch, caplog, is_scheduler_dead):
    """The scheduler takes the results: it asks for them all the time"""
    stopped = LastMails(tmp_path, monkeypatch)
    stopped.daemon.passive = True
    taken = []

    def scheduler():
        while not stopped.daemon.unlink.called:
            time.sleep(0.05)
        for _ in range(20):
            taken.extend(mail.id for mail in stopped.daemon.get_return_for_passive(0))
            time.sleep(0.1)

    thread = threading.Thread(target=scheduler)
    if not is_scheduler_dead:
        thread.start()
    assert stopped.stop_while_it_sends(["sleep 0.5", "true"]) < 5
    if not is_scheduler_dead:
        thread.join()
    assert stopped.sent.read_text() == "1\n2\n"
    assert taken == ([] if is_scheduler_dead else [1, 2])
    assert ("without waiting" in caplog.text) == is_scheduler_dead


def test_reactionner_does_not_wait_for_a_frozen_mail(tmp_path, monkeypatch, caplog):
    stopped = LastMails(tmp_path, monkeypatch)
    assert stopped.stop_while_it_sends(["true", "sleep 6"]) < 6
    assert stopped.scheduler.results == [1]
    assert "without waiting" in caplog.text


def test_reactionner_does_not_wait_for_a_dead_worker(tmp_path, monkeypatch):
    """All the processes got the signal"""
    stopped = LastMails(tmp_path, monkeypatch)
    is_alive = stopped.worker.is_alive

    def killed():
        stopped.worker._process.kill()
        stopped.worker.join()
        return is_alive()

    stopped.worker.is_alive = killed
    assert stopped.stop_while_it_sends(["sleep 6"]) < 2
    assert stopped.scheduler.results == []


def test_reactionner_exits_if_its_http_server_fails(tmp_path, monkeypatch, caplog):
    """It went on without server: the main thread holds the lock, so its stop failed"""
    stopped = LastMails(tmp_path, monkeypatch)
    lock = threading.RLock()
    codes = []

    def http_thread():
        with pytest.raises(SystemExit) as stop:
            stopped.daemon.http_daemon_thread()
        codes.append(stop.value.code)

    with stopped.sending(["sleep 1"]):
        stopped.daemon.http_daemon = mock.Mock(lock=lock)
        stopped.daemon.http_daemon.run.side_effect = OSError("Too many open files")
        with monkeypatch.context() as patch, lock:
            patch.setattr("os._exit", sys.exit)
            thread = threading.Thread(target=http_thread)
            thread.start()
            thread.join(10)
        stopped.worker.terminate()
        stopped.worker.join()
    assert codes == [2]
    assert "The HTTP daemon failed with the error Too many open files" in caplog.text


def test_receiver_has_no_results():
    receiver = Receiver(None, False, False, False, None, None)
    receiver.schedulers[0] = {"active": True, "wait_homerun": {}, "con": None}
    receiver.unlink = mock.Mock()
    with pytest.raises(SystemExit):
        receiver.request_stop()


class LastCommands:
    """A receiver or a broker that stops while its module receives external commands."""

    def __init__(self, daemon_class, monkeypatch):
        monkeypatch.setattr("shinken.satellite.LAST_COMMANDS_TIME", 1)
        self.daemon = daemon_class(None, False, False, False, None, None)
        self.daemon.unlink = mock.Mock()
        self.daemon.direct_routing = False
        self.queue = queue.Queue()
        self.module = mock.Mock(is_external=True)
        # What the module does when it is asked to stop
        self.module.process.terminate = lambda: self.receive("[3] DISABLE_NOTIFICATIONS")
        self.module.process.is_alive.return_value = False
        self.daemon.modules_manager = mock.Mock(instances=[self.module], **{
            "get_external_from_queues.return_value": [self.queue]})

    def receive(self, *lines):
        for line in lines:
            self.queue.put(ExternalCommand(line))

    def stop(self):
        start = time.monotonic()
        with pytest.raises(SystemExit):
            self.daemon.request_stop()
        return time.monotonic() - start


@pytest.mark.parametrize("daemon_class", [Broker, Receiver])
def test_last_commands_are_for_the_arbiter(daemon_class, monkeypatch, caplog):
    """Its results were lost if they came during the last second."""
    stopped = LastCommands(daemon_class, monkeypatch)
    stopped.receive("[1] DISABLE_HOST_CHECK;srv-1", "[2] DISABLE_HOST_CHECK;srv-2")
    received = []

    def arbiter():
        # One turn of its loop. It takes nothing before the daemon stops
        while not stopped.daemon.interrupted:
            time.sleep(0.05)
        for _ in range(10):
            time.sleep(0.1)
            answer = SafeUnpickler.loads(stopped.daemon.interface.get_external_commands())
            received.extend(command.cmd_line for command in answer)

    thread = threading.Thread(target=arbiter)
    thread.start()
    duration = stopped.stop()
    thread.join()
    assert received == ["[1] DISABLE_HOST_CHECK;srv-1", "[2] DISABLE_HOST_CHECK;srv-2",
                        "[3] DISABLE_NOTIFICATIONS"]
    assert duration < 0.9
    assert "lost" not in caplog.text


@pytest.mark.parametrize("daemon_class", [Broker, Receiver])
def test_last_commands_without_any_arbiter(daemon_class, monkeypatch, caplog):
    stopped = LastCommands(daemon_class, monkeypatch)
    assert 0.9 < stopped.stop() < 3
    assert "1 external commands are lost: the arbiter did not take them" in caplog.text


def test_last_commands_with_direct_routing(monkeypatch, caplog):
    stopped = LastCommands(Receiver, monkeypatch)
    receiver = stopped.daemon
    receiver.direct_routing = True
    receiver.pynag_con_init = mock.Mock()
    schedulers = {name: mock.Mock() for name in ("good", "silent", "dead")}
    schedulers["silent"].post.side_effect = HTTPException("timeout")
    schedulers["dead"].post.side_effect = HTTPNobodyThere("refused")
    for sched_id, name in enumerate(schedulers):
        receiver.schedulers[sched_id] = {"name": name, "con": schedulers[name], "active": True,
                                         "external_commands": [], "push_flavor": 1,
                                         "commands_retry_at": time.monotonic() + 5}
        receiver.push_host_names(sched_id, [name])
        stopped.receive("[1] DISABLE_HOST_CHECK;" + name)
    assert stopped.stop() < 3
    (_, sent), _ = schedulers["good"].post.call_args
    assert sent["cmds"] == ["[1] DISABLE_HOST_CHECK;good"]
    # The arbiter has the others, even if the silent one may have run its command
    assert [command.cmd_line for command in receiver.external_commands] == [
        "[3] DISABLE_NOTIFICATIONS", "[1] DISABLE_HOST_CHECK;dead",
        "[1] DISABLE_HOST_CHECK;silent"]
    assert "3 external commands are lost: the arbiter did not take them" in caplog.text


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
