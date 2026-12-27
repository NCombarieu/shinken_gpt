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

"""An external command never stops a daemon nor loses the other ones of its batch."""

import shutil
import tempfile
from unittest import mock

from shinken_test import *

COMMANDS = ExternalCommandManager.commands

# These ones run an administrator command
ADMIN_COMMANDS = ('RESTART_PROGRAM', 'RESTART_PROCESS', 'RELOAD_CONFIG')

# A valid value for the arguments that name an object
OBJECTS = {
    'host': ('test_host_0',), 'service': ('test_host_0', 'test_ok_0'),
    'contact': ('test_contact',), 'time_period': ('24x7',), 'command': ('check_service',),
    'host_group': ('hostgroup_01',), 'service_group': ('servicegroup_01',),
    'contact_group': ('test_contact',),
}

BAD_VALUES = ('', 'abc', 'inf', 'nan', '1e400', '-1', '0', '253402300799', '9' * 30, 'é\\;|`')

MALFORMED = (
    '', ';', '[', '[]', 'garbage', '[inf] X', '[nan] X', '[1e400] X', '[] X', '[abc] X',
    '[99999999999999999999] DISABLE_NOTIFICATIONS', '[1] ', '[1] UNKNOWN', '[1] UNKNOWN;a',
    '[1] DISABLE_NOTIFICATIONS X',
    '[1] SCHEDULE_FORCED_HOST_CHECK;test_host_0;abc',
    '[1] SCHEDULE_FORCED_HOST_CHECK;test_host_0;1e400',
    '[1] SCHEDULE_FORCED_HOST_CHECK;test_host_0',
    '[1] SCHEDULE_FORCED_HOST_CHECK;unknown;1',
    '[1] DEL_HOST_DOWNTIME;abc',
    '[1] DEL_HOST_DOWNTIME',
    '[1] SCHEDULE_HOST_DOWNTIME;test_host_0;1;2;1;0;;admin;x',
    '[1] PROCESS_HOST_CHECK_RESULT;test_host_0;abc;output',
    '[1] PROCESS_SERVICE_CHECK_RESULT;test_host_0;test_ok_0;;output',
    '[1] CHANGE_MAX_HOST_CHECK_ATTEMPTS;test_host_0;abc',
    '[1] CHANGE_HOST_MODATTR;test_host_0;abc',
    '[1] CHANGE_CONTACT_MODATTR;test_contact;abc',
    '[1] CHANGE_CONTACT_MODHATTR;test_contact;',
    '[1] CHANGE_CONTACT_MODSATTR;test_contact;nan',
    '[1] ENABLE_HOST_NOTIFICATIONS;unknown',
    '[1] ENABLE_SVC_NOTIFICATIONS;;',
    '[1] ENABLE_SVC_NOTIFICATIONS;test_host_0;unknown',
)


def build(name, value, objects):
    """Build a command line: ``value`` for each argument, or only for the ones
    that are not the name of an object."""
    args = []
    for kind in COMMANDS[name]['args']:
        if kind in OBJECTS:
            args.extend(OBJECTS[kind] if objects else [value] * len(OBJECTS[kind]))
        else:
            args.append(value)
    return ';'.join(['[%d] %s' % (time.time(), name)] + args)


def fuzz(name):
    """Every bad line for a command, always the same ones"""
    lines = ['[%d] %s' % (time.time(), name)]
    for value in BAD_VALUES:
        lines.append(build(name, value, True))
        lines.append(build(name, value, False))
    # Missing arguments
    complete = build(name, '1', True).split(';')
    lines.extend(';'.join(complete[:i]) for i in range(1, len(complete)))
    return lines


class FakeReceiver:
    def __init__(self):
        self.sched = {'external_commands': []}
        self.external_commands = []
        self.broks = []

    def get_sched_from_hname(self, hname):
        return self.sched if hname == 'test_host_0' else None

    def is_unknown_host(self, hname):
        return True

    def add(self, elt):
        assert elt is not None
        self.broks.append(elt)


