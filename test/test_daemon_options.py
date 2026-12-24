"""Options of the command line of the daemons, with the real programs."""

import json
import os
import pstats
import signal
import stat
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


OBJECTS = """
define timeperiod{
    timeperiod_name  24x7
    alias            always
}
define command{
    command_name  check
    command_line  /bin/true $ARG1$
}
define contact{
    contact_name                   operator
    password                       secret-of-operator
    host_notification_period       24x7
    service_notification_period    24x7
    host_notification_commands     check
    service_notification_commands  check
}
define host{
    host_name           h\u00f4te
    address             192.0.2.1
    check_command       check
    max_check_attempts  1
    check_period        24x7
    contacts            operator
    _SNMPCOMMUNITY      secret-of-host
}
define service{
    host_name            h\u00f4te
    service_description  Load
    check_command        check!1
    max_check_attempts   1
    check_interval       1
    retry_interval       1
    check_period         24x7
    contacts             operator
}
"""


def arbiter(tmp_path, *options):
    """Check of a small configuration by the arbiter."""
    config = tmp_path / "shinken.cfg"
    config.write_text("modules_dir=%s\nlock_file=%s\n" % (tmp_path, tmp_path / "arbiterd.pid")
                      + OBJECTS, encoding="utf-8")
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
    # The signal can come before the first turn of the loop that this function runs
    assert {"main", "wait_for_initial_conf"} <= functions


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


def test_dump_of_the_configuration(tmp_path):
    dump = tmp_path / "dump.json"
    dump.write_text("something longer than nothing")
    dump.chmod(0o644)
    process = arbiter(tmp_path, "--dump_conf", "dump.json")
    assert process.returncode == 0, process.stdout + process.stderr
    objects = json.loads(dump.read_text(encoding="utf-8"))
    host, = objects["hosts"]
    assert (host["host_name"], host["address"]) == ("h\u00f4te", "192.0.2.1")
    assert [service["service_description"] for service in objects["services"]] == ["Load"]
    # The help warns about the passwords, nobody else reads them
    assert "secret-of-operator" in dump.read_text(encoding="utf-8")
    assert "secret-of-host" in dump.read_text(encoding="utf-8")
    assert stat.S_IMODE(dump.stat().st_mode) == 0o600
    assert "secret-of" not in process.stdout + process.stderr


def test_dump_in_a_new_file_or_in_an_impossible_place(tmp_path):
    assert arbiter(tmp_path, "--dump_conf", "new.json").returncode == 0
    assert stat.S_IMODE((tmp_path / "new.json").stat().st_mode) == 0o600
    process = arbiter(tmp_path, "--dump_conf", "missing/dump.json")
    assert process.returncode == 2
    assert "Cannot write the configuration in missing/dump.json" in process.stdout
    assert "Traceback" not in process.stdout + process.stderr
