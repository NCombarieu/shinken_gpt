"""One rule for log_level, the options of the command line and set_log_level.

The console obeys the level. The log files and the broks get at least INFO.
"""

import json
import logging
import os
import re
import subprocess
import sys
import time
from unittest import mock

import pytest

from http_test_server import unused_local_port
from shinken.brok import Brok
from shinken.daemon import Interface
from shinken.daemons.receiverdaemon import Receiver
from shinken.log import BrokHandler, ColorStreamHandler, logger
from shinken_test import time_hacker

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

READY = "Waiting for initial configuration"


@pytest.fixture(autouse=True)
def real_time():
    """The clock of shinken_test does not wait for the other processes."""
    time_hacker.set_real_time()
    yield
    time_hacker.set_my_time()


def levels(text):
    return set(re.findall(r"^\[\d+\] (\w+): \[Shinken\]", text, re.M))


@pytest.fixture
def run(tmp_path):
    """Factory: start a daemon until it waits for its configuration.

    Gives its outputs and the content of its local log.
    """
    (tmp_path / "modules").mkdir()
    local_log = tmp_path / "daemon.log"

    def run_daemon(daemon, log_level, *options, stop=False):
        config = tmp_path / "daemon.ini"
        config.write_text("[daemon]\nworkdir=%s\nmodules_dir=%s\npidfile=%s\nport=%d\n"
                          "host=127.0.0.1\nuse_local_log=1\nlocal_log=%s\nlog_level=%s\n"
                          "http_allow_unauthenticated=1\n"
                          % (tmp_path, tmp_path / "modules", tmp_path / "daemon.pid",
                             unused_local_port(), local_log, log_level))
        # What the previous daemon of this test wrote says nothing about this one
        local_log.unlink(missing_ok=True)
        paths = [tmp_path / "stdout", tmp_path / "stderr"]
        with open(paths[0], "wb") as out, open(paths[1], "wb") as err:
            process = subprocess.Popen(
                [sys.executable, os.path.join(ROOT, "bin", "shinken-" + daemon),
                 "-c", str(config), *options], stdout=out, stderr=err, cwd=tmp_path)
        try:
            deadline = time.monotonic() + 30
            while not (local_log.exists() and READY in local_log.read_text()):
                assert process.poll() is None and time.monotonic() < deadline, \
                    paths[0].read_text() + paths[1].read_text()
                time.sleep(0.05)
            if stop:
                time.sleep(2)
                process.terminate()
                process.wait(30)
        finally:
            process.kill()
            process.wait()
        return [path.read_text() for path in (*paths, local_log)]

    return run_daemon


@pytest.mark.parametrize("daemon, log_level, options, console, files", [
    ("scheduler", "WARNING", [], {"WARNING"}, {"WARNING", "INFO"}),
    ("poller", "WARNING", [], {"WARNING"}, {"WARNING", "INFO"}),
    ("receiver", "ERROR", [], set(), {"WARNING", "INFO"}),
    ("broker", "ERROR", ["--verbose"], {"WARNING", "INFO"}, {"WARNING", "INFO"}),
    ("reactionner", "WARNING", ["--debug"], {"WARNING", "INFO", "DEBUG"},
     {"WARNING", "INFO", "DEBUG"}),
    ("receiver", "DEBUG", [], {"WARNING", "INFO", "DEBUG"}, {"WARNING", "INFO", "DEBUG"}),
    ("scheduler", "DEBUG", ["--verbose"], {"WARNING", "INFO"}, {"WARNING", "INFO"}),
])
def test_level_of_the_console_and_of_the_files(run, tmp_path, daemon, log_level, options,
                                               console, files):
    other = tmp_path / "other.log"
    stdout, stderr, local_log = run(daemon, log_level, *options, "--logfile", str(other))
    assert levels(stdout) == console
    assert levels(local_log) == files
    assert set(re.findall(r"^\[(\w+) *\] Shinken ", other.read_text(), re.M)) == files
    assert "[Shinken]" not in stderr
    # Each line once, first ones included
    lines = [line for line in local_log.splitlines() if "http_allow_unauthenticated is set" in line]
    assert len(lines) == 1
    assert stdout.count("http_allow_unauthenticated is set") == (1 if console else 0)


@pytest.mark.parametrize("log_level, options, console", [
    ("WARNING", [], {"WARNING"}),
    ("WARNING", ["--verbose"], {"WARNING", "INFO"}),
])
def test_level_of_the_json_console(run, log_level, options, console):
    stdout, stderr, local_log = run("poller", log_level, "--json-logs", *options)
    assert levels(stdout) == set()
    entries = [json.loads(line) for line in stderr.splitlines()]
    assert {entry["level"] for entry in entries if entry["logger"] == "Shinken"} == console
    assert "INFO" in levels(local_log)
    assert len([e for e in entries if "http_allow_unauthenticated is set" in e["message"]]) == 1
    assert {e["module"] for e in entries} == ({"http_daemon", "daemon", "satellite"} if options
                                              else {"daemon"})


