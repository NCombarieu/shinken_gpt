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

"""Receiver with direct_routing=1: no command is lost, whatever its target is."""

from unittest import mock

from shinken_test import *
from shinken.daemons.schedulerdaemon import IForArbiter
from shinken.http_client import (HTTPException, HTTPNobodyThere, HTTPNotReady,
                                 HTTPSecretRefused)

COMMANDS = ExternalCommandManager.commands


class FakeCon:
    """A connection to the real interface of a scheduler"""

    def __init__(self, error=None):
        self.error = error
        # It takes the commands, but its answer is lost
        self.loses_answers = False
        self.nb_calls = 0
        self.sent = []
        app = mock.Mock(new_conf=None)
        app.sched.run_external_commands = lambda cmds: self.sent.extend(cmds)
        self.interface = IForArbiter(app)

    def post(self, path, args):
        self.nb_calls += 1
        if self.error:
            raise self.error
        self.interface.run_external_commands(**args)
        if self.loses_answers:
            raise HTTPException('timeout')


class TestReceiverDirectRouting(ShinkenTest):

    def setUp(self):
        self.broks = []
        logger.load_obj(self)
        self.receiver = Receiver(None, False, False, False, None)
        self.receiver.direct_routing = True
        self.receiver.pynag_con_init = lambda sched_id: None
        self.clock = 1000
        patcher = mock.patch('time.monotonic', lambda: self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cons = [FakeCon(), FakeCon()]
        for i in (0, 1):
            self.receiver.schedulers[i] = {'external_commands': [], 'con': self.cons[i],
                                           'active': True}
            self.receiver.push_host_names(i, ['host-%d' % i])

    def _push(self, *lines):
        for line in lines:
            self.receiver.add(ExternalCommand(line))
        self.receiver.push_external_commands_to_schedulers()

    def _broks(self):
        return [b.type for b in self.receiver.broks if b.type != 'log']

    def _for_arbiter(self):
        return [cmd.cmd_line for cmd in self.receiver.external_commands]

    def test_every_command_is_routed(self):
        for name, entry in sorted(COMMANDS.items()):
            if entry.get('unsupported'):
                continue
            line = ';'.join(['[1] ' + name] + ['host-1' if arg == 'host' else 'host-1;srv'
                                              if arg == 'service' else '1' for arg in entry['args']])
            self._push(line)
            targets_host = 'host' in entry['args'] or 'service' in entry['args']
            self.assertEqual([line] if targets_host else [], self.cons[1].sent)
            self.assertEqual([] if targets_host else [line], self._for_arbiter())
            self.cons[1].sent = []
            self.receiver.external_commands = []
        self.assertEqual([], self.cons[0].sent)

    def test_routed_commands_are_not_logged(self):
        """A passive check result gave two info lines, with all the pending commands"""
        level = logger.level
        logger.setLevel('INFO')
        self.addCleanup(logger.setLevel, level)
        self.broks = []
        self._push(*['[1] PROCESS_HOST_CHECK_RESULT;host-0;0;OK'] * 10)
        self.assertEqual(10, len(self.cons[0].sent))
        self.assertEqual([], self.broks)

    def test_command_on_an_unknown_host(self):
        """Only a passive check result gives a brok"""
        self.receiver.accept_passive_unknown_check_results = True
        self._push('[1] DISABLE_HOST_CHECK;unknown', '[1] DISABLE_HOST_CHECK;host-0')
        self.assertEqual([], self._broks())
        self.assertEqual(['[1] DISABLE_HOST_CHECK;host-0'], self.cons[0].sent)
        self.assertEqual(['[1] DISABLE_HOST_CHECK;unknown'], self._for_arbiter())
        self._push('[1234567890] PROCESS_HOST_CHECK_RESULT;unknown;0;OK')
        self.assertEqual(['unknown_host_check_result'], self._broks())

    def test_host_names_not_received_yet(self):
        """The receiver has just been restarted: the arbiter knows these hosts"""
        line = '[1234567890] PROCESS_HOST_CHECK_RESULT;host-0;0;OK'
        for accept in (True, False):
            self.receiver.accept_passive_unknown_check_results = accept
            self.receiver.host_assoc = {}
            self.receiver.known_scheds = set()
            self.receiver.external_commands = []
            self.receiver.push_host_names(1, ['host-1'])
            self._push(line)
            self.assertEqual([line], self._for_arbiter())
            self.assertEqual([], self._broks())
            self.receiver.push_host_names(0, ['host-0'])
            self._push(line)
            self.assertEqual([line], self.cons[0].sent)
            self.cons[0].sent = []

    def test_hosts_of_a_new_configuration(self):
        self.receiver.push_host_names(0, ['host-1', 'host-2'])
        self.assertEqual({'host-1': 0, 'host-2': 0}, self.receiver.host_assoc)
        self.receiver.push_host_names(1, ['host-3'])
        self.assertEqual({'host-1': 0, 'host-2': 0, 'host-3': 1}, self.receiver.host_assoc)

    def test_scheduler_that_does_not_answer(self):
        """It may have run its commands: they wait for it, the other schedulers have theirs"""
        lines = ['[1] DISABLE_HOST_CHECK;host-%d' % i for i in (0, 1)]
        self.cons[0].error = HTTPException('timeout')
        self._push(*lines)
        self._push('[2] DISABLE_HOST_CHECK;host-0')
        self.assertEqual(lines[1:], self.cons[1].sent)
        # Each try costs some seconds
        self.assertEqual(1, self.cons[0].nb_calls)
        self.cons[0].error = None
        for _ in range(8):
            self.clock += 1
            self._push()
        self.assertEqual([lines[0], '[2] DISABLE_HOST_CHECK;host-0'], self.cons[0].sent)
        self.assertEqual([], self._for_arbiter())

    def test_lost_answer(self):
        """The commands are run once"""
        line = '[1] PROCESS_HOST_CHECK_RESULT;host-0;2;DOWN'
        self.cons[0].loses_answers = True
        self._push(line)
        for _ in range(12):
            self.clock += 1
            self._push()
        self.cons[0].loses_answers = False
        self.clock += 6
        self._push()
        self.assertGreaterEqual(self.cons[0].nb_calls, 3)
        self._push('[2] DISABLE_HOST_CHECK;host-0')
        self.assertEqual([line, '[2] DISABLE_HOST_CHECK;host-0'], self.cons[0].sent)
        self.assertEqual([], self._for_arbiter())

    def test_scheduler_that_did_not_get_the_commands(self):
        """The arbiter takes them at once: maybe another scheduler has the hosts now"""
        lines = ['[1] DISABLE_HOST_CHECK;host-%d' % i for i in (0, 1)]
        for error in (HTTPNobodyThere('refused'), HTTPNotReady('503'), HTTPSecretRefused('401'),
                      RuntimeError('unknown')):
            self.cons[0].error = error
            self.clock += 10
            self.receiver.schedulers[0]['con'] = self.cons[0]
            self._push(*lines)
            self.assertEqual(lines[1:], self.cons[1].sent)
            self.assertEqual(lines[:1], self._for_arbiter())
            # No connection any more
            self._push(lines[0])
            self.assertEqual(lines[:1] * 2, self._for_arbiter())
            self.cons[1].sent = []
            self.receiver.external_commands = []

    def test_commands_that_wait_for_a_scheduler_that_goes_away(self):
        """Another scheduler takes its hosts, or nobody does"""
        lines = ['[%d] DISABLE_HOST_CHECK;host-0' % i for i in range(3)]
        for is_replaced in (True, False):
            self.cons[0].error = HTTPException('timeout')
            for line in lines:
                self._push(line)
            self.assertEqual([], self._for_arbiter())
            # The new configuration resets the state of the scheduler that changed
            if is_replaced:
                spare = FakeCon()
                self.receiver.schedulers[0] = {'external_commands': [], 'con': spare,
                                               'active': True}
                self._push()
                self._push()
                self.assertEqual(lines, spare.sent)
                self.receiver.schedulers[0]['con'] = self.cons[0]
            else:
                del self.receiver.schedulers[0]
                self._push()
                self.assertEqual(lines, self._for_arbiter())

    def test_too_many_waiting_commands(self):
        lines = ['[%d] DISABLE_HOST_CHECK;host-0' % i for i in range(20)]
        self.cons[0].error = HTTPException('timeout')
        self._push(lines[0])
        with mock.patch.object(Receiver, 'MAX_WAITING_COMMANDS', 10):
            self._push(*lines[1:])
        self.cons[0].error = None
        self.clock += 6
        self._push()
        self._push()
        self.assertEqual(lines[:1] + lines[-10:], self.cons[0].sent)


if __name__ == '__main__':
    unittest.main()
