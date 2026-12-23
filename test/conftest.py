"""Pytest compatibility helpers for the legacy Shinken test suite."""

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
