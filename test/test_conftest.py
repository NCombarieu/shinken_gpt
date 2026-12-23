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

"""What conftest.py guarantees to the other tests."""

import os
import shutil
import signal
import subprocess
import sys
import textwrap
import time
import unittest

import pytest

from shinken_test import ShinkenTest, time_hacker
from shinken.log import logger

# Before the first test
SIGINT_HANDLER = signal.getsignal(signal.SIGINT)
LOGGER_STATE = logger.name, logger.level, len(logger.handlers)


def run_pytest(directory, **files):
    """The output of pytest for these test files, with the conftest.py of the suite"""
    shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'conftest.py'), directory)
    for name, source in files.items():
        (directory / (name + '.py')).write_text(textwrap.dedent(source))
    proc = subprocess.run([sys.executable, '-m', 'pytest', '-c', os.devnull, '--rootdir', '.',
                           '-p', 'no:cacheprovider', '--continue-on-collection-errors'],
                          cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return proc.returncode, proc.stdout


def test_unexpected_skips_are_failures(tmp_path):
    returncode, output = run_pytest(tmp_path, test_module="""
        import pytest
        pytest.skip("too slow", allow_module_level=True)
        """, test_functions="""
        import unittest
        import pytest

        class TestCase(unittest.TestCase):
            @unittest.skip("disabled for now")
            def test_disabled(self):
                pass

            def test_accepted(self):
                self.skipTest("needs a machine that nobody has")

        @pytest.mark.skipif(True, reason="broken")
        def test_broken():
            pass

        def test_missing_module():
            pytest.importorskip("module_that_does_not_exist")

        def test_good():
            pass
        """)
    assert returncode == 1, output
    assert "2 failed, 1 passed, 1 skipped, 2 errors" in output, output
    for reason in ("ERROR test_module.py - Skipped: too slow",
                   "FAILED test_functions.py::TestCase::test_disabled - Skipped: disabled for now",
                   "ERROR test_functions.py::test_broken - Skipped: broken",
                   "FAILED test_functions.py::test_missing_module - Skipped: could not import"):
        assert reason in output, output


def test_run_test_is_refused(tmp_path):
    returncode, output = run_pytest(tmp_path, test_phantom="""
        import unittest

        class TestPhantom(unittest.TestCase):
            def runTest(self):
                pass
        """)
    assert returncode not in (0, 1), output
    assert "test_phantom.py::TestPhantom::runTest" in output, output


def test_there_is_only_one_fake_clock():
    copies = [name for name in sys.modules if name.split('.')[-1] == 'shinken_test']
    assert copies == ['shinken_test']


@pytest.mark.parametrize('number', (1, 2))
def test_logger(number):
    assert (logger.name, logger.level, len(logger.handlers)) == LOGGER_STATE
    assert not logger.pre_log_buffer
    # Like a daemon that starts
    logger.load_obj([], 'poller-1')
    logger.setLevel('DEBUG')
    logger.debug('hello')


class TestFakeClock(ShinkenTest):
    """Whatever the order of these two tests is, each one starts with the date of the day"""

    def setUp(self):
        self.assertLess(abs(time.time() - time_hacker.original_time_time()), 5)

    def move(self):
        start = time.time(), time.time_ns()
        time.sleep(86400)
        self.assertLess(abs(time.time() - start[0] - 86400), 5)
        self.assertLess(abs(time.time_ns() - start[1] - 86400 * 10**9), 5 * 10**9)

    test_one = test_two = move


class TestRealState(unittest.TestCase):

    def check(self):
        self.assertIs(time_hacker.original_time_time, time.time)
        self.assertIs(time_hacker.original_time_sleep, time.sleep)
        self.assertEqual(SIGINT_HANDLER, signal.getsignal(signal.SIGINT))
        # Like the tests that do not clean
        time_hacker.set_my_time()
        signal.signal(signal.SIGINT, lambda number, frame: None)

    test_one = test_two = check
