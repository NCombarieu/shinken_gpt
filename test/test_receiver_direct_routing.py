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

import pickle
from unittest import mock

import bottle
import test_dispatcher_failover
from fake_satellites import FakeSatellitesTest, daemon
from shinken_test import *
from shinken.daemons.schedulerdaemon import IForArbiter
from shinken.http_client import (HTTPException, HTTPNobodyThere, HTTPNotReady,
                                 HTTPSecretRefused)
from shinken.safepickle import SafeUnpickler

COMMANDS = ExternalCommandManager.commands


class FakeCon:
    """A connection to the real interface of a scheduler"""

    def __init__(self, push_flavor):
        self.error = None
        # It takes the commands, but its answer is lost
        self.loses_answers = False
        self.nb_calls = 0
        self.sent = []
        self.app = mock.Mock(new_conf=None)
        self.app.cur_conf.push_flavor = push_flavor
        self.app.sched.run_external_commands = lambda cmds: self.sent.extend(cmds)
        self.interface = IForArbiter(self.app)

    def get(self, path):
        return '1797772940.1'

    def post(self, path, args):
        self.nb_calls += 1
        if self.error:
            raise self.error
        try:
            self.interface.run_external_commands(**args)
        except bottle.HTTPError as exp:
            raise HTTPNotReady(exp.body) from None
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
        self.cons = [FakeCon(10), FakeCon(11)]
        for i in (0, 1):
            self._link(i, self.cons[i])
            self.receiver.push_host_names(i, ['host-%d' % i])

    def _link(self, sched_id, con):
        """The configuration that comes from the arbiter resets the state of the link"""
        self.receiver.schedulers[sched_id] = {
            'external_commands': [], 'con': con, 'active': True,
            'push_flavor': con.app.cur_conf.push_flavor}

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
            self.receiver.known_flavors = {}
            self.receiver.external_commands = []
            self.receiver.push_host_names(1, ['host-1'])
            self._push(line)
            self.assertEqual([line], self._for_arbiter())
            self.assertEqual([], self._broks())
            self.receiver.push_host_names(0, ['host-0'])
            self._push(line)
            self.assertEqual([line], self.cons[0].sent)
            self.cons[0].sent = []

    def test_host_of_a_dead_scheduler(self):
        """No other one can replace it. The arbiter keeps its commands"""
        self.receiver.accept_passive_unknown_check_results = True
        self.receiver.interface.remove_from_conf(0)
        lines = ['[1234567890] PROCESS_HOST_CHECK_RESULT;%s;0;OK' % name
                 for name in ('host-0', 'unknown', 'host-1')]
        self._push(*lines)
        self.assertEqual(lines[:1], self._for_arbiter())
        self.assertEqual(['unknown_host_check_result'], self._broks())
        self.assertEqual(lines[2:], self.cons[1].sent)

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
        """Another scheduler has its id, maybe with other hosts, or nobody does"""
        lines = ['[%d] DISABLE_HOST_CHECK;host-0' % i for i in range(3)]
        self.cons[0].error = HTTPException('timeout')
        for is_replaced in (True, False):
            self._link(0, self.cons[0])
            for line in lines:
                self._push(line)
            self.assertEqual([], self._for_arbiter())
            other = FakeCon(12)
            if is_replaced:
                self._link(0, other)
            else:
                del self.receiver.schedulers[0]
            self._push()
            self.assertEqual(lines, self._for_arbiter())
            self._push()
            self.assertEqual([], other.sent)
            self.receiver.external_commands = []

    def test_scheduler_that_has_another_configuration(self):
        """The arbiter gave it to the scheduler, and did not speak to the receiver yet"""
        lines = ['[%d] DISABLE_HOST_CHECK;host-0' % i for i in range(3)]
        self._push(lines[0])
        # It runs the second one, but we do not know it
        self.cons[0].loses_answers = True
        self._push(lines[1])
        self.cons[0].loses_answers = False
        self.cons[0].app.cur_conf.push_flavor = 20
        self.clock += 6
        self._push(lines[2])
        self._push()
        self.assertEqual(lines[:2], self.cons[0].sent)
        self.assertEqual(lines[2:], self._for_arbiter())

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

    def test_many_commands_at_the_stop(self):
        """The arbiter takes the ones that the scheduler does not take"""
        lines = ['[%d] DISABLE_HOST_CHECK;host-0' % i for i in range(20)]
        self.cons[0].error = HTTPException('timeout')
        self._push(lines[0])
        for line in lines[1:]:
            self.receiver.add(ExternalCommand(line))
        self.receiver.interrupted = True
        with mock.patch.object(Receiver, 'MAX_WAITING_COMMANDS', 10):
            self.receiver.route_last_commands()
        self.assertEqual(lines, self._for_arbiter())

    def test_burst_for_a_scheduler_that_answers(self):
        """The limit is only for the commands that a scheduler does not take"""
        lines = ['[%d] DISABLE_HOST_CHECK;host-0' % i for i in range(50)]
        with mock.patch.object(Receiver, 'MAX_WAITING_COMMANDS', 10):
            self._push(*lines[:20])
            self.assertEqual(lines[:20], self.cons[0].sent)
            # The same behind a batch whose answer did not come
            self.cons[0].loses_answers = True
            self._push(lines[20])
            self.cons[0].loses_answers = False
            self.clock += 6
            self._push(*lines[21:])
        self.assertEqual(lines, self.cons[0].sent)
        self.assertEqual([], self._for_arbiter())


