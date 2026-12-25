#!/usr/bin/env python

# check_external_commands=0: no command of a user is executed, wherever it comes from.

import time

from conf_from_text import ConfFromText, unittest
from shinken.daemons.receiverdaemon import Receiver
from shinken.external_command import ExternalCommand, ExternalCommandManager

OBJECTS = """
define host{
    use         gen-host
    host_name   h
}
"""
COMMANDS = ('DISABLE_HOST_CHECK;h', 'DISABLE_NOTIFICATIONS', 'PROCESS_HOST_CHECK_RESULT;h;2;lost',
            'ADD_SIMPLE_HOST_DEPENDENCY;h;h', 'not a command')
MESSAGE = 'The external commands are refused: check_external_commands is 0'


class TestExternalCommandsRefused(ConfFromText):

    def start(self, value):
        self.load(OBJECTS, params='check_external_commands=%d\nlog_external_commands=1\n' % value)
        self.assert_correct()
        self.host = self.sched.hosts.find_by_name('h')
        self.clear_logs()

    def lines(self):
        return ['[%d] %s' % (time.time(), command) for command in COMMANDS]

    def assert_applied(self, applied):
        self.scheduler_loop(2, [])
        self.assertEqual((applied, applied), (
            not self.host.active_checks_enabled, not self.sched.conf.enable_notifications))
        self.assertEqual('DOWN' if applied else 'PENDING', self.host.state)
        self.assertEqual(0 if applied else 1, self.logs().count(MESSAGE))
        self.assertIs(applied, 'Unknown' in self.logs() or 'Malformed' in self.logs())

    def test_scheduler(self):
        """The commands of an arbiter, of a receiver with direct_routing or of a module."""
        for value in (1, 0):
            with self.subTest(value=value):
                self.start(value)
                self.sched.run_external_commands(self.lines())
                for line in self.lines():
                    self.sched.add(ExternalCommand(line))
                self.assert_applied(bool(value))

    def test_arbiter(self):
        """The commands of its pipe, of its modules, and of Livestatus in a broker."""
        for value in (1, 0):
            with self.subTest(value=value):
                self.start(value)
                self.conf.accept_passive_unknown_check_results = False
                manager = ExternalCommandManager(self.conf, 'dispatcher')
                manager.load_arbiter(self.conf)
                for cfg in self.conf.confs.values():
                    cfg.is_assigned = False
                    cfg.external_commands = []
                for line in self.lines():
                    manager.resolve_command(ExternalCommand(line))
                waiting = [c for cfg in self.conf.confs.values() for c in cfg.external_commands]
                self.assertEqual(4 if value else 0, len(waiting))
                self.assertEqual(5 if value else 0, self.logs().count('EXTERNAL COMMAND: ['))
                self.assertEqual(0 if value else 1, self.logs().count(MESSAGE))

    def test_receiver(self):
        """It does not know the option: the scheduler or the arbiter refuse its commands."""
        receiver = Receiver(None, False, False, False, None)
        self.start(0)
        receiver.direct_routing = True
        receiver.schedulers[0] = {'external_commands': [], 'con': None, 'active': True,
                                  'push_flavor': 1}
        receiver.push_host_names(0, ['h'])
        for line in self.lines()[:-1]:
            receiver.external_command.resolve_command(ExternalCommand(line))
        self.sched.run_external_commands(
            [c.cmd_line for c in receiver.schedulers[0]['external_commands']])
        self.assertEqual(3, len(receiver.schedulers[0]['external_commands']))
        self.assertEqual(1, len(receiver.external_commands))  # for the arbiter
        self.assert_applied(False)

    def test_default(self):
        self.load(OBJECTS)
        self.host = self.sched.hosts.find_by_name('h')
        self.clear_logs()
        self.sched.run_external_commands(self.lines())
        self.assert_applied(True)


if __name__ == '__main__':
    unittest.main()
