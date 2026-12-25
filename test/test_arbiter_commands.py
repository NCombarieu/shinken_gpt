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

"""The external commands reach the scheduler, even if it dies: once, and in order."""

import itertools
import multiprocessing
import os
import shutil
import signal
import tempfile
import threading
import time
import unittest
from queue import Empty, Queue
from unittest import mock

import bottle
from fake_satellites import TIMEOUT, FakeDaemon, FakeSatellitesTest
from shinken_test import time_hacker

from shinken.daemons.arbiterdaemon import Arbiter
from shinken.daemons.schedulerdaemon import Shinken
from shinken.external_command import ExternalCommand, ExternalCommandManager
from shinken.http_client import HTTPAbandoned

REAL_CLOCK = time.monotonic


class FakeScheduler(FakeDaemon):
    """The commands go through the real interface of the scheduler."""

    def __init__(self, name):
        super().__init__(name)
        self.applied = []
        app = mock.Mock(new_conf=None)
        app.sched.run_external_commands = self.applied.extend
        self.interface = Shinken(None, False, False, False, None, None).interface
        self.interface.app = app
        # It runs the commands but its answer is lost
        self.loses_answers = False

    def answer(self, path, args):
        if path != 'run_external_commands' or self.error:
            return super().answer(path, args)
        self.calls.append(path)
        # None: no configuration
        self.interface.app.cur_conf = self.managed or None
        self.interface.run_external_commands(**args)
        if self.loses_answers:
            raise TIMEOUT