class TestExternalCommandsRobustness(ShinkenTest):

    def setUp(self):
        super().setUp()
        self.host = self.sched.hosts.find_by_name('test_host_0')
        self.svc = self.sched.services.find_srv_by_name_and_hostname('test_host_0', 'test_ok_0')

    def _main_loop(self):
        """What the main loop of the scheduler does with the changed objects"""
        self.scheduler_loop(2, [[self.host, 0, 'UP'], [self.svc, 2, 'CRITICAL']], verbose=False)
        self.sched.schedule()
        for _, function, _ in self.sched.recurrent_works.values():
            function()
        self.sched.get_retention_data()

    def _assert_next_command_applied(self, run):
        """A valid command that comes after the bad ones is applied"""
        for name, expected in (('DISABLE', False), ('ENABLE', True)):
            run('[%d] %s_HOST_CHECK;test_host_0' % (time.time(), name))
            self.assertIs(expected, self.host.active_checks_enabled)

    def test_admin_command_does_not_block_the_main_loop(self):
        """It checks the whole configuration, this can take minutes"""
        time_hacker.set_real_time()
        self.addCleanup(time_hacker.set_my_time)
        manager = self.sched.external_command
        fifo = os.path.join(tempfile.mkdtemp(), 'end')
        self.addCleanup(shutil.rmtree, os.path.dirname(fifo))
        os.mkfifo(fifo)
        for name, other in (('RESTART_PROGRAM', 'RELOAD_CONFIG'),
                            ('RELOAD_CONFIG', 'RESTART_PROCESS')):
            for code, expected in ((0, r'\d] The end'), (3, "ERROR.*'3' and the text 'The end")):
                self.clear_logs()
                # It ends when we write in the pipe
                command = mock.Mock(command_line='read line < %s; echo $line; exit %d'
                                                 % (fifo, code))
                with mock.patch.object(manager, 'commands', find_by_name=lambda name: command):
                    getattr(manager, name)()
                    self.sched.check_admin_command()
                    self.assert_no_log_match('The end')
                    self.assert_no_log_match('still running')
                    getattr(manager, other)()
                    self.assert_any_log_match('WARNING.*still running')
                with open(fifo, 'w') as pipe:
                    pipe.write('The end\n')
                end = time.time() + 20
                while manager.admin_command is not None and time.time() < end:
                    self.sched.check_admin_command()
                    time.sleep(0.05)
                self.assert_any_log_match(expected)
                self.sched.check_admin_command()
                self.assertEqual(1, len(self.get_log_match('The end')))

    def test_malformed_commands_in_a_batch(self):
        for accept in (False, True):
            self.setUp()  # the same warning is not repeated
            self.sched.conf.accept_passive_unknown_check_results = accept
            for line in MALFORMED:
                self.clear_logs()
                self.host.notifications_enabled = True
                self.sched.run_external_commands(
                    [line, '[%d] DISABLE_HOST_NOTIFICATIONS;test_host_0' % time.time()])
                self.assertFalse(self.host.notifications_enabled, line)
                self.assert_no_log_match('failed, it is ignored')
                # One clear line that shows the command
                warnings = self.get_log_match('WARNING')
                self.assertEqual(1, len(warnings), (line, warnings))
                if not line.endswith((';1', ';unknown', ';;')) and 'NOTIFICATIONS;unk' not in line:
                    self.assertIn(line.strip(), warnings[0])

    def test_unknown_objects_do_not_fill_the_log(self):
        """A script goes on sending the results of an object that was removed"""
        host = 'PROCESS_HOST_CHECK_RESULT;gone;0;OK'
        lines = (host, 'PROCESS_SERVICE_CHECK_RESULT;gone;web;0;OK',
                 'PROCESS_SERVICE_CHECK_RESULT;test_host_0;gone;0;OK',
                 'DEL_ALL_HOST_COMMENTS;gone', 'PROCESS_HOST_CHECK_RESULT;other;0;OK')
        arbiter = mock.Mock(accept_passive_unknown_check_results=False)
        dispatcher = ExternalCommandManager(self.conf, 'dispatcher')
        dispatcher.load_arbiter(arbiter)
        for manager in self.sched.external_command, dispatcher:
            def warnings(count, *commands):
                self.clear_logs()
                for command in commands * count:
                    manager.resolve_command(ExternalCommand('[%d] %s' % (time.time(), command)))
                return self.get_log_match('could not be found')

            # The scheduler looks for the service too, the arbiter only for the host
            known = 0 if manager is dispatcher else 1
            clock = [10 ** 6]
            with mock.patch('time.monotonic', lambda: clock[0]):
                logged = warnings(3, *lines)
                self.assertEqual(4 + known, len(logged), logged)
                self.assertFalse([line for line in logged if 'others' in line])
                for delay in 1, 3598:
                    clock[0] += delay
                    self.assertEqual([], warnings(1, *lines))
                clock[0] += 1
                logged = warnings(1, *lines)
                self.assertEqual(4 + known, len(logged), logged)
                for line in logged:
                    self.assertIn('(and 4 others since the last warning)', line)
                clock[0] += 3600
                logged, = warnings(1, host)
                self.assertRegex(logged, "host 'gone'.*It was PROCESS_HOST_CHECK_RESULT$")

    def test_failure_in_a_command_is_logged(self):
        def broken(host):
            raise KeyError('bug in the command')

        self.sched.external_command.ENABLE_HOST_CHECK = broken
        self.sched.run_external_commands(
            ['[1] ENABLE_HOST_CHECK;test_host_0', '[1] DISABLE_HOST_NOTIFICATIONS;test_host_0'])
        self.assert_any_log_match("ERROR.*ENABLE_HOST_CHECK;test_host_0' failed")
        self.assert_any_log_match("(?s)ERROR.*failed.*bug in the command")
        self.assertFalse(self.host.notifications_enabled)

    def test_out_of_range_settings_are_refused(self):
        for item, name, cmd in ((self.host, 'test_host_0', 'HOST'),
                                (self.svc, 'test_host_0;test_ok_0', 'SVC')):
            before = (item.max_check_attempts, item.check_interval, item.retry_interval)
            for line in ('CHANGE_MAX_%s_CHECK_ATTEMPTS;%s;0', 'CHANGE_MAX_%s_CHECK_ATTEMPTS;%s;-3',
                         'CHANGE_NORMAL_%s_CHECK_INTERVAL;%s;-1',
                         'CHANGE_RETRY_%s_CHECK_INTERVAL;%s;-5'):
                self.clear_logs()
                self.sched.run_external_command('[1] ' + line % (cmd, name))
                self.assert_any_log_match("WARNING.*%s.*cannot be" % name.replace(';', '.'))
            self.assertEqual(
                before, (item.max_check_attempts, item.check_interval, item.retry_interval))

    def test_fuzz_scheduler(self):
        for name in sorted(COMMANDS):
            if name in ADMIN_COMMANDS:
                continue
            self.sched.conf.accept_passive_unknown_check_results = not \
                self.sched.conf.accept_passive_unknown_check_results
            for line in fuzz(name):
                self.sched.run_external_command(line)
            self.assert_no_log_match('failed, it is ignored')
            self.assert_no_log_match('Traceback')
            self._main_loop()
            self.assert_no_log_match('Traceback')
            self.clear_logs()
            self._assert_next_command_applied(self.sched.run_external_command)

    def _fuzz(self, manager, daemon):
        """Give every bad command to a manager that only dispatches them"""
        lines = list(MALFORMED)
        for name in sorted(COMMANDS):
            if not (manager.mode == 'dispatcher' and COMMANDS[name].get('internal')):
                lines.extend(fuzz(name))
        for i, line in enumerate(lines):
            daemon.accept_passive_unknown_check_results = i % 2 == 0
            manager.resolve_command(ExternalCommand(line))
        self.assert_no_log_match('failed, it is ignored')

    def test_fuzz_arbiter(self):
        sched = list(self.conf.schedulers)[0]
        sched.alive = True
        self.conf.is_assigned = True
        self.conf.assigned_to = sched
        manager = self.external_command_dispatcher
        manager.confs = {0: self.conf}
        self._fuzz(manager, self)
        sched.external_commands = []
        manager.resolve_command(ExternalCommand('[1] DISABLE_HOST_CHECK;test_host_0'))
        self.assertEqual(['[1] DISABLE_HOST_CHECK;test_host_0'], sched.external_commands)

    def test_fuzz_receiver(self):
        receiver = FakeReceiver()
        manager = ExternalCommandManager(None, 'receiver')
        manager.load_receiver(receiver)
        self._fuzz(manager, receiver)
        receiver.sched['external_commands'] = []
        valid = ExternalCommand('[1] DISABLE_HOST_CHECK;test_host_0')
        manager.resolve_command(valid)
        self.assertEqual([valid], receiver.sched['external_commands'])


if __name__ == '__main__':
    unittest.main()