@pytest.mark.parametrize("daemon", ["receiver", "broker"])
def test_nothing_else_than_the_log_on_the_console(run, daemon):
    """No dot while the daemon waits, no other line when it stops."""
    stdout, stderr, local_log = run(daemon, "INFO", stop=True)
    assert [line for line in stdout.splitlines() if not re.match(r"\[\d+\] [A-Z]+: ", line)] == []
    assert stderr == ""
    assert stdout.count("Stopping daemon. Exiting") == 1
    assert "Stopping daemon. Exiting" in local_log
    stdout, stderr, _ = run(daemon, "INFO", "--json-logs", stop=True)
    assert stdout == ""
    assert "Stopping daemon. Exiting" in [json.loads(line)["message"]
                                          for line in stderr.splitlines()]


def test_receiver_at_work_writes_no_dot(capsys):
    receiver = mock.Mock(spec=Receiver, new_conf=None, show_waiting=Receiver.show_waiting)
    Receiver.do_loop_turn(receiver)
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("options, expected", [
    ([], {"INFO"}), (["--verbose"], {"INFO"}), (["--debug"], {"INFO", "DEBUG"}),
])
def test_level_of_the_arbiter_which_checks_its_configuration(tmp_path, options, expected):
    config = tmp_path / "shinken.cfg"
    config.write_text("modules_dir=%s\nlog_level=ERROR\n" % tmp_path)
    process = subprocess.run(
        [sys.executable, os.path.join(ROOT, "bin", "shinken-arbiter"), "-v", *options,
         "-c", str(config)], capture_output=True, text=True, timeout=60)
    assert expected == levels(process.stdout) - {"WARNING"}, process.stdout


def test_debugfile_in_the_foreground(run, tmp_path):
    debug_file = tmp_path / "debug.log"
    debug_file.write_text("previous run\n")
    stdout, _, _ = run("poller", "WARNING", "--debugfile", str(debug_file))
    everything = {"WARNING", "INFO", "DEBUG"}
    assert levels(debug_file.read_text()) == levels(stdout) == everything
    assert "previous run" not in debug_file.read_text()
    # From the first message
    assert debug_file.read_text().count("License: AGPL") == 1


def test_debugfile_which_cannot_be_opened(tmp_path):
    config = tmp_path / "daemon.ini"
    config.write_text("[daemon]\nworkdir=%s\npidfile=%s\nport=%d\nhost=127.0.0.1\n"
                      "use_local_log=0\n"
                      % (tmp_path, tmp_path / "daemon.pid", unused_local_port()))
    process = subprocess.run(
        [sys.executable, os.path.join(ROOT, "bin", "shinken-poller"), "-c", str(config),
         "--debugfile", str(tmp_path / "missing" / "debug.log")],
        capture_output=True, text=True, timeout=60)
    assert process.returncode == 2
    assert "Opening the debug file '%s' failed" % (tmp_path / "missing" / "debug.log") \
        in process.stdout


class Broks(list):
    add = list.append


def test_level_changed_while_running(tmp_path, monkeypatch, capsys):
    """By set_log_level: same rule as at the start, whatever the command line said."""
    old_level = logger.requested_level
    monkeypatch.setattr(logger, "handlers", [ColorStreamHandler(sys.stdout)])
    monkeypatch.setattr(logger, "forced_level", "DEBUG")
    monkeypatch.setattr(logger, "log_set", True)
    # The messages of the other tests
    logger.pre_log_buffer.clear()
    broks = Broks()
    logger.load_obj(broks)
    path = tmp_path / "daemon.log"
    logger.register_local_log(str(path))
    interface = Interface(None)
    try:
        for asked, console, elsewhere in (("ERROR", ["ERROR"], ["INFO", "ERROR"]),
                                          ("DEBUG", ["DEBUG", "INFO", "ERROR"],
                                           ["DEBUG", "INFO", "ERROR"])):
            interface.set_log_level(asked)
            assert interface.get_log_level() == asked
            path.write_text("")
            del broks[:]
            for level in (logging.DEBUG, logging.INFO, logging.ERROR):
                logger.log(level, "message")
            assert re.findall(r"\] (\w+):", capsys.readouterr().out) == console
            assert re.findall(r"\] (\w+):", path.read_text()) == elsewhere
            assert all(isinstance(brok, Brok) for brok in broks) and len(broks) == 2
    finally:
        for handler in logger.handlers:
            if not isinstance(handler, (BrokHandler, ColorStreamHandler)):
                handler.close()
        monkeypatch.undo()
        logger.setLevel(old_level)