class TestCommandsOfTheArbiter(FakeSatellitesTest):

    def setUp(self):
        super().setUp()
        self.master = self.daemons['scheduler-master'] = FakeScheduler('scheduler-master')
        self.spare = self.daemons['scheduler-spare'] = FakeScheduler('scheduler-spare')
        self.arbiter = Arbiter([''], False, False, False, False, None)
        self.log.load_obj(self.sched)
        self.arbiter.conf = self.arbiter_conf
        self.arbiter.external_command = ExternalCommandManager(self.arbiter_conf, 'dispatcher')
        self.arbiter.external_command.load_arbiter(self.arbiter)
        self.arbiter.accept_passive_unknown_check_results = False
        self.nb_commands = 0
        self.tick()

    def turn(self):
        super().turn()
        self.arbiter.get_broks_from_satellitelinks()
        self.arbiter.push_broks_to_broker()
        self.arbiter.get_external_commands_from_satellites()
        self.arbiter.push_external_commands_to_schedulers()

    def command(self, line='DISABLE_HOST_CHECK;host-1'):
        self.nb_commands += 1
        line = '[%d] %s' % (self.nb_commands, line)
        self.arbiter.add(ExternalCommand(line))
        return line

    def test_nominal(self):
        lines = [self.command(), self.command('DISABLE_NOTIFICATIONS')]
        self.tick(3)
        self.assertEqual(lines, self.master.applied)
        # It has no configuration to apply the global command to
        self.assertEqual(0, self.spare.count('run_external_commands'))

    def test_unknown_host(self):
        """Each command was called a passive check result"""
        for line in ('SCHEDULE_FORCED_SVC_CHECK;other;web;1', 'DEL_ALL_HOST_COMMENTS;other',
                     'PROCESS_SERVICE_CHECK_RESULT;other;web;2;It is down'):
            self.clear_logs()
            self.command(line)
            self.tick()
            self.assert_any_log_match("WARNING.*A command was received for host 'other', but the "
                                      "host could not be found! It was %s$" % line.split(';')[0])
        self.assertEqual([], self.master.applied)

    def test_scheduler_that_does_not_answer_for_a_while(self):
        lines = [self.command()]
        self.master.error = TIMEOUT
        self.tick()
        lines += [self.command(), self.command('DISABLE_NOTIFICATIONS')]
        self.tick(2)
        self.assertEqual([], self.master.applied)
        self.master.error = None
        self.tick(20)
        self.assertEqual(lines, self.master.applied)
        self.assertEqual([], self.link('scheduler-master').external_commands)

    def test_lost_answer(self):
        """The scheduler was busy, it ran the commands after our timeout"""
        lines = [self.command()]
        self.master.loses_answers = True
        self.tick(20)
        self.assertLess(1, self.master.count('run_external_commands'))
        self.master.loses_answers = False
        lines.append(self.command())
        self.tick(20)
        self.assertEqual(lines, self.master.applied)

    def test_failover(self):
        """The commands follow the configuration to the spare"""
        self.kill('scheduler-master')
        lines = [self.command()]
        self.tick()
        lines.append(self.command('DISABLE_NOTIFICATIONS'))
        self.tick(70)
        self.assertEqual('scheduler-spare', self.manager())
        self.assertEqual(lines, self.spare.applied)
        self.start('scheduler-master')
        self.tick(70)
        self.assertEqual([], self.master.applied)

    def test_no_scheduler_at_all(self):
        self.kill('scheduler-master')
        self.kill('scheduler-spare')
        self.tick(70)
        self.assertIsNone(self.manager())
        lines = [self.command(), self.command('DISABLE_NOTIFICATIONS')]
        self.tick(5)
        self.start('scheduler-spare')
        self.tick(70)
        self.assertEqual(lines, self.spare.applied)

    def test_scheduler_without_its_configuration(self):
        """Commands applied now would be lost"""
        app = self.master.interface.app
        for app.cur_conf, app.new_conf in ((None, None), ({}, {'conf': b''})):
            with self.assertRaises(bottle.HTTPError) as error:
                self.master.interface.run_external_commands(['x'], 'batch-1')
            self.assertEqual(503, error.exception.status_code)
        app.cur_conf, app.new_conf = {}, None
        for _ in range(2):
            # The batch is optional
            self.master.interface.run_external_commands(['receiver'])
            self.master.interface.run_external_commands(['x'], 'batch-1')
        self.assertEqual(['receiver', 'x', 'receiver'], self.master.applied)

    def test_bounded_queue(self):
        self.kill('scheduler-master')
        self.kill('scheduler-spare')
        self.tick(70)
        with mock.patch.object(Arbiter, 'MAX_WAITING_COMMANDS', 10), \
                mock.patch('shinken.misc.common.logger') as log, \
                mock.patch('shinken.misc.common._full_queues.last_times', {}):
            lines = [self.command() for _ in range(10)]
            self.tick()
            log.warning.assert_not_called()
            for _ in range(5):
                lines.append(self.command())
                self.tick()
            self.assertEqual(1, log.warning.call_count)
            self.start('scheduler-spare')
            self.tick(70)
        self.assertEqual(lines[-10:], self.spare.applied)

    def stop(self):
        """SIGTERM comes during the turn. Return the seconds used by the end of the arbiter"""
        for scheduler in (self.master, self.spare):
            def answer(path, args, real=scheduler.answer):
                if self.arbiter.must_abandon_requests():
                    time_hacker.time_warp(1)
                    raise HTTPAbandoned()
                return real(path, args)
            scheduler.answer = answer
        self.arbiter.interrupted = True
        self.turn()
        self.assertEqual([], self.master.applied)
        self.clear_logs()
        start = time.time()
        self.arbiter.send_last_commands()
        return time.time() - start

    def test_reload_of_the_arbiter(self):
        """The commands of its last turn, and the ones that its modules have just read, until
        they stop: they went on after our last look at their queues"""
        lines = [self.command()]
        lines += ['[%d] DISABLE_HOST_CHECK;host-2' % n for n in (2, 3)]
        queue, module = Queue(), mock.Mock(is_external=True)
        module.process.is_alive.side_effect = [True, False]
        module.process.join = lambda timeout: queue.put(ExternalCommand(lines[2]))
        self.arbiter.modules_manager = mock.Mock(
            get_external_from_queues=lambda: [queue], instances=[module])
        queue.put(ExternalCommand(lines[1]))
        self.stop()
        self.assertEqual(lines, self.master.applied)
        self.assert_no_log_match('lost')

    def test_reload_with_many_commands(self):
        """They waited behind the batch of the last turn, and the oldest ones were dropped"""
        lines = [self.command()]
        lines += ['[%d] DISABLE_HOST_CHECK;host-2' % n for n in range(2, 30)]
        queue = Queue()
        self.arbiter.modules_manager = mock.Mock(get_external_from_queues=lambda: [queue],
                                                 instances=[])
        for line in lines[1:]:
            queue.put(ExternalCommand(line))
        with mock.patch.object(Arbiter, 'MAX_WAITING_COMMANDS', 10):
            self.arbiter.terminate_modules = lambda: None
            self.stop()
        self.assertEqual(lines, self.master.applied)

    def test_second_try_at_a_reload(self):
        lines = [self.command()]
        self.master.loses_answers = True
        self.arbiter.modules_manager = mock.Mock(get_external_from_queues=lambda: [],
                                                 instances=[])
        self.arbiter.push_external_commands_to_schedulers()
        self.arbiter.interrupted = True
        lines += [self.command() for _ in range(20)]
        with mock.patch.object(Arbiter, 'MAX_WAITING_COMMANDS', 10):
            self.arbiter.push_external_commands_to_schedulers()
            self.master.loses_answers = False
            self.arbiter.push_external_commands_to_schedulers()
        self.assertEqual(lines, self.master.applied)

    def test_stop_during_an_endless_burst(self):
        """A script wrote without a pause: we never looked at the signal, and systemd killed us
        with all the commands"""
        def commands():
            for n in itertools.count():
                if n == 5:
                    self.arbiter.interrupted = True
                yield ExternalCommand('[%d] DISABLE_HOST_CHECK;host-2' % n)
                if n > 100:
                    raise AssertionError('no end')
        endless = commands()
        queue = mock.Mock(get=lambda block: next(endless))
        self.arbiter.modules_manager = mock.Mock(get_external_from_queues=lambda: [queue])
        self.arbiter.get_objects_from_from_queues()
        self.assertEqual(6, len(self.arbiter.external_commands))
        # The module has stopped: read all the rest
        queue.get = mock.Mock(side_effect=[ExternalCommand('[7] X'), ExternalCommand('[8] X'),
                                           Empty()])
        self.arbiter.get_objects_from_from_queues()
        self.assertEqual(8, len(self.arbiter.external_commands))

    def test_reload_during_a_burst(self):
        """The module cannot end while its queue holds more than the system pipe: it was killed,
        with the rest of the commands"""
        def write_commands(queue):
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            for n in range(5000):
                queue.put(ExternalCommand('[%d] DISABLE_HOST_CHECK;host-2' % n))

        queue = multiprocessing.Queue()
        process = multiprocessing.get_context('fork').Process(target=write_commands, args=(queue,))
        process.start()
        self.addCleanup(process.kill)
        self.arbiter.modules_manager = mock.Mock(
            get_external_from_queues=lambda: [queue],
            instances=[mock.Mock(is_external=True, process=process)])
        # A real process does not follow the clock of these tests
        with mock.patch('time.monotonic', REAL_CLOCK):
            self.arbiter.terminate_modules()
        self.assertFalse(process.is_alive())
        self.arbiter.get_objects_from_from_queues()
        self.assertEqual(5000, len(self.arbiter.external_commands))

    def test_one_request_for_a_burst_that_the_stop_cuts(self):
        """The first one was abandoned at once. A busy scheduler answered it too late for the
        second one, that was lost"""
        lines = ['[%d] DISABLE_HOST_CHECK;host-2' % n for n in range(9)]

        def commands():
            for (n, line) in enumerate(lines):
                self.arbiter.interrupted = n >= 4
                yield ExternalCommand(line)
            while True:
                yield None
        burst = commands()

        def get(block):
            command = next(burst)
            if command is None:
                raise Empty()
            return command
        self.arbiter.me = self.link('arbiter-master')
        self.arbiter.arb_name = 'arbiter-master'
        self.arbiter.modules_manager = mock.Mock(
            get_external_from_queues=lambda: [mock.Mock(get=get)], instances=[])
        with mock.patch.object(self.arbiter, 'handleRequests', lambda *args: (0, [], 0)):
            self.arbiter.run()
        self.assertEqual(lines, self.master.applied)
        self.assertEqual(1, self.master.count('run_external_commands'))

    def test_modules_of_a_spare_that_gives_the_lead(self):
        """It goes on, and so do they"""
        module = mock.Mock(is_external=True)
        self.arbiter.modules_manager = mock.Mock(
            get_external_from_queues=lambda: [], instances=[module])
        self.arbiter.send_last_commands()
        module.process.terminate.assert_not_called()

    def test_stop_with_a_frozen_scheduler(self):
        self.command()
        self.arbiter.modules_manager = mock.Mock(get_external_from_queues=lambda: [],
                                                 instances=[])
        self.master.error = TIMEOUT
        self.assertLessEqual(self.stop(), 6)
        # It runs them when it wakes up, if it received them
        self.assert_any_log_match('WARNING.* 1 external commands are maybe lost')
        self.assert_no_log_match('are lost')

    def test_main_loop_during_a_reload(self):
        """The arbiter goes on working while the command checks the configuration"""
        arbiter = self.arbiter
        arbiter.me, arbiter.arb_name = self.link('arbiter-master'), 'arbiter-master'
        arbiter.modules_manager = mock.Mock(get_external_from_queues=lambda: [], instances=[])
        arbiter_spare = self.daemons['arbiter-spare']
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        end = os.path.join(folder, 'end')
        reload_command = mock.Mock(command_line="while [ ! -e '%s' ]; do sleep 0.1; done; "
                                                "echo valid; exit 1" % end)
        line = self.command('DISABLE_HOST_CHECK;host-2')
        calls = []
        turns = iter(range(200))

        def handle_requests(timeout, socks):
            turn = next(turns)
            time_hacker.time_warp(1)
            manager = arbiter.external_command
            if turn == 1:
                manager.commands = mock.Mock(find_by_name=lambda name: reload_command)
                self.command('RELOAD_CONFIG')
            elif turn == 8:
                calls.append(arbiter_spare.count('do_not_run'))
                self.assertIsNotNone(manager.admin_command)
                open(end, 'w').close()
            elif turn > 8:
                threading.Event().wait(0.1)
                arbiter.interrupted = manager.admin_command is None
            return 0, [], 0
        before = arbiter_spare.count('do_not_run')
        with mock.patch.object(arbiter, 'handleRequests', handle_requests):
            arbiter.run()
        self.assertGreaterEqual(calls[0] - before, 7)
        self.assertEqual([line], self.master.applied)
        self.assert_any_log_match("ERROR.*'reload-shinken' command failed.*valid")

    def test_the_reload_command_stops_the_arbiter(self):
        """Its message is in the log, although it ends after the signal"""
        arbiter = self.arbiter
        arbiter.me, arbiter.arb_name = self.link('arbiter-master'), 'arbiter-master'
        arbiter.modules_manager = mock.Mock(get_external_from_queues=lambda: [], instances=[])
        command = mock.Mock(command_line="sleep 0.4; echo end $((1 + 1))")
        turns = iter(range(200))

        def handle_requests(timeout, socks):
            time_hacker.time_warp(1)
            if next(turns) == 1:
                arbiter.external_command.commands = mock.Mock(find_by_name=lambda name: command)
                self.command('RELOAD_CONFIG')
            else:
                arbiter.interrupted = arbiter.external_command.admin_command is not None
            return 0, [], 0
        with mock.patch.object(arbiter, 'handleRequests', handle_requests), \
                mock.patch('time.sleep', threading.Event().wait):
            arbiter.run()
        self.assert_any_log_match("end 2")

    def test_end_of_the_lead(self):
        """A spare arbiter must not run them when it takes the lead again, days later"""
        self.master.error = self.spare.error = TIMEOUT
        self.command()
        self.tick()
        self.command()
        self.arbiter.push_external_commands_to_schedulers()
        self.clear_logs()
        self.arbiter.forget_waiting_commands()
        self.assert_any_log_match('WARNING.* 1 external commands are lost')
        self.assert_any_log_match('WARNING.* 1 external commands are maybe lost')
        self.master.error = self.spare.error = None
        self.tick(20)
        self.assertEqual([], self.master.applied + self.spare.applied)
        self.clear_logs()
        self.arbiter.forget_waiting_commands()
        self.assert_no_log_match('lost')

    def test_a_daemon_that_does_not_answer_does_not_block_the_loop(self):
        """Its port is open, but each request to it costs 3 seconds"""
        self.tick(60)
        for name, daemon in self.daemons.items():
            daemon.error = TIMEOUT
            nb_calls = len(daemon.calls)
            longest = 0
            for _ in range(10):
                self.command()
                longest = max(longest, self.tick(60))
            with self.subTest(name):
                self.assertLessEqual(longest, 6)
                self.assertLessEqual((len(daemon.calls) - nb_calls) * 3, 200)
            daemon.error = None
            self.tick(120)
        self.assertEqual(self.nb_commands, len(set(self.master.applied + self.spare.applied)))

    def test_nobody_answers(self):
        self.tick(60)
        for daemon in self.daemons.values():
            daemon.error = TIMEOUT
        self.assertLessEqual(self.tick(600), 15)
        nb_calls = sum(len(daemon.calls) for daemon in self.daemons.values())
        self.tick(600)
        nb_calls = sum(len(daemon.calls) for daemon in self.daemons.values()) - nb_calls
        self.assertLess(nb_calls * 3, 300)


if __name__ == '__main__':
    unittest.main()
