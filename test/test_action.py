#!/usr/bin/env python
# Copyright (C) 2009-2014:
#    Gabes Jean, naparuba@gmail.com
#    Gerhard Lausser, Gerhard.Lausser@consol.de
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

#
# This file is used to test reading and processing of config files
#

from __future__ import print_function
from __future__ import absolute_import
import errno
import os
import pickle
import resource
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from queue import Queue
from unittest import mock

from shinken_test import ShinkenTest, unittest, time_hacker
from shinken.action import Action
from shinken.check import Check
from shinken.log import logger
from shinken.worker import Worker


class TestAction(ShinkenTest):
    def setUp(self):
        self.setup_with_file('etc/shinken_1r_1h_1s.cfg')
        time_hacker.set_real_time()

    def wait_finished(self, a, size=8012):
        # Subprocess tests must use a clock and sleep implementation that the
        # legacy TimeHacker cannot accelerate. Otherwise the 20 second guard
        # can elapse instantly while the child has not been scheduled yet.
        start = time.monotonic()
        while True:
            if a.status == 'launched':
                a.check_finished(size)
                time_hacker.original_time_sleep(0.01)
            if a.status != 'launched':
                return
            if time.monotonic() - start > 20:
                print("COMMAND TIMEOUT AT 20s")
                return

    def test_action(self):
        a = Action()
        a.timeout = 10
        a.env = {}

        if os.name == 'nt':
            a.command = r'libexec\\dummy_command.cmd'
        else:
            a.command = "libexec/dummy_command.sh"
        self.assertEqual(False, a.got_shell_characters())
        a.execute()
        self.assertEqual('launched', a.status)
        self.wait_finished(a)
        self.assertEqual(0, a.exit_status)
        self.assertEqual('done', a.status)
        print(a.output)
        self.assertEqual("Hi, I'm for testing only. Please do not use me directly, really", a.output)
        self.assertEqual("Hip=99% Bob=34mm", a.perf_data)

    def test_echo_environment_variables(self):
        if os.name == 'nt':
            return
        a = Action()
        a.timeout = 10
        a.env = {}
        a.command = "echo $TITI"
        self.assertNotIn('TITI', a.get_local_environnement())
        a.env = {'TITI': 'est en vacance'}
        self.assertIn('TITI', a.get_local_environnement())
        self.assertEqual(a.get_local_environnement()['TITI'], 'est en vacance')
        a.execute()
        self.wait_finished(a)
        self.assertEqual(a.output, 'est en vacance')

    def test_grep_for_environment_variables(self):
        if os.name == 'nt':
            return
        a = Action()
        a.timeout = 10
        a.env = {}
        a.command = "/usr/bin/env | grep TITI"
        self.assertNotIn('TITI', a.get_local_environnement())
        a.env = {'TITI': 'est en vacance'}
        self.assertIn('TITI', a.get_local_environnement())
        self.assertEqual(a.get_local_environnement()['TITI'], 'est en vacance')
        a.execute()
        self.wait_finished(a)
        self.assertEqual(a.output, 'TITI=est en vacance')

    def test_environment_variables(self):
        class ActionWithoutPerfData(Action):
            def get_outputs(self, out, max_len):
                self.output = out

        if os.name == 'nt':
            return
        a = ActionWithoutPerfData()
        a.timeout = 10
        a.command = "/usr/bin/env"
        a.env = {}
        self.assertNotIn('TITI', a.get_local_environnement())
        a.env = {'TITI': 'est en vacance'}
        self.assertEqual(False, a.got_shell_characters())
        self.assertIn('TITI', a.get_local_environnement())
        self.assertEqual(a.get_local_environnement()['TITI'], 'est en vacance')
        a.execute()
        self.assertEqual('launched', a.status)
        self.wait_finished(a, size=20*1024)
        self.assertTrue(any(line == 'TITI=est en vacance' for line in a.output.splitlines()))

    def test_noshell_bang_command(self):
        a = Action()
        a.timeout = 10
        a.command = "libexec/dummy_command_nobang.sh"
        a.env = {}
        if os.name == 'nt':
            return
        self.assertEqual(False, a.got_shell_characters())
        with mock.patch('shinken.action.logger') as logger:
            a.execute()
        logger.error.assert_not_called()
        self.assertEqual('launched', a.status)
        self.wait_finished(a)
        self.assertEqual(0, a.exit_status)
        self.assertEqual('done', a.status)

    def test_got_shell_characters(self):
        a = Action()
        a.timeout = 10
        a.command = "libexec/dummy_command_nobang.sh && echo finished ok"
        a.env = {}
        if os.name == 'nt':
            return
        self.assertEqual(True, a.got_shell_characters())
        a.execute()
        self.assertEqual('launched', a.status)
        self.wait_finished(a)
        self.assertEqual(0, a.exit_status)
        self.assertEqual('done', a.status)

    def test_got_pipe_shell_characters(self):
        a = Action()
        a.timeout = 10
        a.command = "libexec/dummy_command_nobang.sh | grep 'Please do not use me directly'"
        a.env = {}
        if os.name == 'nt':
            return
        self.assertEqual(True, a.got_shell_characters())
        a.execute()
        self.assertEqual('launched', a.status)
        self.wait_finished(a)
        self.assertEqual(0, a.exit_status)
        self.assertEqual('done', a.status)

    def test_got_unclosed_quote(self):
        a = Action()
        a.timeout = 10
        a.command = "libexec/dummy_command_nobang.sh -a 'wwwwzzzzeeee"
        a.env = {}
        if os.name == 'nt':
            return
        a.execute()
        self.wait_finished(a)
        self.assertEqual('done', a.status)
        self.assertEqual('Not a valid shell command: No closing quotation', a.output)
        self.assertEqual(3, a.exit_status)

    def test_huge_output(self):
        if os.name == 'nt':
            return
        a = Action()
        a.timeout = 5
        a.env = {}
        a.command = "%s -u -c 'print(\"A\"*100000)'" % shlex.quote(sys.executable)
        a.execute()
        self.assertEqual('launched', a.status)
        self.wait_finished(a, 10000000000)
        self.assertEqual(
            "A" * 100000,
            a.output,
            "status=%r exit_status=%r output_len=%d command=%r" % (
                a.status, getattr(a, 'exit_status', None), len(a.output), a.command),
        )
        self.assertEqual(0, a.exit_status)
        self.assertEqual('done', a.status)
        self.assertEqual("", a.perf_data)

    def test_execve_fail_with_utf8(self):
        if os.name == 'nt':
            return
        a = Action()
        a.timeout = 10
        a.env = {}
        a.command = u"/bin/echo Wiadomo\u015b\u0107"
        a.execute()
        self.wait_finished(a)
        self.assertEqual(a.output, u"Wiadomo\u015b\u0107")

    def test_non_zero_exit_status_empty_output_but_non_empty_stderr(self):
        a = Action()
        a.command = "echo hooo >&2 ; exit 1"
        a.timeout = 10
        a.env = {}
        a.execute()
        self.wait_finished(a)
        self.assertEqual(a.output, "hooo")


