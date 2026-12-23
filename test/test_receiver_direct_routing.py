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

from shinken_test import *
from shinken.http_client import HTTPException

COMMANDS = ExternalCommandManager.commands


class FakeCon:
    def __init__(self, error=None):
        self.error = error
        self.sent = []

    def post(self, path, args):
        if self.error:
            raise self.error
        self.sent.extend(args['cmds'])


class TestReceiverDirectRouting(ShinkenTest):

    def setUp(self):
        self.broks = []
        logger.load_obj(self)
        self.receiver = Receiver(None, False, False, False, None)
        self.receiver.direct_routing = True
        self.receiver.pynag_con_init = lambda sched_id: None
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
        """Its commands are given to the arbiter, the other schedulers have theirs"""
        lines = ['[1] DISABLE_HOST_CHECK;host-%d' % i for i in (0, 1)]
        for error in (HTTPException('timeout'), AttributeError('x'), RuntimeError('unknown')):
            self.cons[0].error = error
            self._push(*lines)
            self.assertEqual(lines[1:], self.cons[1].sent)
            self.assertEqual(lines[:1], self._for_arbiter())
            self.assertEqual([], self.receiver.schedulers[0]['external_commands'])
            self.cons[1].sent = []
            self.receiver.external_commands = []


if __name__ == '__main__':
    unittest.main()
