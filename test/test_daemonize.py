#!/usr/bin/env python
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Shinken is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with Shinken.  If not, see <http://www.gnu.org/licenses/>.

"""The real programs with --daemon: start in the background, --replace, stop."""

import os
import signal
import subprocess
import sys
import time

import pycurl
import pytest
from http_test_server import unused_local_port
from shinken_test import time_hacker

# Runs a program for which it is tomorrow as soon as a file exists
TOMORROW = """
import os, runpy, sys, time
del sys.argv[0]
flag, program = sys.argv.pop(0), sys.argv[0]
real_time, real_time_ns = time.time, time.time_ns
time.time = lambda: real_time() + 86400 * os.path.exists(flag)
time.time_ns = lambda: real_time_ns() + 86400 * 10 ** 9 * os.path.exists(flag)
runpy.run_path(program, run_name='__main__')
"""

BIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin")

pytestmark = pytest.mark.skipif(not hasattr(os, "fork"), reason="POSIX only")


@pytest.fixture(autouse=True)
def real_time():
    """The clock of shinken_test does not wait for the other processes."""
    time_hacker.set_real_time()
    yield
    time_hacker.set_my_time()


def wait_until(condition, delay=30):
    deadline = time.monotonic() + delay
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.05)


def is_running(pid):
    try:
        with open("/proc/%d/stat" % pid) as stat:
            return stat.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


class Program:
    def __init__(self, kind, directory):
        self.kind = kind
        self.port = unused_local_port()
        self.pidfile = directory / "daemon.pid"
        self.log = directory / "daemon.log"
        self.config = directory / "daemon.ini"
        self.tomorrow = directory / "tomorrow"
        self.config.write_text("\n".join((
            "[daemon]", "workdir=%s" % directory, "modules_dir=%s" % directory, "host=127.0.0.1",
            "port=%d" % self.port, "pidfile=%s" % self.pidfile, "local_log=%s" % self.log)))
        self.pids = []

    def launch(self, *options, **kwargs):
        """The command gives the prompt back"""
        done = subprocess.run([sys.executable, "-c", TOMORROW, str(self.tomorrow),
                               os.path.join(BIN, "shinken-" + self.kind),
                               "--daemon", "-c", str(self.config), *options],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=30, **kwargs)
        if done.returncode == 0:
            self.pids.append(int(self.pidfile.read_text()))
        return done

    def get(self, path):
        """The answer, None if there is none or if it is an error"""
        con = pycurl.Curl()
        con.setopt(con.URL, "http://127.0.0.1:%d/%s" % (self.port, path))
        con.setopt(con.PROXY, "")
        con.setopt(con.TIMEOUT, 5)
        con.setopt(con.FAILONERROR, True)
        try:
            return con.perform_rs()
        except pycurl.error:
            return None
        finally:
            con.close()

    def ping(self):
        return self.get("ping") == '"pong"'


@pytest.fixture
def program(request, tmp_path):
    program = Program(request.param, tmp_path)
    yield program
    for pid in program.pids:
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


@pytest.mark.parametrize(
    "program", ["scheduler", "poller", "reactionner", "broker", "receiver"], indirect=True)
def test_daemon_in_the_background(program):
    done = program.launch()
    assert done.returncode == 0, done.stdout
    pid = program.pids[0]
    wait_until(program.ping)
    # In its own session, without the terminal nor the files of the command
    assert os.getsid(pid) == os.getpgid(pid) != os.getsid(0)
    assert {os.readlink("/proc/%d/fd/%d" % (pid, fd)) for fd in (0, 1, 2)} == {os.devnull}
    assert os.readlink("/proc/%d/cwd" % pid) == str(program.config.parent)

    os.kill(pid, signal.SIGTERM)
    wait_until(lambda: not is_running(pid))
    assert not program.pidfile.exists()
    assert "Traceback" not in program.log.read_text()


@pytest.mark.parametrize("program", ["scheduler", "poller"], indirect=True)
def test_replace(program):
    # As if it was started with & by a script
    assert program.launch(
        preexec_fn=lambda: signal.signal(signal.SIGQUIT, signal.SIG_IGN)).returncode == 0
    first = program.pids[0]
    wait_until(program.ping)
    refused = program.launch()
    assert refused.returncode == 1
    assert b"valid pidfile exists (pid=%d)" % first in refused.stdout
    assert program.ping()

    replaced = program.launch("--replace")
    assert replaced.returncode == 0, replaced.stdout
    second = program.pids[1]
    assert second != first
    assert not is_running(first)
    # A clean stop, with the retention
    assert "Stopping daemon. Exiting" in program.log.read_text()
    wait_until(program.ping)
    assert int(program.pidfile.read_text()) == second


@pytest.mark.parametrize("program", ["scheduler", "poller"], indirect=True)
def test_log_files_after_midnight(program, tmp_path):
    """The rotation closes the old files, and nothing else: not our listening socket."""
    other_log = tmp_path / "other.log"
    done = program.launch("--logfile", str(other_log))
    assert done.returncode == 0, done.stdout
    wait_until(program.ping)
    wait_until(lambda: "Waiting for initial configuration" in program.log.read_text())
    # Still written once in the background
    assert "Waiting for initial configuration" in other_log.read_text()

    program.tomorrow.touch()
    # The refusal of a request without secret is a new line
    assert program.get("get_running_id") is None
    yesterday = time.strftime("%Y-%m-%d")
    for log in (program.log, other_log):
        wait_until((tmp_path / ("%s.%s" % (log.name, yesterday))).exists)
        wait_until(lambda: "get_running_id" in log.read_text())
    assert program.ping()
    assert is_running(program.pids[0])
