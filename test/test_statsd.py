"""Metrics sent to a statsd server: right names, and never a trouble for the daemon."""

import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from http_test_server import http_daemon_serving, unused_local_port

from shinken import stats as stats_module
from shinken.daemon import Interface
from shinken.http_client import HTTPClient
from shinken.stats import Stats

ROOT = Path(__file__).resolve().parents[1]


class App:
    cur_conf = None

    def get_internal_metrics(self):
        return [("core.poller.mem", 1024, "system"), ("core.poller.broks.queue", 3, "queue")]


@pytest.fixture
def server():
    """A statsd server, on a local port."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.settimeout(10)
        yield sock


def make_stats(port, **options):
    stats = Stats()
    options = {"statsd_host": "127.0.0.1", "statsd_enabled": True, "statsd_interval": 1, **options}
    stats.register(App(), "poller-1", "poller", statsd_port=port, **options)
    return stats


def port_of(server):
    return server.getsockname()[1]


def received(server, count):
    return [server.recv(1000).decode() for _ in range(count)]


def nothing_left(server):
    server.setblocking(False)
    with pytest.raises(BlockingIOError):
        server.recv(1000)
    return True


@pytest.mark.parametrize("options, prefix, suffix", [
    ({}, "shinken.", ""),
    ({"statsd_pattern": ""}, "shinken.", ""),
    ({"statsd_prefix": "prod"}, "prod.", ""),
    ({"statsd_prefix": ""}, "", ""),
    ({"statsd_pattern": "{service}.{name}.{metric}.end"}, "poller.poller-1.", ".end"),
    # Mistakes of the administrator: the prefix is used
    ({"statsd_pattern": "x.{unknown}.{metric}"}, "shinken.", ""),
    ({"statsd_pattern": "x.{}"}, "shinken.", ""),
    ({"statsd_pattern": "x.{metric"}, "shinken.", ""),
    ({"statsd_pattern": "x.{metric.name}"}, "shinken.", ""),
])
def test_name_and_value_of_the_metrics(server, caplog, options, prefix, suffix):
    stats = make_stats(port_of(server), **options)
    stats.load_statsd()
    for _ in range(2):
        stats.incr("count", 2, "queue")
        stats.gauge("length", 7, "queue")
        stats.timing("spent", 0.25, "perf")
    lines = [prefix + "count" + suffix + ":2|c", prefix + "length" + suffix + ":7|g",
             prefix + "spent" + suffix + ":250|ms"]
    assert received(server, 6) == lines * 2
    errors = [m for m in caplog.messages if "Failed to build metric name" in m]
    assert len(errors) == (1 if options.get("statsd_pattern", "").startswith("x.") else 0)


def test_gauge_with_decimals(server):
    """The latency of the checks is a number of seconds, often under 1."""
    stats = make_stats(port_of(server))
    stats.load_statsd()
    for value in (0.25, 1 / 3, 0.0, 12, 5 * 1024 ** 3):
        stats.gauge("latency", value, "queue")
    assert [line.partition(":")[2] for line in received(server, 5)] == [
        "0.25|g", "0.333|g", "0.0|g", "12|g", "5368709120|g"]


def test_only_the_types_asked_for(server):
    stats = make_stats(port_of(server), statsd_types="queue, system")
    stats.load_statsd()
    for metric_type in ("perf", "queue", "object", "system"):
        stats.incr(metric_type, 1, metric_type)
    assert received(server, 2) == ["shinken.queue:1|c", "shinken.system:1|c"]
    assert nothing_left(server)


def test_new_configuration_forgets_the_previous_one(server):
    stats = make_stats(port_of(server), statsd_types="queue", statsd_pattern="old.{metric}")
    stats.load_statsd()
    stats.register(App(), "poller-1", "poller", "127.0.0.1", port_of(server), statsd_enabled=True)
    stats.load_statsd()
    stats.incr("count", 1, "perf")
    assert received(server, 1) == ["shinken.count:1|c"]
    stats.register(App(), "poller-1", "poller", "127.0.0.1", port_of(server))
    stats.incr("count", 1, "perf")
    assert nothing_left(server)


@pytest.mark.parametrize("host, port", [
    ("127.0.0.1", None),  # nobody listens
    ("127.0.0.1", 0),
    ("127.0.0.1", 99999),
    ("255.255.255.255", 8125),  # refused by the system
    ("statsd.invalid", 8125),
    ("statsd..invalid", 8125),
    ("", 8125),
])
def test_unusable_server_is_not_an_error_for_the_daemon(caplog, host, port):
    stats = make_stats(unused_local_port() if port is None else port, statsd_host=host)
    for _ in range(3):
        stats.load_statsd()
        for name in ("count", "not\udcffencodable"):
            stats.incr(name, 1, "queue")
            stats.gauge(name, 1, "queue")
            stats.timing(name, 1, "perf")
    # Not one line by metric
    assert len([m for m in caplog.messages if "statsd server" in m]) <= 1


def test_names_are_resolved_out_of_the_main_loop(server, monkeypatch):
    """A name server may need a minute to fail, or to give the address."""
    answers, answer_comes = [OSError("no name server"), "127.0.0.1"], threading.Event()

    def gethostbyname(name):
        assert name == "statsd.example.com"
        assert threading.current_thread() is not threading.main_thread()
        assert answer_comes.wait(20)
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, OSError):
            raise answer
        return answer

    monkeypatch.setattr(stats_module.socket, "gethostbyname", gethostbyname)
    stats = Stats()
    stats.launch_harvester_thread()
    start = time.monotonic()
    stats.register(App(), "poller-1", "poller", "statsd.example.com", port_of(server),
                   statsd_enabled=True, statsd_interval=1)
    stats.incr("too.early", 1, "queue")
    assert time.monotonic() - start < 5
    answer_comes.set()
    # It tries again after the failure, then sends the metrics of the daemon
    assert received(server, 2) == ["shinken.core.poller.mem:1024|g",
                                   "shinken.core.poller.broks.queue:3|g"]
    stats.statsd_enabled = False


def test_address_already_known_is_kept_during_a_failure(server, monkeypatch):
    stats = make_stats(port_of(server))
    stats.load_statsd()

    def gethostbyname(_):
        raise OSError("no name server")

    monkeypatch.setattr(stats_module.socket, "gethostbyname", gethostbyname)
    stats.load_statsd()
    stats.incr("count", 1, "queue")
    assert received(server, 1) == ["shinken.count:1|c"]


@pytest.mark.parametrize("pattern", [None, "shinken.{name}.{metric}"])
def test_requests_are_answered_with_statsd(server, monkeypatch, pattern):
    stats = make_stats(port_of(server), statsd_pattern=pattern)
    stats.load_statsd()
    monkeypatch.setattr("shinken.http_daemon.statsmgr", stats)
    with http_daemon_serving(Interface(App())) as port:
        assert HTTPClient("127.0.0.1", port).get("ping") == "pong"
    name = "shinken.http.ping" if pattern is None else "shinken.poller-1.http.ping"
    assert received(server, 1)[0].startswith(name + ".args:")


def test_check_of_a_configuration_with_statsd(tmp_path):
    etc = tmp_path / "etc"
    shutil.copytree(ROOT / "etc", etc)
    path = etc / "shinken.cfg"
    lines = [line for line in path.read_text(encoding="utf-8").splitlines()
             if not line.startswith(("statsd_", "modules_dir", "workdir", "lock_file",
                                     "local_log"))]
    path.write_text("\n".join(lines + [
        "statsd_enabled=1", "statsd_host=127.0.0.1", "modules_dir=%s" % (ROOT / "modules"),
        "workdir=%s" % tmp_path, "lock_file=%s/pid" % tmp_path, "local_log=%s/log" % tmp_path]),
        encoding="utf-8")
    proc = subprocess.run([sys.executable, str(ROOT / "bin" / "shinken-arbiter"), "-v", "-c",
                           str(path)], capture_output=True, text=True, timeout=50, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Traceback" not in proc.stdout + proc.stderr