class TestReload(FakeSatellitesTest):
    """The arbiter is restarted with one more scheduler, or one less: the ids and the hosts of the
    others change. After each request of the arbiter to a daemon, a command for each host comes"""

    @staticmethod
    def cluster(**schedulers):
        return (test_dispatcher_failover.TestSchedulersAddedOrRemoved.cluster(**schedulers)
                + daemon('receiver', 'receiver-1', 7773, direct_routing=1))

    def setUp(self):
        self.objects = self.cluster()
        super().setUp()
        self.receiver = Receiver(None, False, False, False, None)
        self.receiver.load_config_file()
        # Scheduler -> its connection, and its hosts
        self.cons, self.hosts = {}, {}
        self.loads_at_once = True
        self.count = 0
        patcher = mock.patch('shinken.satellite.HTTPClient',
                             lambda uri, **options: self.cons[uri.split('/')[2].split(':')[0]])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.connect_daemons()

    def schedulers(self):
        return [link.get_name() for link in self.arbiter_conf.schedulers]

    def connect_daemons(self):
        for name, fake in self.daemons.items():
            fake.answer = lambda path, args, name=name: self.answer(name, path, args)

    def answer(self, name, path, args):
        answered = type(self.daemons[name]).answer(self.daemons[name], path, args)
        if path == 'put_conf' and name in self.schedulers():
            conf = SafeUnpickler.loads(args['conf']['conf'])
            con = self.cons.setdefault(name, FakeCon(0))
            con.app.cur_conf.push_flavor = args['conf']['push_flavor']
            self.hosts[name] = {host.get_name() for host in conf.hosts}
        elif name == 'receiver-1' and path in ('put_conf', 'push_host_names', 'remove_from_conf'):
            getattr(self.receiver.interface, path)(**pickle.loads(pickle.dumps(args)))
        if self.loads_at_once and self.receiver.new_conf:
            self.receiver.setup_new_conf()
        if self.receiver.cur_conf:
            self.check_commands()
        return answered

    def check_commands(self):
        """Return the names of the hosts whose commands go to the arbiter"""
        self.count += 1
        lines = {'[%d] DISABLE_HOST_CHECK;%s' % (self.count, host.get_name())
                 for host in self.arbiter_conf.hosts}
        for line in lines:
            self.receiver.add(ExternalCommand(line))
        self.receiver.push_external_commands_to_schedulers()
        given = [command.cmd_line for command in self.receiver.get_external_commands()]
        for_arbiter = {line.split(';')[1] for line in given}
        for name, con in self.cons.items():
            self.assertEqual(set(), {line.split(';')[1] for line in con.sent} - self.hosts[name],
                             'given to the wrong scheduler ' + name)
            given.extend(con.sent)
            con.sent = []
        self.assertCountEqual(lines, given)
        return for_arbiter

    def test_reload(self):
        for self.loads_at_once in (True, False):
            for schedulers in ({}, {'north': ('n1', 'n2')}, {}, {'south': ('s1', 's2', 's3')},
                               {'north': ('n0', 'n1'), 'south': ('s2',)}, {}):
                with self.subTest(schedulers, loads_at_once=self.loads_at_once):
                    self.reload(self.cluster(**schedulers))
                    self.connect_daemons()
                    self.tick(5)
                    if self.receiver.new_conf:
                        self.receiver.setup_new_conf()
                    # Then the arbiter has nothing more to do
                    self.assertEqual(set(), self.check_commands())


if __name__ == '__main__':
    unittest.main()