def raise_(exception):
    raise exception


@unittest.skipIf(os.name == 'nt', 'POSIX only')
class TestActionCollection(unittest.TestCase):
    """The output of a command is read without ever blocking the worker."""

    def setUp(self):
        time_hacker.set_real_time()

    def run_command(self, command, timeout=10, size=8192):
        a = Action()
        a.timeout = timeout
        a.env = {}
        a.command = command
        # Longest time spent in one call: the worker runs nothing else meanwhile
        self.longest_call = 0
        self.start = time.monotonic()
        a.execute()
        while a.status == 'launched' and time.monotonic() - self.start < 30:
            before = time.monotonic()
            a.check_finished(size)
            self.longest_call = max(self.longest_call, time.monotonic() - before)
            time_hacker.original_time_sleep(a.wait_time)
        self.duration = time.monotonic() - self.start
        return a

    def python(self, code):
        return '%s -c %s' % (shlex.quote(sys.executable), shlex.quote(code))

    def test_background_child_keeping_the_pipes(self):
        threads = threading.active_count()
        fds = len(os.listdir('/proc/self/fd'))
        # The child of the command inherits its stdout and lives much longer
        a = self.run_command("sh -c 'sleep 8 & echo OK started'")
        self.assertEqual('done', a.status)
        self.assertEqual(0, a.exit_status)
        self.assertEqual('OK started', a.output)
        self.assertLess(self.duration, 3)
        self.assertLess(self.longest_call, 1)
        self.assertEqual(threads, threading.active_count())
        self.assertEqual(fds, len(os.listdir('/proc/self/fd')))

    def test_last_lines_written_by_a_child_after_the_end(self):
        """The usual way to write a log in bash: the tee ends after the script"""
        with tempfile.TemporaryDirectory() as directory:
            script = os.path.join(directory, 'check.sh')
            with open(script, 'w') as fd:
                fd.write('exec > >(sleep 0.05; tee -a %s/log) 2>&1\n'
                         'echo "OK - all good | a=1"\necho details\nexit 1\n' % directory)
            a = self.run_command('bash %s' % script)
        self.assertEqual(('done', 1), (a.status, a.exit_status))
        self.assertEqual(('OK - all good', 'a=1', 'details'),
                         (a.output, a.perf_data, a.long_output.strip()))
        # No time is lost once everything is read. The child is not in the execution time
        self.assertLess(self.duration, 0.9)
        self.assertLess(a.execution_time, self.duration - 0.03)

    def test_timeout_with_a_child_out_of_the_process_group(self):
        a = self.run_command('setsid sleep 8 & echo partial; sleep 30', timeout=1)
        self.assertEqual('timeout', a.status)
        self.assertEqual(3, a.exit_status)
        self.assertEqual('partial', a.output)
        self.assertLess(self.duration, 4)
        self.assertLess(self.longest_call, 1.5)

    def test_output_bigger_than_the_pipes_is_complete(self):
        code = ("import sys\n"
                "for i in range(3000):\n"
                "    sys.stdout.write('out %06d %s\\n' % (i, 'x' * 100))\n"
                "    sys.stderr.write('err %06d %s\\n' % (i, 'x' * 100))\n")
        a = self.run_command(self.python(code), size=10 ** 6)
        self.assertEqual('done', a.status)
        lines = [a.output] + a.long_output.splitlines()
        self.assertEqual(['out %06d %s' % (i, 'x' * 100) for i in range(3000)], lines)

    def test_command_with_a_huge_output_is_not_slowed_down(self):
        a = self.run_command("echo OK; head -c 20000000 /dev/zero | tr '\\0' x; echo end >&2")
        self.assertEqual(('done', 'OK'), (a.status, a.output))
        self.assertIn('output truncated', a.long_output)
        self.assertLess(self.duration, 5)

    def test_output_encodings(self):
        # Written in octal by printf: UTF-8, latin-1, cp1252 quote, both in one output
        for written, expected in ((r'caf\303\251 25\302\260C | t=1', 'caf\xe9 25\xb0C'),
                                  (r'caf\351 25\260C | t=1', 'caf\xe9 25\xb0C'),
                                  (r'd\222arr\352t\351 | t=1', 'd\u2019arr\xeat\xe9'),
                                  (r'caf\303\251 caf\351 | t=1', 'caf\xe9 caf\xe9')):
            a = self.run_command("printf '%s'" % written)
            self.assertEqual(expected, a.output)
            self.assertEqual('t=1', a.perf_data)

    def test_utf8_character_split_between_two_reads(self):
        a = self.run_command(r"printf 'caf\303'; sleep 0.5; printf '\251 OK | t=1'")
        self.assertEqual('caf\xe9 OK', a.output)
        self.assertEqual('t=1', a.perf_data)

    def test_commands_that_cannot_be_launched(self):
        # (command, environment): empty, NUL byte, character that cannot be encoded
        for command, env in (('', {}), ('  ', {}),
                             ('/bin/echo a\0b', {}), ('echo a\0b | cat', {}),
                             ('/bin/echo a\ud800', {}), ('echo a\ud800 | cat', {}),
                             ('/bin/echo ok', {'NAGIOS_X': 'a\0b'}),
                             ('/bin/echo ok', {'NAGIOS_X': '\ud800'})):
            a = Action()
            a.timeout, a.env, a.command = 10, env, command
            self.assertIsNone(a.execute())
            self.assertEqual('done', a.status, repr(command))
            self.assertEqual(3, a.exit_status)
            self.assertNotEqual('', a.output)
            self.assertFalse(hasattr(a, 'process'))

    def test_timeout_of_a_command_of_another_user(self):
        # killpg() is refused when a sudo or setuid plugin changed of user
        with mock.patch('shinken.action.os.killpg', side_effect=PermissionError(1, 'refused')):
            a = self.run_command('sleep 3', timeout=0.5)
        self.assertEqual('timeout', a.status)
        self.assertEqual(3, a.exit_status)
        self.assertLess(self.longest_call, 0.5)

    def test_bad_action_does_not_stop_the_worker(self):
        class BrokenAction(Action):
            def get_outputs(self, out, max_plugins_output_length):
                raise RuntimeError('broken')

        w = Worker(1, Queue(), Queue(), 10)
        w.i_am_dying = False
        w.checks = []
        for command, cls, env in (('/bin/echo a\0b', Action, {}), ('/bin/echo x', BrokenAction, {}),
                                  ('/bin/echo x', Action, {'NAGIOS_X': 3}),
                                  ('/bin/echo OK', Action, {})):
            a = cls()
            a.timeout, a.env, a.command, a.status = 10, env, command, 'queue'
            w.checks.append(a)
        actions = list(w.checks)
        w.launch_new_checks()
        deadline = time.monotonic() + 10
        while w.checks and time.monotonic() < deadline:
            w.manage_finished_checks()
        self.assertEqual(['done'] * 4, [a.status for a in actions])
        self.assertEqual([3, 3, 3, 0], [a.exit_status for a in actions])
        self.assertEqual('OK', actions[3].output)
        self.assertEqual('Internal error: broken', actions[1].output)
        self.assertEqual(4, w.returns_queue.qsize())

    def test_lack_of_resources_is_not_a_result(self):
        """The first tries fail: no more descriptors, processes or memory"""
        popen = subprocess.Popen
        for error in (errno.EMFILE, errno.ENFILE, errno.EAGAIN, errno.ENOMEM):
            w = Worker(1, Queue(), Queue(), 10)
            w.checks = []
            for output in ('first', 'second'):
                a = Action()
                a.timeout, a.env, a.command, a.status = 10, {}, '/bin/echo ' + output, 'queue'
                w.checks.append(a)
            actions = list(w.checks)
            failures = [OSError(error, os.strerror(error))] * 2
            with mock.patch('shinken.action.subprocess.Popen',
                            side_effect=lambda *args, **kwargs: popen(*args, **kwargs)
                            if not failures else raise_(failures.pop())):
                start = time.monotonic()
                while w.checks and time.monotonic() < start + 10:
                    w.launch_new_checks()
                    w.manage_finished_checks()
            # Not a try at each turn
            self.assertGreater(time.monotonic() - start, 1)
            self.assertEqual([('done', 0, 'first'), ('done', 0, 'second')],
                             [(a.status, a.exit_status, a.output) for a in actions])
            self.assertFalse(w.i_am_dying)
            self.assertEqual(2, w.returns_queue.qsize())

    def test_lack_of_resources_for_too_long(self):
        w = Worker(1, Queue(), Queue(), 10)
        w.checks = []
        for _ in range(3):
            a = Action()
            a.timeout, a.env, a.command, a.status = 10, {}, '/bin/echo OK', 'queue'
            w.checks.append(a)
        actions = list(w.checks)
        with mock.patch('shinken.action.subprocess.Popen',
                        side_effect=OSError(errno.EMFILE, 'Too many open files')):
            w.launch_new_checks()
            w.manage_finished_checks()
            self.assertEqual(3, len(w.checks))
            now = time.monotonic()
            with mock.patch('time.monotonic', return_value=now + 31), \
                    self.assertLogs(logger, 'ERROR') as logs:
                w.launch_new_checks()
        self.assertTrue(w.i_am_dying)
        self.assertEqual(1, len(logs.output))
        # UNKNOWN: this tells nothing about the services
        self.assertEqual([('done', 3, '[Errno 24] Too many open files')] * 3,
                         [(a.status, a.exit_status, a.output) for a in actions])

    def test_environment_of_the_daemon_is_not_sent_back(self):
        with mock.patch.dict(os.environ, {'POLLER_SECRET_TOKEN': 'do-not-send-me'}):
            for command in ('/bin/sh -c "echo $POLLER_SECRET_TOKEN | wc -c"', '/missing/plugin'):
                c = Check('scheduled', command, None, 0)
                c.env = {'NAGIOS_X': 'x'}
                c.execute()
                while c.status == 'launched':
                    c.check_finished(8192)
                    time_hacker.original_time_sleep(0.01)
                self.assertEqual('done', c.status)
                sent = pickle.dumps(c)
                self.assertNotIn(b'do-not-send-me', sent)
                self.assertNotIn(b'POLLER_SECRET_TOKEN', sent.replace(command.encode(), b''))

    def test_endless_output_is_bounded(self):
        before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        a = self.run_command("sh -c 'echo first line; yes'", timeout=2)
        grown = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before
        self.assertEqual('timeout', a.status)
        self.assertLess(self.duration, 5)
        self.assertLess(self.longest_call, 1.5)
        self.assertLess(grown, 50 * 1024, 'memory grown by %d KB' % grown)
        self.assertEqual('first line', a.output)
        note = a.long_output.splitlines()[-1]
        self.assertIn('output truncated', note)
        self.assertLess(len(a.long_output), 8192 + 100)
        # Nothing heavy is left on the object that goes back to the scheduler
        for attribute, value in a.__dict__.items():
            if isinstance(value, (str, bytes, bytearray)):
                self.assertLess(len(value), 8192 + 100, attribute)


if __name__ == '__main__':
    unittest.main()
