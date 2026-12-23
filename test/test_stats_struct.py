"""State of each daemon, read over HTTP with get_stats_struct and get_raw_stats."""

import json
import os
import queue
from unittest import mock

import pytest
import shinken_test  # noqa: F401 (fakes the time functions first)
from http_test_server import http_daemon_serving

from shinken.daemons.arbiterdaemon import Arbiter
from shinken.daemons.brokerdaemon import Broker
from shinken.daemons.pollerdaemon import Poller
from shinken.daemons.reactionnerdaemon import Reactionner
from shinken.daemons.receiverdaemon import Receiver
from shinken.daemons.schedulerdaemon import Shinken
from shinken.http_client import HTTPClient
from shinken.log import logger


@pytest.fixture(autouse=True)
def restored_process(monkeypatch):
    """The daemons change the umask, and take the log lines for themselves."""
    old_umask = os.umask(0o022)
    monkeypatch.setattr(logger, "handlers", list(logger.handlers))
    yield
    os.umask(old_umask)


def module(name, is_external):
    return mock.Mock(is_external=is_external, to_q=mock.Mock(qsize=lambda: 3),
                     get_name=lambda: name)


def with_modules(daemon):
    internal, external = module("inside", False), module("outside", True)
    daemon.modules_manager = mock.Mock(
        instances=[internal, external], to_restart=[external],
        get_internal_instances=lambda: [internal], get_external_instances=lambda: [external])
    return daemon


def loaded_test():
    legacy = shinken_test.ShinkenTest("setUp")
    legacy.setUp()
    legacy.scheduler_loop(2, [[legacy.sched.hosts.find_by_name("test_host_0"), 0, "OK"]])
    return legacy


def scheduler():
    return loaded_test().scheddaemon


def arbiter():
    legacy = loaded_test()
    daemon = Arbiter([""], False, False, False, None, None)
    daemon.conf = legacy.conf
    daemon.me = mock.Mock(get_name=lambda: "daemon-1")
    return daemon


def worker_satellite(cls):
    daemon = cls(None, False, False, False, None, None)
    daemon.returns_queue = queue.Queue()
    worker_queue = queue.Queue()
    worker_queue.put("an action")
    daemon.q_by_mod = {"fork": {0: worker_queue}}
    daemon.schedulers = {7: {"name": "scheduler-1"}}
    daemon.passive = True
    return daemon


DAEMONS = {
    "arbiter": arbiter,
    "scheduler": scheduler,
    "poller": lambda: worker_satellite(Poller),
    "reactionner": lambda: worker_satellite(Reactionner),
    "broker": lambda: Broker(None, False, False, False, None, None),
    "receiver": lambda: Receiver(None, False, False, False, None),
}


@pytest.mark.parametrize("kind", sorted(DAEMONS))
def test_stats_struct_of_each_daemon(kind):
    daemon = with_modules(DAEMONS[kind]())
    with http_daemon_serving(daemon.interface) as port:
        stats = HTTPClient("127.0.0.1", port).get("get_stats_struct")
    assert stats["type"] == kind
    assert stats["modules"] == {
        "internal": {"inside": {"name": "inside", "state": "ok"}},
        "external": {"outside": {"name": "outside", "state": "stopped"}}}
    metrics = {name: value for (name, value, _date, _type) in stats["metrics"]}
    assert metrics["core.%s.mem" % kind] > 0
    assert {_type for (_name, _value, _date, _type) in stats["metrics"]} <= {
        "system", "queue", "object"}
    if kind in ("poller", "reactionner"):
        assert metrics["core.%s.actions.queue" % kind] == 1
        assert stats["passive"] is True
    if kind in ("arbiter", "scheduler"):
        assert stats["objects"]["hosts"] == metrics["core.%s.hosts" % kind] > 0


def test_commands_of_the_scheduler_that_take_the_most_time():
    daemon = with_modules(scheduler())
    items = list(daemon.sched.iter_hosts_and_services())
    assert len(items) > 1
    items[0].last_check_command, items[0].u_time = "/opt/check_small -H 192.0.2.1", 1
    items[1].last_check_command, items[1].u_time = "/opt/check_big --password abc", 500
    commands = daemon.interface.get_stats_struct()["commands"]
    assert [command["cmd"] for command in commands[:2]] == ["check_big", "check_small"]
    assert "abc" not in json.dumps(commands)


def test_scheduler_without_configuration():
    daemon = with_modules(Shinken(None, False, False, False, None, None))
    assert daemon.interface.get_stats_struct()["type"] == "scheduler"
    assert daemon.istats.get_raw_stats()["nb_scheduled"] == 0


@pytest.mark.parametrize("kind, expected", [
    ("scheduler", {"nb_inpoller": 0, "nb_zombies": 0}),
    ("poller", {"7": [{"scheduler_name": "scheduler-1", "module": "fork", "queue_number": 0,
                       "queue_size": 1, "return_queue_len": 0}]}),
    ("reactionner", {"7": [{"scheduler_name": "scheduler-1", "module": "fork", "queue_number": 0,
                            "queue_size": 1, "return_queue_len": 0}]}),
    ("broker", [{"module_name": "outside", "queue_size": 3}]),
    ("receiver", {"command_buffer_size": 0}),
])
def test_raw_stats(kind, expected):
    daemon = with_modules(DAEMONS[kind]())
    with http_daemon_serving(daemon.istats) as port:
        stats = HTTPClient("127.0.0.1", port).get("get_raw_stats")
    if isinstance(expected, dict):
        assert expected.items() <= stats.items()
    else:
        assert stats == expected


def test_metrics_read_while_the_scheduler_works():
    """The statsd thread counts the checks without the lock of the main loop."""
    sched = scheduler().sched

    class CheckAddedMeanwhile:
        @property
        def status(self):
            sched.checks["new-%d" % len(sched.checks)] = mock.Mock(status="scheduled")
            return "zombie"

    sched.checks = {number: CheckAddedMeanwhile() for number in range(3)}
    for service in sched.services:
        service.latency = 0
    metrics = {name: value for (name, value, _type) in sched.get_internal_metrics()}
    assert metrics["core.scheduler.checks.zombie"] == 3
    assert metrics["core.scheduler.checks.inpoller"] == 0
    assert metrics["core.scheduler.latency.max"] == 0
