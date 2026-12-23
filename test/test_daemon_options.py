"""Options of the command line of the daemons, with the real programs."""

import os
import pstats
import signal
import subprocess
import sys
import time

import pytest
from http_test_server import unused_local_port

from shinken_test import time_hacker

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(autouse=True)
def real_time():
    """The clock of shinken_test does not wait for the other processes."""
    time_hacker.set_real_time()
    yield
    time_hacker.set_my_time()


def command(daemon, *options):
    return [sys.executable, os.path.join(ROOT, "bin", "shinken-" + daemon), *options]


def arbiter(tmp_path, *options):
    """Check of a small configuration by the arbiter."""
    config = tmp_path / "shinken.cfg"
    config.write_text("modules_dir=%s\nlock_file=%s\n" % (tmp_path, tmp_path / "arbiterd.pid"))
    return subprocess.run(command("arbiter", "-v", "-c", str(config), *options),
                          capture_output=True, text=True, timeout=60, cwd=tmp_path)


@pytest.mark.parametrize("daemon", ["broker", "poller", "reactionner", "receiver", "scheduler"])
def test_profile(tmp_path, daemon):
    workdir = tmp_path / "workdir"
    workdir.mkdir()
    local_log = tmp_path / "daemon.log"
    config = tmp_path / "daemon.ini"
    config.write_text("[daemon]\nworkdir=%s\nmodules_dir=%s\npidfile=%s\nport=%d\n"
                      "host=127.0.0.1\nlocal_log=%s\n"
                      % (workdir, tmp_path, tmp_path / "daemon.pid", unused_local_port(),
                         local_log))
    with open(tmp_path / "output", "wb") as output:
        process = subprocess.Popen(command(daemon, "-c", str(config), "-p", "daemon.profile"),
                                   stdout=output, stderr=output, cwd=tmp_path)
    try:
        deadline = time.monotonic() + 30
        while not (local_log.exists() and "Waiting for initial" in local_log.read_text()):
            assert process.poll() is None and time.monotonic() < deadline, \
                (tmp_path / "output").read_text()
            time.sleep(0.05)
        process.send_signal(signal.SIGTERM)
        assert process.wait(30) == 0
    finally:
        process.kill()
        process.wait()
    functions = {name for (_path, _line, name) in
                 pstats.Stats(str(tmp_path / "daemon.profile")).stats}
    assert {"main", "handleRequests"} <= functions


def test_profile_of_the_arbiter(tmp_path):
    process = arbiter(tmp_path, "--profile", "arbiter.profile")
    assert process.returncode == 0, process.stdout + process.stderr
    functions = {name for (_path, _line, name) in
                 pstats.Stats(str(tmp_path / "arbiter.profile")).stats}
    assert "load_config_file" in functions


def test_migrate_is_an_unknown_option_of_the_arbiter(tmp_path):
    process = arbiter(tmp_path, "-m", "mongodb")
    assert process.returncode == 2
    assert "shinken-arbiter: error: " in process.stderr
    assert "Traceback" not in process.stdout + process.stderr
