"""Pidfile left by a previous run: never an obstacle, unless its daemon still runs."""

import contextlib
import logging
import os
import signal
import socket
import subprocess
import sys
import time

import pytest

from http_test_server import unused_local_port
from shinken.daemons.pollerdaemon import Poller
from shinken_test import time_hacker

SLEEP = "import time; print('ready', flush=True); time.sleep(60)"


@pytest.fixture(autouse=True)
def real_time():
    """The clock of shinken_test does not wait for the other processes."""
    time_hacker.set_real_time()
    yield
    time_hacker.set_my_time()


@pytest.fixture
def poller(tmp_path, caplog):
    """A poller about to open its pidfile."""
    caplog.set_level(logging.INFO)
    old_umask = os.umask(0o022)
    daemon = Poller(None, False, False, False, None, None)
    daemon.pidfile = str(tmp_path / "pollerd.pid")
    daemon.graceful_enabled = False
    yield daemon
    os.umask(old_umask)


@pytest.fixture
def start():
    """Factory of other processes, launched like a script."""
    processes = []

    def start_process(path, *args, code="", **options):
        path.write_text(code + SLEEP)
        process = subprocess.Popen([sys.executable, str(path), *args], stdout=subprocess.PIPE,
                                   **options)
        processes.append(process)
        assert process.stdout.readline() == b"ready\n"
        return process

    yield start_process
    for process in processes:
        process.kill()
        process.wait()
        process.stdout.close()


def write(poller, content):
    with open(poller.pidfile, "wb") as fd:
        fd.write(str(content).encode() if not isinstance(content, bytes) else content)


def check_it_starts(poller, caplog, stale):
    poller.check_parallel_run()
    poller.write_pid()
    with open(poller.pidfile) as fd:
        assert fd.read() == str(os.getpid())
    messages = [m for m in caplog.messages if "tale pidfile" in m]
    assert len(messages) == (1 if stale else 0)
    if stale:
        assert messages[0].startswith("Stale pidfile exists at %s (" % poller.pidfile)
    return messages


def test_first_start_says_nothing(poller, caplog):
    check_it_starts(poller, caplog, stale=False)


def test_empty_pidfile(poller, caplog):
    write(poller, "")
    check_it_starts(poller, caplog, stale=False)


@pytest.mark.parametrize("content", ["abc", b"\xff\xfe\x00", "0", "-1", "9" * 40, "12.5", "7 8"])
def test_garbage(poller, caplog, content):
    write(poller, content)
    check_it_starts(poller, caplog, stale=True)


@pytest.mark.parametrize("pid", [os.getpid, os.getppid])
def test_our_own_pid(poller, caplog, pid):
    """In a container the daemon gets the same pid at each start."""
    write(poller, pid())
    check_it_starts(poller, caplog, stale=True)


def test_dead_process(poller, caplog, tmp_path, start):
    process = start(tmp_path / "shinken-poller")
    process.kill()
    process.wait()
    write(poller, process.pid)
    check_it_starts(poller, caplog, stale=True)


@pytest.mark.parametrize("name, args", [
    ("something-else", []),
    ("shinken-scheduler", []),
    ("shinken-poller-like", []),
])
def test_other_program_with_the_same_pid(poller, caplog, tmp_path, start, name, args):
    process = start(tmp_path / name, *args)
    write(poller, process.pid)
    assert "another program" in check_it_starts(poller, caplog, stale=True)[0]
    assert process.poll() is None


@pytest.mark.parametrize("name", ["shinken-poller", "shinken-poller.py"])
def test_running_daemon_is_respected(poller, tmp_path, start, name):
    process = start(tmp_path / name, "-c", "/etc/shinken/daemons/pollerd.ini")
    write(poller, process.pid)
    with pytest.raises(SystemExit, match="valid pidfile exists"):
        poller.check_parallel_run()
    assert process.poll() is None
    with open(poller.pidfile) as fd:
        assert fd.read() == str(process.pid)


@pytest.mark.parametrize("own_group", [True, False])
def test_running_daemon_is_replaced_when_asked_for(poller, tmp_path, start, own_group):
    process = start(tmp_path / "shinken-poller", start_new_session=own_group)
    write(poller, process.pid)
    poller.do_replace = True
    poller.check_parallel_run()
    assert process.wait(10) == -signal.SIGTERM
    poller.write_pid()


# Its pidfile is in its argument. The stop takes some time, like a big retention
CLEAN_STOP = """
import os, signal, sys, time

def stop(sig, frame):
    time.sleep(2)
    os.unlink(sys.argv[1])
    sys.exit(3)

signal.signal(signal.SIGTERM, stop)
"""


