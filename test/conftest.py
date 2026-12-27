"""Pytest compatibility helpers for the legacy Shinken test suite."""

import logging
import os
import re
import signal
import sys
import unittest

import pytest

# The historical suite imports unittest2 throughout. On supported Python 3
# versions the stdlib unittest module provides the required API, so alias it
# during collection instead of carrying the obsolete unittest2 dependency.
sys.modules.setdefault("unittest2", unittest)

# Preserve the historical regexp assertion semantics consistently across all
# supported Python versions. Python 3.11/3.12 still expose the deprecated
# assertRegexpMatches alias while Python 3.13 removes it; the stdlib
# implementation behind the older alias now rejects an empty expected pattern.
# The legacy suite intentionally uses an empty regexp to assert that a log
# stream is empty, so provide one compatibility implementation everywhere.
def _assert_regexp_matches(self, text, expected_regexp, msg=None):
    regexp = re.compile(expected_regexp) if isinstance(expected_regexp, str) else expected_regexp
    if regexp.search(text) is None:
        standard_msg = "%r does not match %r" % (text, regexp.pattern)
        self.fail(self._formatMessage(msg, standard_msg))


unittest.TestCase.assertRegexpMatches = _assert_regexp_matches


# Its name looks like the one of a test file. Pytest would import it a second time
# under another name, with a second fake clock on top of the first one.
collect_ignore = ["shinken_test.py"]

# What a machine may not have. A test skipped for another reason is a failure, so
# that nobody forgets a test that was only disabled for some time.
ACCEPTED_SKIPS = re.compile(
    r"Skipped: (needs |no IPv6|localhost does not resolve to ::1|cannot bind ::1"
    r"|(named pipes are )?POSIX only|this pycurl only has HTTPPOST"
    r"|the quadlet generator is not installed|systemd is not installed)")


def refuse_unexpected_skip(report):
    if report.skipped and isinstance(report.longrepr, tuple):
        path, line, reason = report.longrepr
        if not ACCEPTED_SKIPS.match(reason):
            report.outcome = "failed"
            report.longrepr = "%s\n%s:%s: this reason is not in ACCEPTED_SKIPS of conftest.py" % (
                reason, path, line)


@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report():
    refuse_unexpected_skip((yield).get_result())


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport():
    refuse_unexpected_skip((yield).get_result())


def pytest_collection_modifyitems(items):
    phantoms = [item.nodeid for item in items if item.name == "runTest"]
    if phantoms:
        raise pytest.UsageError(
            "A runTest method counts as one more test in each file that imports its class, "
            "remove it:\n" + "\n".join(phantoms))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item):
    """Give each test the clock and the signals of a new process.

    The clock of the ShinkenTest classes is a fake one, that each test moves:
    without this, the result of a test depends on those that ran before it. The
    daemons that the tests create catch the signals, Ctrl-C included.
    """
    shinken_test = sys.modules.get("shinken_test")
    if shinken_test is not None:
        shinken_test.time_hacker.my_offset = 0
        if item.cls is not None and issubclass(item.cls, shinken_test.ShinkenTest):
            shinken_test.time_hacker.set_my_time()
        else:
            shinken_test.time_hacker.set_real_time()
    handlers = [(number, signal.getsignal(number)) for number in (signal.SIGINT, signal.SIGTERM)]
    yield
    for number, handler in handlers:
        signal.signal(number, handler)


@pytest.fixture(autouse=True, scope="class")
def logger_state():
    """Give back the logger as it was after each class, or function out of a class.

    There is one logger for all the daemons that the tests create: they give it
    their name, their level, their file and the object that takes the broks.
    """
    from shinken.log import logger
    state = dict(vars(logger), handlers=logger.handlers[:])
    handlers = [(handler, handler.level, handler.formatter) for handler in logger.handlers]
    yield
    vars(logger).update(state)
    logger.pre_log_buffer.clear()
    logging.Logger.setLevel(logger, logger.level)  # for the cache of isEnabledFor()
    for handler, level, formatter in handlers:
        handler.setLevel(level)
        handler.setFormatter(formatter)


@pytest.fixture(autouse=True, scope="session")
def shared_secret(tmp_path_factory):
    """Give the daemons started by the tests, in any process, the same secret.

    Without it they would refuse each other's requests, or use the real secret
    of a Shinken installed on the machine.
    """
    path = tmp_path_factory.mktemp("secret") / "shared_secret"
    path.write_text("secret-of-the-test-session\n")
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("SHINKEN_SHARED_SECRET_FILE", str(path))
        yield path


@pytest.fixture(autouse=True)
def normalize_legacy_log_paths(monkeypatch):
    """Keep captured legacy log paths stable across checkout locations."""
    from shinken.brok import Brok

    original_prepare = Brok.prepare
    test_dir = os.path.dirname(os.path.abspath(__file__)) + os.sep

    def prepare_with_relative_test_paths(self):
        result = original_prepare(self)
        if self.type == "log":
            log = self.data.get("log")
            if isinstance(log, str):
                self.data["log"] = log.replace(test_dir, "")
        return result

    monkeypatch.setattr(Brok, "prepare", prepare_with_relative_test_paths)


@pytest.fixture(autouse=True)
def run_from_test_directory(monkeypatch):
    """Run every test from the ``test`` directory.

    The legacy tests use paths relative to ``test/`` (``etc/...``,
    ``libexec/...``). Changing directory makes ``python -m pytest test``
    from the repository root behave like ``pytest`` run inside ``test/``.
    """
    monkeypatch.chdir(os.path.dirname(os.path.abspath(__file__)))