def test_daemon_that_ignores_sigquit_is_replaced_after_its_stop(poller, tmp_path, start):
    """A script that starts it with & does this. It went on, and the new one failed later"""
    process = start(tmp_path / "shinken-poller", poller.pidfile, code=CLEAN_STOP,
                    preexec_fn=lambda: signal.signal(signal.SIGQUIT, signal.SIG_IGN))
    write(poller, process.pid)
    poller.do_replace = True
    poller.check_parallel_run()
    assert process.poll() == 3
    poller.write_pid()
    with open(poller.pidfile) as fd:
        assert fd.read() == str(os.getpid())


def test_frozen_daemon_is_killed(poller, tmp_path, start, monkeypatch, caplog):
    monkeypatch.setattr("shinken.daemon.REPLACE_TIME", 1)
    process = start(tmp_path / "shinken-poller",
                    preexec_fn=lambda: signal.signal(signal.SIGTERM, signal.SIG_IGN))
    write(poller, process.pid)
    poller.do_replace = True
    poller.check_parallel_run()
    assert process.poll() == -signal.SIGKILL
    assert "instance %d still runs after 1 seconds and SIGTERM" % process.pid in caplog.text
    poller.write_pid()


# The child of an older version, like a module: it does not die with its daemon
FROZEN = """
import os, signal, socket, sys, time

listening = socket.create_server(("127.0.0.1", int(sys.argv[1])))
if not os.fork():
    time.sleep(60)
    os._exit(0)
signal.signal(signal.SIGTERM, signal.SIG_IGN)
"""


def test_children_of_a_frozen_daemon_are_killed(poller, tmp_path, start, monkeypatch):
    """They kept its port: the new one could not start, and there was no daemon any more"""
    monkeypatch.setattr("shinken.daemon.REPLACE_TIME", 1)
    port = unused_local_port()
    first = start(tmp_path / "shinken-scheduler", process_group=0)
    process = start(tmp_path / "shinken-poller", str(port), code=FROZEN,
                    process_group=first.pid)
    child, = poller.get_children(process.pid)
    write(poller, process.pid)
    poller.do_replace = True
    try:
        poller.check_parallel_run()
        assert process.poll() == -signal.SIGKILL
        socket.create_server(("127.0.0.1", port)).close()
    finally:
        # Not with its old pid if it is dead, as it should be
        with contextlib.suppress(OSError), open("/proc/%d/cmdline" % child, "rb") as fd:
            if os.fsencode(tmp_path) in fd.read():
                os.kill(child, signal.SIGKILL)
    # Another daemon of the same script
    assert first.poll() is None
    poller.write_pid()


def test_other_daemons_of_the_same_script_are_not_stopped(poller, tmp_path, start):
    """They are in the same process group, as the script did not use --daemon"""
    first = start(tmp_path / "shinken-scheduler", process_group=0)
    process = start(tmp_path / "shinken-poller", process_group=first.pid)
    write(poller, process.pid)
    poller.do_replace = True
    poller.check_parallel_run()
    assert process.poll() == -signal.SIGTERM
    assert first.poll() is None
    poller.write_pid()


def test_two_daemons_with_the_same_pidfile(tmp_path):
    """With the real programs: refused, then accepted after a kill -9."""
    (tmp_path / "modules").mkdir()
    pidfile = tmp_path / "pollerd.pid"
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def launch(number):
        config = tmp_path / ("%d.ini" % number)
        config.write_text("[daemon]\nworkdir=%s\nmodules_dir=%s\npidfile=%s\nport=%d\n"
                          "host=127.0.0.1\nuse_local_log=0\n"
                          % (tmp_path, tmp_path / "modules", pidfile, unused_local_port()))
        with open(tmp_path / ("%d.log" % number), "w") as log:
            return subprocess.Popen([sys.executable, os.path.join(root, "bin", "shinken-poller"),
                                     "-c", str(config)], stdout=log, stderr=subprocess.STDOUT)

    def wait_for_pid(process):
        deadline = time.monotonic() + 30
        while not pidfile.exists() or pidfile.read_text() != str(process.pid):
            assert process.poll() is None and time.monotonic() < deadline
            time.sleep(0.05)

    first = launch(1)
    processes = [first]
    try:
        wait_for_pid(first)
        second = launch(2)
        processes.append(second)
        assert second.wait(30) == 1
        assert "valid pidfile exists (pid=%d)" % first.pid in (tmp_path / "2.log").read_text()
        first.kill()
        first.wait()
        third = launch(3)
        processes.append(third)
        wait_for_pid(third)
    finally:
        for process in processes:
            process.kill()
            process.wait()
